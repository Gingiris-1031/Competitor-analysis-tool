"""Turn a finished, quality-gated Chinese v2 report into English without touching its facts."""
import asyncio
import json
import re

CONF_EN = {"高": "high", "中": "medium", "低": "low"}
ID = re.compile(r"(?<![A-Za-z0-9])E\d+(?![A-Za-z0-9])")
CJK = re.compile(r"[\u4e00-\u9fff]")

SYSTEM = """You translate a Chinese competitor-research report section into natural, concise business English for founders.
Rules:
- Output only the translated Markdown. Keep every heading level, table, list and link exactly in place.
- Keep every evidence ID (E1, E23 …), URL, product name and number unchanged. Convert Chinese units: 万 = ×10,000, 亿 = ×100,000,000.
- Glossary: （置信度：高｜E3,E7） → (Confidence: High | E3, E7); 中 → Medium; 低 → Low; **所以我们该：** → **So we should:**;
  补证方式 → How to verify; 本次未采集到 → not collected in this run; 官网自称 → the site claims; 假设 → assumption; 预算 → budget;
  目标 → target; 估算 → estimate; 基准 → benchmark; 结论卡 → Verdict card; 竞品研究 → Competitor research; 执行方案 → Execution plan;
  证据表 → Evidence table; 采集日期 → Collected on; 我方 → Us; 竞品 → Competitors.
- Do not add, drop, soften or strengthen any claim. No Chinese characters may remain except inside quoted proper names."""

CARD_SYSTEM = """Translate every human-readable string value in this JSON from Chinese to concise business English.
Keep keys, structure, evidence IDs, numbers and URLs unchanged. Output only valid JSON:
never put an ASCII double quote inside a string value; quote terms with single quotes instead."""


def _sections(md: str) -> list[str]:
    parts, cur = [], []
    for line in md.splitlines():
        if line.startswith("#") and cur and sum(len(x) for x in cur) > 1500:
            parts.append("\n".join(cur))
            cur = []
        cur.append(line)
    if cur:
        parts.append("\n".join(cur))
    return parts


def faithful(src: str, out: str) -> bool:
    if not out.strip() or set(ID.findall(src)) != set(ID.findall(out)):
        return False
    return len(CJK.findall(out)) <= max(20, len(CJK.findall(src)) // 50)


SYSTEM_ZH = """You translate an English competitor-research report section into natural, concise Simplified Chinese for founders.
Rules:
- Output only the translated Markdown. Keep every heading level, table, list and link exactly in place.
- Keep every evidence ID (E1, E23 …), URL, product name and number unchanged.
- Glossary: (Confidence: High | E3, E7) → （置信度：高｜E3,E7）; Medium → 中; Low → 低; **So we should:** → **所以我们该：**;
  How to verify → 补证方式; not collected in this run → 本次未采集到; the site claims → 官网自称; assumption → 假设; budget → 预算;
  Verdict card → 结论卡; Competitor research → 竞品研究; Execution plan → 执行方案; Evidence table → 证据表; Collected on → 采集日期.
- Do not add, drop, soften or strengthen any claim."""

CARD_SYSTEM_ZH = """Translate every human-readable string value in this JSON from English to concise Simplified Chinese.
Keep keys, structure, evidence IDs, numbers and URLs unchanged. Output only valid JSON:
never put an ASCII double quote inside a string value; quote terms with 「」 instead."""

LATIN = re.compile(r"[A-Za-z]{3,}")


def faithful_zh(src: str, out: str) -> bool:
    return bool(out.strip()) and set(ID.findall(src)) == set(ID.findall(out)) and bool(CJK.search(out))


async def _section(llm, text: str, sem, target: str = "en") -> str:
    zh = target == "zh"
    if not (LATIN.search(text) if zh else CJK.search(text)):
        return text
    for _ in range(2):
        async with sem:
            out = await llm.chat(SYSTEM_ZH if zh else SYSTEM, text,
                                 max_tokens=min(12000, len(text) * 3 + 500), temperature=0.1)
        out = re.sub(r"^```(?:markdown)?\s*|\s*```$", "", out.strip())
        if (faithful_zh if zh else faithful)(text, out):
            return out
    raise RuntimeError("translation_unfaithful")


def _map_conf(card):
    if isinstance(card, dict):
        return {k: (CONF_EN.get(v, v) if k in ("confidence", "verdict_confidence") else _map_conf(v)) for k, v in card.items()}
    if isinstance(card, list):
        return [_map_conf(v) for v in card]
    return card


def _keep_conf(src, out):
    """Confidence levels are codes the page renders itself; never let a translation touch them."""
    if isinstance(src, dict) and isinstance(out, dict):
        return {k: (src[k] if k in ("confidence", "verdict_confidence") and k in src else _keep_conf(src.get(k), v))
                for k, v in out.items()}
    if isinstance(src, list) and isinstance(out, list) and len(src) == len(out):
        return [_keep_conf(a, b) for a, b in zip(src, out)]
    return out


async def translate_card(llm, card: dict, target: str = "en") -> dict:
    if not card:
        return card
    system = CARD_SYSTEM_ZH if target == "zh" else CARD_SYSTEM
    for _ in range(3):
        raw = await llm.chat(system, json.dumps(card, ensure_ascii=False), max_tokens=4000, temperature=0.1)
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip())
        try:
            out = json.loads(raw)
        except ValueError:
            continue
        actions = out.get("actions") or [] if isinstance(out, dict) else None
        if isinstance(actions, list) and set(out) == set(card) and all(isinstance(a, dict) for a in actions) \
                and len(actions) == len(card.get("actions") or []):
            return _map_conf(_keep_conf(card, out))
    raise RuntimeError("card_translation_failed")


QUICK_SYSTEM = """Translate every string value in this JSON into {target}. It is a first take on a competitor-research job.
Keep the structure, evidence IDs (E1, E23 …), numbers, URLs and product names unchanged. Do not add, drop, soften or
strengthen any claim. Output only valid JSON; never put an ASCII double quote inside a string value."""


async def translate_quick(llm, quick: dict, target: str) -> dict:
    """Translate a running job's first take (headline and points) for the other page language; sources stay as collected."""
    points = quick.get("points") or []
    src = {"headline": quick.get("headline") or "",
           "points": [{"text": p.get("text") or "", "so_what": p.get("so_what") or ""} for p in points]}
    zh = target == "zh"
    for _ in range(2):
        raw = await llm.chat(QUICK_SYSTEM.format(target="Simplified Chinese" if zh else "English"),
                             json.dumps(src, ensure_ascii=False), max_tokens=2000, temperature=0.1)
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip())
        try:
            out = json.loads(raw)
        except ValueError:
            continue
        got = out.get("points") if isinstance(out, dict) else None
        if not isinstance(got, list) or len(got) != len(points) or not all(isinstance(p, dict) for p in got):
            continue
        texts = [str(p.get("text") or "") for p in got]
        if any(set(ID.findall(a["text"])) != set(ID.findall(b)) or not b.strip() for a, b in zip(src["points"], texts)):
            continue
        joined = " ".join(texts)
        if bool(CJK.search(joined)) != zh:
            continue
        return {**quick, "headline": str(out.get("headline") or ""),
                "points": [{**p, "text": t, "so_what": str(g.get("so_what") or "") if p.get("so_what") else ""}
                           for p, t, g in zip(points, texts, got)]}
    raise RuntimeError("quick_translation_failed")


APPENDIX = "## Appendix: Evidence table"


async def english_appendix(llm, markdown: str, rows_per_call: int = 40, concurrency: int = 8) -> str:
    """An English report is written in English; only the collected evidence rows may still hold Chinese text.
    Translate those rows in parallel; a chunk that fails the faithfulness check stays as collected."""
    head, sep, tail = markdown.partition(APPENDIX)
    if not sep or not CJK.search(tail):
        return markdown
    lines = tail.split("\n")
    rows = [n for n, ln in enumerate(lines) if ln.startswith("| E") and CJK.search(ln)]
    sem = asyncio.Semaphore(concurrency)

    async def one(chunk):
        src = "\n".join(lines[n] for n in chunk)
        try:
            out = (await _section(llm, src, sem)).split("\n")
        except (RuntimeError, ValueError):
            return
        if len(out) == len(chunk):
            for n, ln in zip(chunk, out):
                lines[n] = ln
    await asyncio.gather(*(one(rows[i:i + rows_per_call]) for i in range(0, len(rows), rows_per_call)))
    return head + sep + "\n".join(lines)


async def to_english(llm, markdown: str, card: dict, concurrency: int = 16) -> dict:
    return await to_language(llm, markdown, card, "en", concurrency)


async def to_language(llm, markdown: str, card: dict, target: str, concurrency: int = 16) -> dict:
    """Translate a finished v2 report (Markdown + verdict card) into ``target`` ("en" or "zh")."""
    sem = asyncio.Semaphore(concurrency)
    card_task = asyncio.create_task(translate_card(llm, card, target))
    try:
        parts = await asyncio.gather(*(_section(llm, p, sem, target) for p in _sections(markdown)))
    except BaseException:
        card_task.cancel()
        raise
    return {"markdown": "\n".join(parts), "card": await card_task}
