"""LLM judge for the 100-point rubric (v2 plan §6.2). A different model from the writer by default."""
import asyncio
import json
import re

RUBRIC = [
    ("R1", "结论卡可直接用", 15, ["card", "A0"], "一句话判断明确且有证据；转折、渠道、借鉴、避坑都具体；3 个动作各有预算、负责人、指标、停止条件；客户看完知道这周做什么。"),
    ("R2", "官网拆解与我该改什么", 10, ["A3", "B1"], "有多版本对比（日期、主张、结构、CTA），Pivot 有前后文案证据；改动清单具体到区块且对应证据。"),
    ("R3", "渠道与社媒拆解", 10, ["A4", "A6"], "渠道占比同口径对比；账号矩阵、互动率、TOP3 帖子及原因；指出我方内容空白。"),
    ("R4", "一句话定位", 5, ["B2"], "3 个候选，自检 5 项，推荐项 30 秒能懂且换成竞品名不成立。"),
    ("R5", "$1,000 冷启动", 10, ["B3"], "渠道×预算×获客×CAC 能算出来，停止条件明确，零成本截流动作具体。"),
    ("R6", "$10,000 规模化", 10, ["B4"], "CAC、LTV（含假设）、LTV/CAC、回本周期、加码/停止条件清楚。"),
    ("R7", "品牌语气指南", 5, ["B7"], "做/不做、长度、开头黑名单、改写示例齐全，且只适用于这家公司。"),
    ("R8", "AI 友好对比页", 5, ["B6"], "约 800 字，直接回答 + 对比表 + FAQ，数字有证据 ID，未知写未公开；另有博客、帖子、视频脚本成稿。"),
    ("R9", "SEO/GEO 关键词到页面", 10, ["A5", "B5"], "关键词表有真实数据与意图，5 个优先词分配到 URL，有 2 份完整 brief，GEO 写明是否实测。"),
    ("R10", "30 天排期", 10, ["B8"], "按周的任务、负责人、交付物、指标，第 5–12 周条件分支，漏斗事件分开。"),
    ("R11", "来源、置信度与缺口", 10, ["A8", "A1", "A2", "A7"], "判断都标置信度与证据；缺口写影响和补法；冲突并列不取平均；没有把\"未采集到\"写成\"没有\"。"),
]

JUDGE_SYSTEM = """你是付费竞品研究报告的严格审稿人。客户为这份报告付了 $18。按评分表逐项打分，宁严勿松：
75 分代表"可以卖给客户"，85 分代表"标杆"。只依据报告内容和证据表，不要因为篇幅长就给高分。
同时找出以下红线（没有就返回空数组）：
- entity_mixup：把一家公司的数据、账号或产品写到另一家；
- conclusion_contradicts_data：结论与证据表数据矛盾（如对手流量在跌却写成做对了）；
- conflict_averaged：来源冲突被平均或被掩盖。
只输出 JSON：{"items":[{"id":"R1","score":0,"reason":"一句话","fix":"要让这一项拿满分，作者具体该改什么"}],"redlines":[{"type":"entity_mixup","chapter":"A6","quote":"原文","why":"原因"}]}"""


_AUDIT_WEIGHTS = {"R1": 15, "R2": 10, "R3": 15, "R5": 15, "R9": 15, "R10": 15, "R11": 15}
AUDIT_RUBRIC = [(rid, name, _AUDIT_WEIGHTS[rid], ch, crit) for rid, name, _, ch, crit in RUBRIC if rid in _AUDIT_WEIGHTS]


OSS_RUBRIC = [
    ("R1", "结论卡可直接用", 15, ["card", "A0"], "一句话判断明确且有证据；拐点、最有效渠道、借鉴、避坑都具体；3 个动作各有预算、负责人、指标、停止条件。"),
    ("O1", "增长时间线与拐点", 15, ["A1"], "阶段划分有起止时间；拐点有日期、增量和倍数；写清每段 Star 数据来自逐条事件（GH Archive）还是存档点估算（Wayback）。"),
    ("O2", "拐点归因", 20, ["A2"], "每个拐点都有归因行；只把精确拐点 48 小时窗口内的内容写成可能触发，存档区间拐点内的内容只写成弱相关；明确是时间相关而非真实来源统计；置信度分级合理。"),
    ("O3", "渠道与内容钩子", 15, ["A3", "A4"], "按渠道统计并拆出有效钩子和形式；受众分布和刷星风险写清样本和标准。"),
    ("O4", "30 天发布计划", 20, ["B3"], "四段排期具体到日期和渠道；每行有预算、负责人、目标、止损；渠道顺序与归因结论一致。"),
    ("O5", "README 与内容草稿", 5, ["A5", "B6"], "README 逐项打分有证据；草稿可直接发且标明借鉴来源。"),
    ("R11", "来源置信度与缺口", 10, ["A1", "A2", "A4"], "每条判断有来源和置信度；数据缺口（无 referrer、无 Trending 记录、2026 年 6 月后只有存档点）写清影响。"),
]


def rubric_for(kind: str = "plan") -> list:
    return {"audit": AUDIT_RUBRIC, "oss": OSS_RUBRIC}.get(kind, RUBRIC)


def rubric_text(rubric=RUBRIC) -> str:
    return "\n".join(f"{rid} {name}（满分 {mx}，看 {','.join(ch)}）：{crit}" for rid, name, mx, ch, crit in rubric)


SELL_SCORE = 70
BORDER = (SELL_SCORE - 4, SELL_SCORE + 4)


async def score(llm, report_md: str, evidence_text: str, passes: int = 2, rubric=RUBRIC) -> dict:
    """Only a score near the gate is averaged over extra passes, so one lenient or harsh read cannot decide it.
    The extra passes start alongside the first and are cancelled when it lands outside the border band."""
    extra = [asyncio.create_task(_score_once(llm, report_md, evidence_text, rubric)) for _ in range(max(0, passes - 1))]
    try:
        ok = [await _score_once(llm, report_md, evidence_text, rubric)]
    except BaseException:
        for t in extra:
            t.cancel()
        raise
    if BORDER[0] <= ok[0]["total"] <= BORDER[1]:
        more = await asyncio.gather(*extra, return_exceptions=True)
        ok += [r for r in more if isinstance(r, dict)]
    else:
        for t in extra:
            t.cancel()
    items = []
    for n, item in enumerate(ok[0]["items"]):
        item = dict(item, score=round(sum(r["items"][n]["score"] for r in ok) / len(ok), 1))
        items.append(item)
    return {"total": round(sum(i["score"] for i in items), 1), "items": items,
            "redlines": [red for r in ok for red in r["redlines"]], "passes": len(ok)}


async def _score_once(llm, report_md: str, evidence_text: str, rubric=RUBRIC) -> dict:
    user = (f"评分表：\n{rubric_text(rubric)}\n\n证据表（节选）：\n{evidence_text[:30000]}\n\n报告全文：\n{report_md}")
    data = await llm.chat_json(JUDGE_SYSTEM, user, role="judge", max_tokens=5000, temperature=0)
    by_id = {i.get("id"): i for i in data.get("items") or []}
    items, total = [], 0
    for rid, name, mx, chapters, _ in rubric:
        got = by_id.get(rid) or {}
        try:
            value = max(0, min(mx, float(got.get("score", 0))))
        except (TypeError, ValueError):
            value = 0
        total += value
        items.append({"id": rid, "name": name, "max": mx, "score": value, "chapters": chapters,
                      "reason": got.get("reason", ""), "fix": got.get("fix", "")})
    red = [dict(r, type=r.get("type", "")) for r in data.get("redlines") or [] if r.get("type")]
    return {"total": round(total, 1), "items": items, "redlines": red}


VERIFY_SYSTEM = """你是事实核查员。另一位审稿人怀疑报告里有下面这些红线问题。逐条对照证据表和原文核实，只保留确实成立的：
- entity_mixup 成立：原文把甲公司的数据、账号或产品写成了乙公司的；
- conclusion_contradicts_data 成立：原文结论和证据表数据方向相反；
- conflict_averaged 成立：两个来源数字冲突，原文取了平均或只写其一且没说明。
以下都不算：原文已写明来源冲突并分别列出各自数字；原文写「本次未采集到」「官网未公开」；已标为假设、估算或预测的数字；置信度偏高、措辞偏强、证据表没覆盖到。
每条成立的都必须从证据表一字不差地摘一段能证明问题的原文（至少 8 个字），摘不出来就不算成立。
只输出 JSON：{"confirmed":[{"n":序号,"evidence":"证据表原文片段"}]}"""


async def verify(llm, flagged: list, chapters: dict, evidence_text: str) -> list:
    """Second, focused pass over judge-flagged redlines; drops the ones a fact check does not uphold."""
    if not flagged:
        return []
    lines = [f"[{n}] {r.get('type')}｜{r.get('chapter')}｜原文：{r.get('quote', '')}｜理由：{r.get('why', '')}"
             for n, r in enumerate(flagged)]
    involved = {c.strip() for r in flagged for c in str(r.get("chapter") or "").replace("/", ",").split(",")}
    text = "\n\n".join(chapters[c] for c in sorted(involved) if c in chapters)
    user = f"待核实：\n" + "\n".join(lines) + f"\n\n证据表：\n{evidence_text[:30000]}\n\n相关章节原文：\n{text[:20000]}"
    try:
        data = await llm.chat_json(VERIFY_SYSTEM, user, role="judge", max_tokens=1500, temperature=0)
    except (RuntimeError, ValueError):
        return flagged
    squash = lambda t: re.sub(r"\s+", "", str(t))
    haystack, keep = squash(evidence_text), set()
    for c in data.get("confirmed") or []:
        quote = squash(c.get("evidence", "")) if isinstance(c, dict) else ""
        if len(quote) >= 8 and quote in haystack and str(c.get("n")).isdigit():
            keep.add(int(c["n"]))
    return [r for n, r in enumerate(flagged) if n in keep]


def dumps(result: dict) -> str:
    return json.dumps(result, ensure_ascii=False, indent=1)
