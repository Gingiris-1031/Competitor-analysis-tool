"""Preliminary take shown ~30s after a growth plan starts: one fast call over the collected evidence."""
import asyncio
import json
import re

QUICK_TIMEOUT_S = 45
_SYSTEM = {
    "zh": (
        "你是增长分析师。数据刚采集完，完整报告还在写。只根据下面证据表里的事实，给出 3 条最值得先知道的初步判断，"
        "比较 {brand} 和 {competitors}。每条判断一两句话，必须引用证据编号（如 E3），不许出现证据表里没有的数字或事实；"
        "数字必须原样照抄证据表；可以写两家同一指标的倍数（如「约 19.8 倍」），系统会核对，但不要自己算差值或百分比；"
        "数据不足时直说，并把置信度标 low。"
        "缺口是我方没采集到，不许据此写对方网站打不开、没有标题/描述、没有价格页或刚上线。"
        "headline 用一句大白话下结论：谁领先、主要靠什么、{brand} 最该先做什么，不写数字。"
        "每条判断再配一句 so_what：这对 {brand} 意味着什么、该怎么做，不写数字。只输出 JSON："
        '{{"headline":"一句话总判断","points":[{{"text":"判断","so_what":"对我方意味着什么","evidence":["E1"],"confidence":"low|medium"}}]}}'
    ),
    "en": (
        "You are a growth analyst. Data collection just finished and the full report is still being written. "
        "Using only facts in the evidence table below, give the 3 preliminary findings most worth knowing first, "
        "comparing {brand} with {competitors}. Keep each finding to one or two sentences, cite evidence IDs (like E3), "
        "and never use a number or fact that is not in the table; "
        "Gaps mean our collection failed: never say the site is down, lacks a title or description, has no pricing page or just launched because of a gap. "
        "copy numbers exactly as written; you may state a ratio between two numbers in the table (like 19.8x), which is checked, but do not compute differences or percentages; say so when data is thin and mark it low. "
        "Make the headline a plain-language verdict with no numbers: who is ahead, mainly why, and what {brand} should do first. "
        "Give each finding a so_what with no numbers: what it means for {brand} and what to do about it. Output JSON only: "
        '{{"headline":"one-sentence verdict","points":[{{"text":"finding","so_what":"what it means for us","evidence":["E1"],"confidence":"low|medium"}}]}}'
    ),
}


def _parse(text: str) -> dict:
    m = re.search(r"\{.*\}", text or "", re.S)
    return json.loads(m.group(0)) if m else {}


_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")
_RATIO = re.compile(r"(\d+(?:\.\d+)?)\s*(?:x\b|×|倍)", re.I)


def _nums(text: str) -> set[str]:
    return {n.replace(",", "").rstrip(".") for n in _NUM.findall(re.sub(r"E\d+", "", text))}


def _near_values(text: str, m: re.Match, allowed: set[str]) -> list[float]:
    """The two sourced numbers a ratio compares: right after it (e.g. "19.8x (358,010 vs 18,095)"), else right before."""
    def pick(chunk: str) -> list[float]:
        return [float(n) for n in (x.replace(",", "").rstrip(".") for x in _NUM.findall(re.sub(r"E\d+", "", chunk)))
                if n in allowed]
    after = pick(text[m.end():m.end() + 120])
    return after[:2] if len(after) >= 2 else pick(text[max(0, m.start() - 120):m.start()])[-2:]


def _numbers_sourced(text: str, cited: list[dict]) -> bool:
    """Every number must appear verbatim in a cited evidence claim; a ratio must match the two numbers it compares."""
    allowed = set()
    for c in cited:
        allowed |= _nums(f"{c['claim']} {c.get('date', '')}")
    ratios = set()
    for m in _RATIO.finditer(text):
        r, pair = float(m.group(1)), _near_values(text, m, allowed)
        if len(pair) < 2 or pair[1] <= 0 or abs(pair[0] / pair[1] - r) > 0.05 * r + 0.05:
            return False
        ratios.add(m.group(1))
    return _nums(text) - ratios <= allowed


_SOURCE_EN = [
    (re.compile(r"（经 AIsa，全球，第三方估算）"), " (via AIsa, global, third-party estimate)"),
    (re.compile(r"（经 AIsa，(\w+) 库，第三方估算）"), r" (via AIsa, \1 database, third-party estimate)"),
    (re.compile(r"X 资料（经 AIsa）"), "X profile (via AIsa)"),
    (re.compile(r"X 帖子（经 AIsa）"), "X posts (via AIsa)"),
    (re.compile(r"官网页脚/导航链接"), "Site footer/nav links"),
    (re.compile(r"定价页实抓"), "Pricing page (fetched live)"),
    (re.compile(r"官网实抓"), "Website (fetched live)"),
    (re.compile(r"Wayback 存档"), "Wayback snapshot"),
    (re.compile(r"Wayback 索引"), "Wayback index"),
    (re.compile(r"网页搜索结果（第三方页面摘要）"), "Web search result (third-party snippet)"),
    (re.compile(r"客户提供（未经核实）"), "Provided by customer (unverified)"),
]


_CLAIM_EN = [
    (re.compile(r"自然关键词 (\S+) 个"), r"organic keywords \1"),
    (re.compile(r"自然流量估算 (\S+)/月"), r"organic traffic (est.) \1/mo"),
    (re.compile(r"付费关键词 (\S+) 个"), r"paid keywords \1"),
    (re.compile(r"【(.+?) 整站数据，不只是 (/.+?)】"),
     r"[\1 whole-site data, not only \2] "),
    (re.compile(r"本报告所有竞品都用 (\w+) 库对比"),
     r"all competitors in this report use the \1 database for comparison"),
    (re.compile(r"与(.+?)使用同一个 (\w+) 库，数字可直接对比"),
     r"uses the same \2 database as \1, so the figures can be compared directly"),
    (re.compile(r"按 (\d+) 个国家库比较，这个域名在 (\w+) 库数据最多"),
     r"compared across \1 country databases, this domain has the most data in the \2 database"),
    (re.compile(r"最近 (\d+) 条帖子"), r"Last \1 posts"),
    (re.compile(r"Wayback 显示域名最早 (\S+)，但有 (\S+) 年快照空档,当前运营可能从 (\S+) 起,不是 (\S+)"),
     r"Wayback shows the domain first seen at \1, but with a \2-year snapshot gap; current operation likely started around \3, not \4"),
    (re.compile(r"免费版：定价页未列出"), "Free plan: not listed on pricing page"),
    (re.compile(r"试用：定价页未提及"), "Trial: not mentioned on pricing page"),
    (re.compile(r"(免费版|试用)：(有|无|True|False)"), lambda m: ("Free plan: " if m.group(1) == "免费版" else "Trial: ")
     + ("yes" if m.group(2) in ("有", "True") else "no")),
] + [(re.compile(re.escape(zh)), en) for zh, en in (
    ("排名关键词（词｜排名｜月搜索量｜CPC｜落地页）：", "Ranking keywords (keyword | position | monthly volume | CPC | landing page): "),
    ("Semrush 自然搜索竞争域名（域名｜相关度｜共同词）：", "Semrush organic competitors (domain | relevance | common keywords): "),
    ("官网挂出的官方账号：", "Official accounts linked from the site: "),
    ("Wayback 最早有效存档：", "Earliest valid Wayback snapshot: "), ("（不等于上线日期）", " (not the launch date)"),
    ("全渠道月访问估算", "total monthly visits (est.)"), ("渠道占比：", "channel share: "),
    ("流量价值 ", "traffic value "), ("Semrush 排名 ", "Semrush rank "),
    ("首屏主张：", "Hero: "), ("标题：", "Title: "), ("描述：", "Description: "), ("区块数：", "Sections: "),
    ("客户未提供自己的项目：我方的技术栈、许可证、语言版本、功能和上手步骤都未知，草稿用方括号占位符，不能借用对标项目的属性", "No project of your own was provided: our stack, license, languages, features and setup steps are unknown; drafts use [placeholders] and never borrow attributes from the comparable project"),
    ("；创建于 ", "; created "), ("；最近推送 ", "; last push "),
    ("💰 定价页面", "💰 Pricing page"), ("🏢 企业 Logo 墙", "🏢 Customer logo wall"),
    ("📝 用户案例/评价", "📝 Case studies / testimonials"), ("导航栏: ", "Nav: "),
    ("结构：", "Structure: "), ("导航：", "Nav: "), ("页面具备：", "Page has: "), ("首屏: ", "Hero: "), (" 存档：", " snapshot: "),
    ("收费模式：", "Pricing model: "), ("月付 ", "monthly "), ("，年付折合 ", ", billed annually per month "), ("仅年付，折合每月 ", "billed annually only, per month "), ("/笔", "/transaction"),
    ("：粉丝 ", ": followers "), ("，关注 ", ", following "), ("，累计发帖 ", ", posts "), ("，注册于 ", ", joined "),
    ("，简介：", ", bio: "), ("平均互动（赞+评+转）", "avg engagement (likes+replies+reposts) "),
    ("，平均互动率 ", ", avg engagement rate "), ("高互动帖（", "Top post ("), ("：赞 ", ": likes "), ("、转 ", ", reposts "),
    ("、评 ", ", replies "), ("、浏览 ", ", views "), (" 至 ", " to "), ("客户未提供产品描述", "No product description provided"),
    ("｜", " | "), ("；", "; "), ("：", ": "), ("，", ", "), ("（", " ("), ("）", ")"), ("、", ", "),
)]


def claim_label(claim: str, lang: str) -> str:
    """English labels for the fixed Chinese wording the collector writes; collected text stays as captured."""
    if lang != "en":
        return claim
    for pat, rep in _CLAIM_EN:
        claim = pat.sub(rep, claim)
    return re.sub(r" {2,}", " ", claim).strip()


# A gap is our collection failing; a finding must not turn it into a fact about the site.
_GAP_AS_FACT = re.compile(
    r"fetch error|can(?:no|')t be reached|cannot be (?:reached|accessed)|is down\b|not (?:load|accessible)|"
    r"(?:no|missing|lacks?)\b[^.。]{0,30}\b(?:title|meta description)|title tag|"
    r"no (?:organic )?search (?:data|presence)|not indexed by Semrush|"
    r"打不开|无法访问|访问不了|没有标题|缺少标题|无标题|没有(?:meta )?描述|缺少描述|(?:没有|无)(?:任何)?(?:自然)?搜索数据", re.I)


_CJK = re.compile(r"[\u3400-\u9fff]+")


def _foreign_cjk(text: str, items: list[dict]) -> bool:
    """English text with Chinese that is not quoted from the captured evidence (a copied label, not a name)."""
    captured = " ".join(f"{i.get('entity', '')} {claim_label(i.get('claim', ''), 'en')}" for i in items)
    captured = " ".join(_CJK.findall(captured))
    return any(run not in captured for run in _CJK.findall(text))


def source_label(source: str, lang: str) -> str:
    if lang != "en":
        return source
    for pat, rep in _SOURCE_EN:
        source = pat.sub(rep, source)
    return source


def validate(raw: dict, items: list[dict], lang: str = "zh") -> dict | None:
    """Keep points whose evidence IDs all exist; attach each cited source so the page can show it."""
    by_id = {i["id"]: i for i in items}
    points = []
    for p in (raw.get("points") or [])[:3]:
        ids = [e for e in (p.get("evidence") or []) if isinstance(e, str)]
        text = str(p.get("text") or "").strip()
        if not text or not ids or any(e not in by_id for e in ids) or _GAP_AS_FACT.search(text):
            continue
        if lang == "en" and _foreign_cjk(text, items):
            continue
        cited = re.findall(r"E\d+", text)
        if any(e not in by_id for e in cited):
            continue
        if not _numbers_sourced(text, [by_id[e] for e in set(ids) | set(cited)]):
            continue
        so_what = str(p.get("so_what") or "").strip()
        if so_what and (not _numbers_sourced(so_what, items) or _GAP_AS_FACT.search(so_what)
                        or (lang == "en" and _foreign_cjk(so_what, items))):
            so_what = ""
        points.append({
            "text": text,
            "so_what": so_what,
            "confidence": "medium" if p.get("confidence") == "medium" else "low",
            "evidence": [{**{k: by_id[e][k] for k in ("id", "entity", "date", "url")},
                          "source": source_label(by_id[e]["source"], lang)} for e in ids[:3]],
        })
    if not points:
        return None
    headline = str(raw.get("headline") or "").strip()
    if not _numbers_sourced(headline, items) or _GAP_AS_FACT.search(headline) or (lang == "en" and _foreign_cjk(headline, items)):
        headline = ""
    if not headline:
        lead = next((p for p in points if p["so_what"]), None)
        if lead:
            headline, lead["so_what"] = lead["so_what"], ""
    for p in points:
        if p["so_what"] and p["so_what"].strip(" .。") == headline.strip(" .。"):
            p["so_what"] = ""
    return {"headline": headline, "points": points}


async def take(llm, registry, brand: str, competitors: list[str], lang: str) -> dict | None:
    en = lang == "en"
    rivals = ", ".join(competitors) or ("its closest alternatives" if en else "同类产品")
    system = _SYSTEM["en" if en else "zh"].format(brand=brand, competitors=rivals)
    text = await asyncio.wait_for(
        llm.chat(system, "证据表 / Evidence table:\n" + registry.render(lang=lang), role="quick", max_tokens=900, retries=1),
        timeout=QUICK_TIMEOUT_S,
    )
    return validate(_parse(text), registry.items, lang)


def scan_markdown(brand: str, quick: dict, items: list[dict], audit_date: str, lang: str) -> str:
    """Quick-scan report: the sourced preliminary findings plus the evidence table they cite."""
    en = lang == "en"
    conf, label = ("Confidence", {"low": "Low", "medium": "Medium"}) if en else ("置信度", {"low": "低", "medium": "中"})
    prose = [f"# {brand}: quick scan" if en else f"# {brand}：快速扫描",
             f"Collected {audit_date}. Preliminary findings, not a reviewed report." if en
             else f"采集日期：{audit_date}。以下是初步判断，未经完整质检。"]
    if quick.get("headline"):
        prose.append(f"**{quick['headline']}**")
    means = "What it means: " if en else "意味着："
    def tag(p):
        ids = ",".join(e["id"] for e in p["evidence"])
        if en:
            return f" (Confidence: {label[p['confidence']]} | {ids})"
        return f"（{conf}：{label[p['confidence']]}｜{ids}）"
    prose += [f"{n}. {p['text']}{tag(p)}"
              + (f"\n   {means}{p['so_what']}" if p.get("so_what") else "")
              for n, p in enumerate(quick.get("points") or [], 1)]
    prose.append("## Evidence" if en else "## 证据表")
    table = ["| ID | Entity | Source | Date | Claim | Link |", "|---|---|---|---|---|---|"]
    table += [f"| {i['id']} | {i['entity']} | {source_label(i['source'], lang)} | {i['date']} | {claim_label(i['claim'], lang)[:140].replace('|', '/')} | {i['url']} |"
              for i in items]
    return "\n\n".join(prose) + "\n\n" + "\n".join(table)
