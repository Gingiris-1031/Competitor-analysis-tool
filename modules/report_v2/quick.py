"""Preliminary take shown ~30s after a growth plan starts: one fast call over the collected evidence."""
import asyncio
import json
import re

QUICK_TIMEOUT_S = 45
_SYSTEM = {
    "zh": (
        "你是增长分析师。数据刚采集完，完整报告还在写。只根据下面证据表里的事实，给出 3 条最值得先知道的初步判断，"
        "比较 {brand} 和 {competitors}。每条判断一两句话，必须引用证据编号（如 E3），不许出现证据表里没有的数字或事实；"
        "数字必须原样照抄证据表，不要自己计算倍数、差值或百分比；"
        "数据不足时直说，并把置信度标 low。只输出 JSON："
        '{{"headline":"一句话总判断","points":[{{"text":"判断","evidence":["E1"],"confidence":"low|medium"}}]}}'
    ),
    "en": (
        "You are a growth analyst. Data collection just finished and the full report is still being written. "
        "Using only facts in the evidence table below, give the 3 preliminary findings most worth knowing first, "
        "comparing {brand} with {competitors}. Keep each finding to one or two sentences, cite evidence IDs (like E3), "
        "and never use a number or fact that is not in the table; "
        "copy numbers exactly as written and do not compute ratios, differences or percentages; say so when data is thin and mark it low. Output JSON only: "
        '{{"headline":"one-sentence overall take","points":[{{"text":"finding","evidence":["E1"],"confidence":"low|medium"}}]}}'
    ),
}


def _parse(text: str) -> dict:
    m = re.search(r"\{.*\}", text or "", re.S)
    return json.loads(m.group(0)) if m else {}


_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")
_RATIO = re.compile(r"\d(?:\.\d+)?\s*(?:x\b|×|倍)", re.I)


def _nums(text: str) -> set[str]:
    return {n.replace(",", "").rstrip(".") for n in _NUM.findall(re.sub(r"E\d+", "", text))}


def _numbers_sourced(text: str, cited: list[dict]) -> bool:
    """Every number must appear verbatim in a cited evidence claim; computed ratios are rejected."""
    if _RATIO.search(text):
        return False
    allowed = set()
    for c in cited:
        allowed |= _nums(f"{c['claim']} {c.get('date', '')}")
    return _nums(text) <= allowed


def validate(raw: dict, items: list[dict]) -> dict | None:
    """Keep points whose evidence IDs all exist; attach each cited source so the page can show it."""
    by_id = {i["id"]: i for i in items}
    points = []
    for p in (raw.get("points") or [])[:3]:
        ids = [e for e in (p.get("evidence") or []) if isinstance(e, str)]
        text = str(p.get("text") or "").strip()
        if not text or not ids or any(e not in by_id for e in ids):
            continue
        cited = re.findall(r"E\d+", text)
        if any(e not in by_id for e in cited):
            continue
        if not _numbers_sourced(text, [by_id[e] for e in set(ids) | set(cited)]):
            continue
        points.append({
            "text": text,
            "confidence": "medium" if p.get("confidence") == "medium" else "low",
            "evidence": [{k: by_id[e][k] for k in ("id", "entity", "source", "date", "url")} for e in ids[:3]],
        })
    if not points:
        return None
    headline = str(raw.get("headline") or "").strip()
    if not _numbers_sourced(headline, items):
        headline = ""
    return {"headline": headline, "points": points}


async def take(llm, registry, brand: str, competitors: list[str], lang: str) -> dict | None:
    en = lang == "en"
    rivals = ", ".join(competitors) or ("its closest alternatives" if en else "同类产品")
    system = _SYSTEM["en" if en else "zh"].format(brand=brand, competitors=rivals)
    text = await asyncio.wait_for(
        llm.chat(system, "证据表 / Evidence table:\n" + registry.render(), role="quick", max_tokens=900, retries=1),
        timeout=QUICK_TIMEOUT_S,
    )
    return validate(_parse(text), registry.items)


def scan_markdown(brand: str, quick: dict, items: list[dict], audit_date: str, lang: str) -> str:
    """Quick-scan report: the sourced preliminary findings plus the evidence table they cite."""
    en = lang == "en"
    conf, label = ("confidence", {"low": "low", "medium": "medium"}) if en else ("置信度", {"low": "低", "medium": "中"})
    prose = [f"# {brand}: quick scan" if en else f"# {brand}：快速扫描",
             f"Collected {audit_date}. Preliminary findings, not a reviewed report." if en
             else f"采集日期：{audit_date}。以下是初步判断，未经完整质检。"]
    if quick.get("headline"):
        prose.append(f"**{quick['headline']}**")
    prose += [f"{n}. {p['text']}（{conf}：{label[p['confidence']]}｜{','.join(e['id'] for e in p['evidence'])}）"
              for n, p in enumerate(quick.get("points") or [], 1)]
    prose.append("## Evidence" if en else "## 证据表")
    table = ["| ID | Entity | Source | Date | Claim | Link |", "|---|---|---|---|---|---|"]
    table += [f"| {i['id']} | {i['entity']} | {i['source']} | {i['date']} | {i['claim'][:140].replace('|', '/')} | {i['url']} |"
              for i in items]
    return "\n\n".join(prose) + "\n\n" + "\n".join(table)
