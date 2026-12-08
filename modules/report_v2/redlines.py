"""Deterministic redline checks. Any issue whose type is in REDLINE_TYPES blocks sale."""
import re

from .evidence import BLOCKED_PAGE_MARKERS

REDLINE_TYPES = {"unknown_citation", "unsourced_number", "blocked_page_text", "english_leak", "future_date",
                 "card_incomplete", "entity_mixup", "conclusion_contradicts_data", "conflict_averaged",
                 "report_over_length", "missing_decision"}
CITE = re.compile(r"\bE(\d{1,4})\b")
METRIC = re.compile(r"(\$\s?\d|\d[\d,.]*\s?(%|万|亿|K\b|k\b|M\b|美元|元)|\d[\d,]*\s?(次访问|访问量|粉丝|关注者|搜索量|次浏览|个关键词|个自然关键词|位用户|名用户))")
FACT_WORDS = re.compile(r"(粉丝|月访问|访问量|搜索量|关注者|互动率|排名第|融资|估值|ARR|营收)")
MARKERS = re.compile(r"(≥|≤|KPI|验收|假设|预算|目标|估算|基准|预期|计划|上限|示例|不超过|以内|至少|门槛|停止|阈值|CAC|LTV|ROI|回本|客单价|毛利|留存|转化率|示意)")
EXEMPT_LANG = {"B6", "B7"}


def _units(text: str):
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or set(line) <= set("|-: "):
            continue
        if line.startswith("|"):
            yield line
        else:
            for part in re.split(r"(?<=[。！？；])", line):
                if part.strip():
                    yield part.strip()


def _audit_month(audit_date: str) -> tuple[int, int]:
    y, m = audit_date[:7].split("-")
    return int(y), int(m)


def _grounded(unit: str, evidence_numbers: set) -> bool:
    nums = {n.replace(",", "") for n in re.findall(r"\d[\d,]*(?:\.\d+)?", unit) if len(n.replace(",", "")) >= 2}
    return bool(nums) and nums <= evidence_numbers



def _zero_only(unit: str) -> bool:
    nums = re.findall(r"\d[\d,]*(?:\.\d+)?", unit)
    return bool(nums) and all(float(n.replace(",", "")) == 0 for n in nums)


def word_count(text: str) -> int:
    """字数 the way Word counts it: each CJK character, plus each Latin word or number; markup and URLs are free."""
    text = re.sub(r"https?://\S+", "", text)
    return len(re.findall(r"[\u4e00-\u9fff]", text)) + len(re.findall(r"[A-Za-z0-9][A-Za-z0-9.,%$'’-]*", text))

def check(chapters: dict, card: dict, valid_ids: set, lang: str, audit_date: str, *, evidence_text: str = "",
          limits: dict | None = None) -> list:
    issues = []
    evidence_numbers = {n.replace(",", "") for n in re.findall(r"\d[\d,]*(?:\.\d+)?", evidence_text)}
    evidence_lower = evidence_text.lower()
    ay, am = _audit_month(audit_date)
    for cid, text in chapters.items():
        bad_ids = sorted({f"E{n}" for n in CITE.findall(text)} - valid_ids)
        if bad_ids:
            issues.append({"type": "unknown_citation", "chapter": cid, "detail": "引用了不存在的证据：" + ", ".join(bad_ids[:8])})
        lowered = text.lower()
        for marker in BLOCKED_PAGE_MARKERS:
            if marker in lowered and marker not in ("captcha", "access denied"):
                issues.append({"type": "blocked_page_text", "chapter": cid, "detail": f"正文出现验证/报错页文字：{marker}"})
        for unit in _units(text):
            if CITE.search(unit) or MARKERS.search(unit) or _grounded(unit, evidence_numbers) or _zero_only(unit):
                continue
            fact_number = FACT_WORDS.search(unit) and re.search(r"(?<![\d-])\d[\d,.]{2,}(?![\d年-])", unit)
            if fact_number and not re.fullmatch(r".*\b20\d\d\b.*", unit or "") or fact_number and METRIC.search(unit):
                issues.append({"type": "unsourced_number", "chapter": cid, "detail": unit[:160]})
                continue
            if cid.startswith("A") or cid == "card":
                if METRIC.search(unit):
                    issues.append({"type": "unsourced_number", "chapter": cid, "detail": unit[:160]})
            elif FACT_WORDS.search(unit) and METRIC.search(unit):
                issues.append({"type": "unsourced_number", "chapter": cid, "detail": unit[:160]})
        if lang == "zh" and cid not in EXEMPT_LANG:
            for line in text.splitlines():
                clean = re.sub(r"https?://\S+|`[^`]*`|「[^」]*」|“[^”]*”|\"[^\"]*\"|\bE\d+\b|[*#|>\-]", " ", line)
                clean = " ".join(p for p in re.split(r"[/,;:()（）、]", clean)
                                 if len(p.strip()) < 4 or p.strip().lower() not in evidence_lower)
                letters = len(re.findall(r"[A-Za-z]", clean))
                cjk = len(re.findall(r"[\u4e00-\u9fff]", clean))
                if letters > 60 and cjk < 6:
                    issues.append({"type": "english_leak", "chapter": cid, "detail": line.strip()[:160]})
        if cid.startswith("A") or cid == "card":
            uncited = "\n".join(u for u in _units(text) if not CITE.search(u))
            for y, m in re.findall(r"(20\d\d)\s*[-年/.]\s*(\d{1,2})(?!\d)", uncited):
                if (int(y), int(m)) > (ay, am):
                    issues.append({"type": "future_date", "chapter": cid, "detail": f"出现晚于采集月份的日期 {y}-{m}"})
            for d in re.findall(r"(?:分析日期|报告日期|采集日期)[:：]?\s*(20\d\d[-年/.]\d{1,2}(?:[-月/.]\d{1,2})?)", text):
                if re.sub(r"\D", "", d)[:6] != audit_date.replace("-", "")[:6]:
                    issues.append({"type": "future_date", "chapter": cid, "detail": f"日期与采集日期不符：{d}"})
        if cid.startswith("A") and cid != "A0" and text.count("置信度") < 2:
            issues.append({"type": "missing_confidence", "chapter": cid, "detail": "本章判断缺少置信度标注"})
        if "所以我们该" not in text and cid not in ("A0", "card"):
            issues.append({"type": "missing_decision", "chapter": cid, "detail": "缺少\"所以我们该\"决策行"})
        limit = (limits or {}).get(cid)
        if limit and word_count(text) > limit * 1.5:
            issues.append({"type": "over_length", "chapter": cid,
                           "detail": f"本章 {word_count(text)} 字，超过上限 {limit} 字：删掉重复证据和铺垫，压缩到 {limit} 字以内"})
    issues += check_card(card)
    return issues


def check_card(card: dict) -> list:
    problems = []
    conf = {"高", "中", "低"}
    if not (card.get("verdict") or "").strip() or card.get("verdict_confidence") not in conf:
        problems.append("一句话判断或其置信度为空")
    for key in ("pivots", "best_channel"):
        item = card.get(key) or {}
        if not (item.get("text") or "").strip() or item.get("confidence") not in conf:
            problems.append(f"{key} 为空或缺置信度")
    for key in ("borrow", "avoid"):
        items = card.get(key) or []
        if len(items) != 3 or any(not (i.get("text") or "").strip() or i.get("confidence") not in conf for i in items):
            problems.append(f"{key} 不是 3 条完整条目")
    actions = card.get("actions") or []
    fields = ("action", "budget", "owner", "metric", "stop_rule")
    if len(actions) != 3 or any(not all(str(a.get(f) or "").strip() for f in fields) or a.get("confidence") not in conf
                                for a in actions):
        problems.append("下一步动作不是 3 条，或缺预算/负责人/指标/停止条件/置信度")
    return [{"type": "card_incomplete", "chapter": "card", "detail": p} for p in problems]


def redlines(issues: list) -> list:
    return [i for i in issues if i["type"] in REDLINE_TYPES]
