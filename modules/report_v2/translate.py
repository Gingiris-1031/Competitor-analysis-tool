"""Turn a finished, quality-gated Chinese v2 report into English without touching its facts."""
import asyncio
import json
import re

CONF_EN = {"高": "high", "中": "medium", "低": "low"}
ID = re.compile(r"\bE\d+\b")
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
Keep keys, structure, evidence IDs, numbers and URLs unchanged. Output only the JSON."""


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


async def _section(llm, text: str, sem) -> str:
    if not CJK.search(text):
        return text
    for _ in range(2):
        async with sem:
            out = await llm.chat(SYSTEM, text, max_tokens=min(12000, len(text) * 3 + 500), temperature=0.1)
        out = re.sub(r"^```(?:markdown)?\s*|\s*```$", "", out.strip())
        if faithful(text, out):
            return out
    raise RuntimeError("translation_unfaithful")


def _map_conf(card):
    if isinstance(card, dict):
        return {k: (CONF_EN.get(v, v) if k in ("confidence", "verdict_confidence") else _map_conf(v)) for k, v in card.items()}
    if isinstance(card, list):
        return [_map_conf(v) for v in card]
    return card


async def translate_card(llm, card: dict) -> dict:
    if not card:
        return card
    raw = await llm.chat(CARD_SYSTEM, json.dumps(card, ensure_ascii=False), max_tokens=4000, temperature=0.1)
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip())
    out = json.loads(raw)
    if set(out) != set(card) or len(out.get("actions") or []) != len(card.get("actions") or []):
        raise RuntimeError("card_translation_shape")
    return _map_conf(out)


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
    sem = asyncio.Semaphore(concurrency)
    card_task = asyncio.create_task(translate_card(llm, card))
    try:
        parts = await asyncio.gather(*(_section(llm, p, sem) for p in _sections(markdown)))
    except BaseException:
        card_task.cancel()
        raise
    return {"markdown": "\n".join(parts), "card": await card_task}
