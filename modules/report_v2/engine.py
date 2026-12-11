"""Orchestrates collect → A chapters → card/A0 → B chapters → redlines + score → targeted rewrites."""
import asyncio
import json
import re
import time

from . import chapters as C
from . import playbooks as P
from . import redlines as R
from . import scorer as S
from .collect import collect
from .oss import collect_oss
from .llm import LLM

SELL_SCORE = S.SELL_SCORE
LENGTH_FACTOR = 0.7
A_MAX_CHARS, B_MAX_CHARS = 12000, 15000
FIT_SYSTEM = (
    "你是报告编辑。这一章现在 {now} 字，必须压缩到 {limit} 字以内（约删掉 {cut}%），只输出改好的本章 Markdown。"
    "必须保留：章节标题、每条判断和它的置信度、证据编号（如 E12）、所有带出处的数字、最后的「所以我们该：」行。"
    "删掉：重复的证据复述、铺垫、和其它章节重复的背景；表格只留决策需要的行。不要新增任何事实或数字。"
)
PATCH_SYSTEM = (
    "你是报告编辑。下面这一章被审稿人指出了具体问题。只改有问题的句子或表格行，其余一字不动。"
    '只输出 JSON：{"edits":[{"old":"原文中一字不差的片段","new":"改好的片段"}]}。'
    "改法：数字缺证据编号的，补上证据表里对应的编号；证据表里找不到的数字，删掉这个数字或整句；"
    "把一家公司的事实写到另一家的，按证据表改正；结论与数据矛盾的，按数据改结论并降低置信度；"
    "整段英文要翻译成中文，必须保留的原文用「」括起。不要新增证据表里没有的事实或数字，不要删「所以我们该：」行。"
)
EN_EDIT = ("本章是英文报告：保持英文，原文里的中文要译成英文；决策行是「**So we should:**」，不能删；"
           "置信度格式为 (Confidence: High | E3)；计划类数字在同一句写 assumption/budget/target/estimate/benchmark 之一。")
STRIPPABLE = {"unsourced_number", "english_leak", "chinese_leak", "entity_mixup", "conclusion_contradicts_data",
              "conflict_averaged"}
_dec = R.has_decision
TAG_PIPE = re.compile(r"(\(Confidence: [^|()]*?) \| ")
TOTAL_WORD = re.compile(r"合计|总计|小计|\btotal\b|\bsum\b", re.I)
RANK_SYSTEM = (
    "你是报告编辑。这一章超长，要删掉一部分句子或表格行。下面每行是一个可删单元，格式为「序号｜内容」。"
    "按「最该删」到「最不该删」排序，把至少一半单元的序号列出来。优先删：重复别处的背景、证据复述、铺垫、"
    "对决策没用的表格行；尽量保留：带置信度的判断、带证据编号的关键数字、直接支撑「所以我们该」的句子。"
    '只输出 JSON：{"drop":[序号,...]}'
)
_SENT = re.compile(r"[^。！？；\n]+?(?:[。！？；]|[.!?;](?=\s)|$)")
_TABLE_SEP = re.compile(r"^\|?\s*:?-{3,}")


def _units(text: str) -> list:
    """Split a chapter into [line_index, piece, droppable] units: table rows and prose sentences."""
    lines, out = text.split("\n"), []
    for i, ln in enumerate(lines):
        st = ln.strip()
        nxt = lines[i + 1].strip() if i + 1 < len(lines) else ""
        if not st or st.startswith("#") or _dec(ln) or _TABLE_SEP.match(st) or (st.startswith("|") and _TABLE_SEP.match(nxt)):
            out.append([i, ln, False])
        elif st.startswith("|") or re.match(r"(?:[-*>]|\d+[.、)]|\*\*)", st):
            out.append([i, ln, True])
        else:
            out += [[i, piece, True] for piece in _SENT.findall(ln)] or [[i, ln, False]]
    return out


def trim_to_fit(text: str, max_chars: int, order: list) -> str:
    """Drop droppable units in the given priority order, then from the end, until the chapter fits."""
    units = _units(text)
    droppable = [n for n, u in enumerate(units) if u[2]]
    ranked = [n for n in order if n in droppable] + [n for n in reversed(droppable) if n not in order]
    dropped, size = set(), len(text)
    for n in ranked:
        if size <= max_chars:
            break
        dropped.add(n)
        size -= len(units[n][1])
    lines = {}
    for n, (i, piece, _) in enumerate(units):
        lines.setdefault(i, [])
        if n not in dropped:
            lines[i].append(piece)
    kept = [("".join(p) if p else None) for _, p in sorted(lines.items())]
    rows = [ln for ln in kept if ln is not None]
    out = []
    for j, ln in enumerate(rows):
        st = ln.strip()
        if st.startswith("|") and (_TABLE_SEP.match(st) or (j + 1 < len(rows) and _TABLE_SEP.match(rows[j + 1].strip()))):
            k = j + (1 if _TABLE_SEP.match(st) else 2)
            if not (k < len(rows) and rows[k].strip().startswith("|")):
                continue
        out.append(ln)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out))


_CARD_EN = {"## 结论卡": "## Verdict card", "**一句话判断：**": "**Verdict:**", "**对手关键转折：**": "**Competitor pivots:**",
            "**最有效获客渠道：**": "**Best acquisition channel:**", "**可借鉴：**": "**Borrow:**", "**要避开：**": "**Avoid:**",
            "**下一步 3 个动作：**": "**Next 3 actions:**", " 依据：": " Basis: ",
            "| 动作 | 为什么 | 预算 | 负责人 | 指标 | 停止条件 | 置信度 | 详见 |":
            "| Action | Why | Budget | Owner | Metric | Stop rule | Confidence | See |"}


def render_card(card: dict, lang: str = "zh") -> str:
    md = _render_card_zh(card)
    if lang != "en":
        return md
    md = re.sub(r"（置信度：([^｜）]*)(?:｜([^）]*))?）", lambda m: f" (Confidence: {m.group(1)}{' | ' + m.group(2) if m.group(2) else ''})", md)
    for zh, en in _CARD_EN.items():
        md = md.replace(zh, en)
    return md


def _render_card_zh(card: dict) -> str:
    def tag(item):
        ev = ",".join(item.get("evidence") or [])
        return f"（置信度：{item.get('confidence') or item.get('verdict_confidence')}{'｜' + ev if ev else ''}）"
    lines = ["## 结论卡", f"**一句话判断：** {card.get('verdict', '')}"
             f"（置信度：{card.get('verdict_confidence')}{'｜' + ','.join(card.get('verdict_evidence') or []) if card.get('verdict_evidence') else ''}）",
             f"**对手关键转折：** {(card.get('pivots') or {}).get('text', '')}{tag(card.get('pivots') or {})}",
             f"**最有效获客渠道：** {(card.get('best_channel') or {}).get('text', '')}{tag(card.get('best_channel') or {})}",
             "", "**可借鉴：**"]
    lines += [f"{n}. {i.get('text')}{tag(i)}" + (f" 依据：{i['basis']}" if i.get("basis") else "") for n, i in enumerate(card.get("borrow") or [], 1)]
    lines += ["", "**要避开：**"]
    lines += [f"{n}. {i.get('text')}{tag(i)}" for n, i in enumerate(card.get("avoid") or [], 1)]
    lines += ["", "**下一步 3 个动作：**", "", "| 动作 | 为什么 | 预算 | 负责人 | 指标 | 停止条件 | 置信度 | 详见 |", "|---|---|---|---|---|---|---|---|"]
    for a in card.get("actions") or []:
        cells = [a.get("action"), a.get("why"), a.get("budget"), a.get("owner"), a.get("metric"), a.get("stop_rule"),
                 f"{a.get('confidence')}{'｜' + ','.join(a.get('evidence') or []) if a.get('evidence') else ''}", a.get("chapter")]
        lines.append("| " + " | ".join(str(c or "").replace("|", "/") for c in cells) + " |")
    return "\n".join(lines)



def best_round(rounds: list) -> int:
    """Ship the highest-scoring round without redlines; a later patch or a failed judge must not undo it."""
    clean = [n for n, r in enumerate(rounds) if not r["redlines"] and r["score"] > 0]
    return max(clean, key=lambda n: (rounds[n]["score"], n)) if clean else len(rounds) - 1

class Engine:
    kind = "plan"
    lang = "zh"
    a_chapters, b_chapters = C.chapter_set()
    rubric = S.RUBRIC

    def __init__(self, brand: dict, competitors: list, *, lang="zh", market_db=None, target=SELL_SCORE, max_rounds=3,
                 data_budget_usd=4.0, concurrency=12, progress=None, on_draft=None, kind="plan"):
        self.on_draft = on_draft
        self.kind = kind
        self.a_chapters, self.b_chapters = C.chapter_set(kind)
        self.rubric = S.rubric_for(kind)
        self.brand, self.competitors = brand, competitors
        self.lang, self.market_db, self.target, self.max_rounds = lang, market_db, target, max_rounds
        self.data_budget = data_budget_usd
        self.llm = LLM()
        self.sem = asyncio.Semaphore(concurrency)
        self.progress = progress or (lambda *a: None)
        self.chapters: dict = {}
        self.card: dict = {}

    def _cap(self, part: str) -> int:
        cap = A_MAX_CHARS if part == "A" else B_MAX_CHARS
        return int(cap * C.EN_WORDS) if self.lang == "en" else cap

    def _card_md(self) -> str:
        return render_card(self.card, self.lang)

    def _sys(self, cid, title, max_chars):
        return C.writer_system(cid, title, max_chars, brand=self.brand["name"],
                               competitors="、".join(c["name"] for c in self.competitors), lang=self.lang,
                               audit_date=self.audit_date, kind=self.kind)

    async def _write(self, cid, fixes=None):
        spec = next((c for c in self.a_chapters + self.b_chapters if c[0] == cid), None)
        if cid == "A0":
            title, max_chars, instr = "决策摘要", 900, C.A0_SYSTEM_EXTRA
            research = [self.chapters[k] for k in sorted(self.chapters) if k.startswith("A") and k != "A0"]
            context = ("结论卡（A0 的主渠道、优先级和判断必须与它一致，不得矛盾）：\n" + self._card_md() +
                       ("\n\n已完成的研究章节：\n\n" + "\n\n".join(research) if research else
                        "\n\n证据表：\n" + self.reg.render() + "\n\n" + self.reg.coverage()))
        elif cid.startswith("A"):
            _, title, kinds, max_chars, instr = spec
            context = "证据表：\n" + self.reg.render(kinds) + "\n\n" + self.reg.coverage()
        else:
            _, title, deps, max_chars, instr = spec
            context = ("结论卡：\n" + self._card_md() + "\n\n相关研究章节：\n\n" +
                       "\n\n".join(self.chapters.get(d, "") for d in deps) +
                       "\n\n证据 ID 只能引用研究章节里出现过的 ID。")
            if cid in ("B1", "B6") or self.kind == "oss":
                context += "\n\n完整证据表（写对比和事实时以此为准）：\n" + self.reg.render()
        user = f"{context}\n\n本章任务：{instr}\n\n{P.notes(cid, self.kind)}"
        if fixes:
            user += ("\n\n这是上一版本章：\n" + self.chapters.get(cid, "") +
                     "\n\n审稿意见（必须全部修正，其余保持）：\n- " + "\n- ".join(fixes[:12]))
        async with self.sem:
            text = await self.llm.chat(self._sys(cid, title, int(self._limits().get(cid, max_chars) * LENGTH_FACTOR)), user,
                                       role="writer" if fixes else "draft", max_tokens=6000 if cid == "B6" else 3500)
        self.chapters[cid] = text
        self.progress("chapter", cid)

    async def _fit(self, text: str, max_chars: int, attempts: int = 1, cid: str = "") -> str:
        """Compress an over-long chapter once, then drop the least useful sentences or rows until it fits."""
        best = text
        for _ in range(attempts):
            if len(best) <= max_chars:
                break
            target = int(max_chars * 0.85)
            sys = FIT_SYSTEM.format(now=len(best), limit=target, cut=max(10, round(100 - 100 * target / len(best))))
            if self.lang == "en":
                sys += "（字数按字符计）" + EN_EDIT
            try:
                async with self.sem:
                    fitted = await self.llm.chat(sys, best, max_tokens=6000 if max_chars > 3000 else 3500, temperature=0.1)
            except (RuntimeError, ValueError):
                break
            if not fitted.strip() or len(fitted) >= len(best) or (_dec(text) and not _dec(fitted)):
                break
            best = fitted
        if len(best) > max_chars:
            best = trim_to_fit(best, max_chars, await self._rank(best, cid))
        return best

    async def _rank(self, text: str, cid: str = "") -> list:
        """Ask which sentences or rows matter least; trim_to_fit enforces the budget either way."""
        listing = "\n".join(f"{n}｜{u[1].strip()}" for n, u in enumerate(_units(text)) if u[2])
        keep = "；".join(crit for _, _, _, chs, crit in self.rubric if cid in chs)
        if keep:
            listing = f"评分要求本章具备这些要素，每类至少留一例，不要整类删光：{keep}\n\n{listing}"
        try:
            async with self.sem:
                data = await self.llm.chat_json(RANK_SYSTEM, listing, max_tokens=1500, temperature=0.1)
            return [int(n) for n in data.get("drop") or []]
        except Exception:
            return []

    async def _patch(self, cid: str, problems: list) -> None:
        """Fix flagged sentences in place instead of rewriting the chapter, so fixes do not create new problems."""
        text = self.chapters.get(cid)
        if not text:
            return
        user = f"本章原文：\n{text}\n\n审稿指出的问题：\n- " + "\n- ".join(problems[:12])
        if cid == "A0":
            user += "\n\n结论卡（改后的 A0 必须与它一致）：\n" + self._card_md()
        try:
            async with self.sem:
                data = await self.llm.chat_json(PATCH_SYSTEM + (EN_EDIT if self.lang == "en" else ""), user, max_tokens=3000, temperature=0.1,
                                                cached=f"证据表：\n{self.reg.render()[:30000]}")
        except (RuntimeError, ValueError, json.JSONDecodeError):
            return
        for e in data.get("edits") or []:
            old, new = str(e.get("old") or ""), str(e.get("new") or "")
            if old and old in text and not (_dec(old) and not _dec(new)):
                text = text.replace(old, new, 1)
        self.chapters[cid] = text
        self.progress("patched", cid)

    def _strip_units(self, issues: list) -> None:
        """Last resort: drop the table row, line or sentence that still breaks a redline after it was patched."""
        for i in issues:
            unit = (i.get("detail") or i.get("quote") or "").replace("\\|", "|").strip()
            cid = next((c.strip() for c in str(i.get("chapter") or "").replace("/", ",").split(",")
                        if c.strip() in self.chapters and unit[:60] in self.chapters[c.strip()]), None)
            if i["type"] not in STRIPPABLE or cid is None or len(unit) < 8:
                continue
            text, head = self.chapters[cid], unit[:60]
            line = next((ln for ln in text.splitlines() if head in ln), None)
            if line is None or _dec(line) and _dec(unit):
                continue
            if line.strip().startswith("|") or i["type"] in ("english_leak", "chinese_leak") or line.strip() == unit or len(unit) >= len(line.strip()) * 0.8:
                text = text.replace(line + "\n", "", 1) if line + "\n" in text else text.replace(line, "", 1)
            else:
                m = re.search(re.escape(head.rstrip("。！？；.!?;")) + r"[^。！？；\n]*?(?:[。！？；]|[.!?;](?=\s|$)|$)", line)
                text = text.replace(m.group(0), "", 1) if m else text
            self.chapters[cid] = text

    def _clear_last_redlines(self, final: dict) -> None:
        """An over-the-bar report blocked only by sentence-level redlines from the last judge pass: drop those
        sentences, then re-check. It stays blocked if any redline is still found or a flagged quote survives."""
        if final["score"] < SELL_SCORE or not final["redlines"] or any(r["type"] not in STRIPPABLE for r in final["redlines"]):
            return
        squash = lambda t: re.sub(r"[\s*`_#>\\]+", "", str(t))
        for r in final["redlines"]:
            head = (r.get("detail") or r.get("quote") or "").strip()[:60]
            for text in self.chapters.values():
                for table in re.findall(r"(?:^[ \t]*\|.*\n?)+", text, re.M):
                    # A budget row or a row under a total cannot go: the budget or total would no longer add up.
                    rows = [ln for ln in table.splitlines() if squash(head) in squash(ln)]
                    if squash(head) in squash(table) and (TOTAL_WORD.search(text) or not rows or any("$" in ln for ln in rows)):
                        return
        kept = dict(self.chapters)
        self._strip_units(final["redlines"])
        text = squash("\n".join(self._checkable().values()))
        left = R.redlines(R.check(self._checkable(), self.card, self.reg.ids(), self.lang, self.audit_date,
                                  evidence_text=self.reg.render(), brand=self.brand["name"], limits=self._limits()))
        left += [r for r in final["redlines"] if squash((r.get("quote") or r.get("detail") or "")[:60]) in text]
        if left:
            self.chapters = kept
            return
        final["stripped"], final["redlines"] = final.get("stripped", []) + final["redlines"], []

    async def _clear_card_redlines(self, final: dict) -> None:
        """Sentence stripping cannot touch the verdict card, so card redlines in an over-the-bar report are fixed by
        rewriting the card. The new card is judged once more and kept only if nothing on it is flagged."""
        if final["score"] < SELL_SCORE or not final["redlines"] or any(r["type"] not in STRIPPABLE for r in final["redlines"]):
            return
        squash = lambda t: re.sub(r"[\s*`_#>\\]+", "", str(t))
        quote = lambda r: squash((r.get("quote") or r.get("detail") or "")[:60])
        on_card = [r for r in final["redlines"] if r.get("chapter") not in self.chapters and quote(r)
                   and quote(r) in squash(self._card_md())]
        if not on_card:
            return
        kept = json.loads(json.dumps(self.card))
        await self._card([f"[{r['type']}] {r.get('quote') or r.get('detail', '')} {r.get('why', '')}".strip() for r in on_card])
        card_md = squash(self._card_md())
        left = R.redlines(R.check({"card": self._card_md()}, self.card, self.reg.ids(), self.lang, self.audit_date,
                                  evidence_text=self.reg.render(), brand=self.brand["name"]))
        if any(quote(r) in card_md for r in on_card):
            left = left or [None]
        new_in_chapters = []
        if not left:
            try:
                judged = await S.score(self.llm, self.markdown(), self.reg.render(), passes=1, rubric=self.rubric)
                flagged = await S.verify(self.llm, judged["redlines"], self._checkable(), self.reg.render())
                if judged["total"] < SELL_SCORE:
                    left = [None]
                else:
                    left = [r for r in flagged if quote(r) and quote(r) in card_md]
                    known = {quote(r) for r in final["redlines"]}
                    new_in_chapters = [r for r in flagged if r not in left and quote(r) not in known]
            except (RuntimeError, ValueError):
                left = [None]
        if left:
            self.card = kept
            return
        final["stripped"] = final.get("stripped", []) + on_card
        final["redlines"] = [r for r in final["redlines"] if r not in on_card] + new_in_chapters

    async def _enforce_length(self, passes: int = 3):
        """Shave only the excess 字数 over each cap, taking it first from chapters past their own limit."""
        lim, wc = self._limits(), R.word_count
        for _ in range(passes):
            jobs = []
            for part, cap in (("A", self._cap("A")), ("B", self._cap("B"))):
                keys = [k for k in self.chapters if k.startswith(part) and wc(self.chapters[k])]
                size = {k: wc(self.chapters[k]) for k in keys}
                total = sum(size.values())
                if total <= cap:
                    continue
                over = {k: max(0, size[k] - lim[k]) for k in keys}
                cut = total - int(cap * 0.97)
                if sum(over.values()) >= cut:
                    share = {k: cut * over[k] / sum(over.values()) for k in keys}
                else:
                    share = {k: cut * size[k] / total for k in keys}
                jobs += [(k, int(len(self.chapters[k]) * (1 - share[k] / size[k]))) for k in keys if share[k] >= 1]
            if not jobs:
                return

            async def fit(k, budget):
                self.chapters[k] = await self._fit(self.chapters[k], budget, cid=k)
            await asyncio.gather(*(fit(k, b) for k, b in jobs))

    def _length_issues(self) -> list:
        issues = []
        for part, cap in (("A", self._cap("A")), ("B", self._cap("B"))):
            sizes = {k: R.word_count(v) for k, v in self.chapters.items() if k.startswith(part)}
            total = sum(sizes.values())
            if total > cap:
                worst = max(sizes, key=sizes.get)
                issues.append({"type": "report_over_length", "chapter": worst,
                               "detail": f"{part} 部分共 {total} 字，超过上限 {cap} 字；本章最长，压缩到 {self._limits()[worst]} 字以内"})
        return issues

    async def _card(self, fixes=None):
        research = [self.chapters[k] for k in sorted(self.chapters) if k.startswith("A") and k != "A0"]
        source = ("研究章节：\n\n" + "\n\n".join(research) if research else
                  "证据表（研究章节尚未写，直接根据证据下判断）：\n" + self.reg.render() + "\n\n" + self.reg.coverage())
        user = source + "\n\n输出格式：\n" + C.CARD_SCHEMA
        if fixes:
            user += "\n\n上一版结论卡：\n" + json.dumps(self.card, ensure_ascii=False) + "\n\n必须修正：\n- " + "\n- ".join(fixes)
        sys = C.CARD_SYSTEM.format(lang_rule=C.LANG_RULES.get(self.lang, C.LANG_RULES["zh"]), brand=self.brand["name"],
                                   competitors="、".join(c["name"] for c in self.competitors))
        if self.lang == "en":
            sys += C.EN_CARD_RULES
        for attempt in range(3):
            try:
                self.card = await self.llm.chat_json(sys, user, max_tokens=6000, temperature=0.2 + 0.1 * attempt)
                if not R.check_card(self.card):
                    break
            except (ValueError, json.JSONDecodeError) as exc:
                self.progress("card_retry", attempt, str(exc)[:80])
        self.progress("chapter", "card")

    async def preview(self, col: dict) -> dict:
        """Free preview of a growth plan: the verdict card and A0 written straight from the evidence, one fix pass."""
        self.reg, self.audit_date = col["registry"], col["audit_date"]
        self.reg.lang = self.lang
        await self._card()
        await self._write("A0")
        issues = R.check({"A0": self.chapters["A0"]}, self.card, self.reg.ids(), self.lang, self.audit_date,
                         evidence_text=self.reg.render(), brand=self.brand["name"], limits={"A0": self._limits()["A0"]})
        red = [f"[{i['type']}] {i.get('detail') or i.get('quote', '')}".strip() for i in R.redlines(issues)
               if str(i.get("chapter") or "").startswith("A0")]
        if red:
            await self._patch("A0", red)
        return {"card": self.card, "markdown": self.preview_markdown(), "llm_usage": self.llm.usage}

    def preview_markdown(self) -> str:
        from .quick import claim_label, source_label
        en = self.lang == "en"
        names = (", " if en else "、").join(c["name"] for c in self.competitors)
        title = (f"# {self.brand['name']} × {names}: competitor research and execution plan" if en
                 else f"# {self.brand['name']} × {names}：竞品研究与执行方案")
        head = (f"Collected on: {self.audit_date} | Free preview: verdict card and decision summary" if en
                else f"采集日期：{self.audit_date}｜免费预览：结论卡和决策摘要")
        a0 = self.chapters.get("A0", "")
        cited = set(re.findall(r"E\d+", a0 + json.dumps(self.card, ensure_ascii=False)))
        rows = [i for i in self.reg.items if i["id"] in cited]
        summary = f"Evidence cited in this preview ({len(rows)})" if en else f"本预览引用的证据（{len(rows)} 条）"
        body = [title, head, a0, f"<details><summary>{summary}</summary>",
                "\n".join(["| ID | Entity | Source | Date | Claim | Link |" if en else "| ID | 主体 | 来源 | 日期 | 内容 | 链接 |",
                           "|---|---|---|---|---|---|"] +
                          [f"| {i['id']} | {i['entity']} | {source_label(i['source'], self.lang)} | {i['date']} | "
                           f"{claim_label(i['claim'], self.lang)[:140].replace('|', '/')} | {i['url']} |" for i in rows]), "</details>"]
        md = "\n\n".join(body)
        return re.sub(r"(?m)^(\s*\|.*)$", lambda m: TAG_PIPE.sub(r"\1 \\| ", m.group(1)), md) if en else md

    def markdown(self) -> str:
        if self.lang == "en":
            return self._markdown_en()
        names = "、".join(c["name"] for c in self.competitors)
        if self.kind == "oss":
            title, role, part_a = f"# {names}：开源增长归因与 30 天发布计划", f"分析仓库：{names}", "# A 开源增长归因"
        elif self.kind == "audit":
            title, role, part_a = f"# {self.brand['name']}：增长诊断与 30 天方案", f"对标：{names or '本次未选'}", "# A 增长诊断"
        else:
            title, role, part_a = f"# {self.brand['name']} × {names}：竞品研究与执行方案", f"竞品：{names}", "# A 竞品研究"
        head = (f"{title}\n\n"
                f"采集日期：{self.audit_date}｜我方：{self.brand['name']}｜{role}｜"
                "置信度：高=两个独立来源或一手实抓；中=单一第三方来源或有依据的推断；低=基于行业基准的判断（附补证方式）")
        order = ["A0"] + [c[0] for c in self.a_chapters] + [c[0] for c in self.b_chapters]
        body = [head, render_card(self.card), part_a]
        body += [self.chapters[c] for c in order if c.startswith("A") and c in self.chapters]
        body += ["# B 执行方案"] + [self.chapters[c] for c in order if c.startswith("B") and c in self.chapters]
        body += ["## 附录：证据表", "| ID | 主体 | 类型 | 来源 | 日期 | 内容 | 链接 |", "|---|---|---|---|---|---|---|"]
        body += [f"| {i['id']} | {i['entity']} | {i['kind']} | {i['source']} | {i['date']} | {i['claim'][:140].replace('|', '/')} | {i['url']} |"
                 for i in self.reg.items]
        return "\n\n".join(body)

    def _markdown_en(self) -> str:
        from .quick import claim_label, source_label
        names = ", ".join(c["name"] for c in self.competitors)
        if self.kind == "oss":
            title, role, part_a = (f"# {names}: open-source growth attribution and 30-day launch plan",
                                   f"Repository: {names}", "# A Open-source growth attribution")
        elif self.kind == "audit":
            title, role, part_a = (f"# {self.brand['name']}: growth diagnosis and 30-day plan",
                                   f"Benchmarks: {names or 'none selected'}", "# A Growth diagnosis")
        else:
            title, role, part_a = (f"# {self.brand['name']} × {names}: competitor research and execution plan",
                                   f"Competitors: {names}", "# A Competitor research")
        head = (f"{title}\n\nCollected on: {self.audit_date} | Us: {self.brand['name']} | {role} | "
                "Confidence: High = two independent sources or a live capture; Medium = one third-party source or a reasoned "
                "inference; Low = a judgment from industry benchmarks (with how to verify)")
        order = ["A0"] + [c[0] for c in self.a_chapters] + [c[0] for c in self.b_chapters]
        body = [head, self._card_md(), part_a]
        body += [self.chapters[c] for c in order if c.startswith("A") and c in self.chapters]
        body += ["# B Execution plan"] + [self.chapters[c] for c in order if c.startswith("B") and c in self.chapters]
        body += ["## Appendix: Evidence table", "| ID | Entity | Type | Source | Date | Claim | Link |", "|---|---|---|---|---|---|---|"]
        body += [f"| {i['id']} | {i['entity']} | {i['kind']} | {source_label(i['source'], 'en')} | {i['date']} | "
                 f"{claim_label(i['claim'], 'en')[:140].replace('|', '/')} | {i['url']} |" for i in self.reg.items]
        # A confidence tag inside a table cell must not split the cell.
        return re.sub(r"(?m)^(\s*\|.*)$", lambda m: TAG_PIPE.sub(r"\1 \\| ", m.group(1)), "\n\n".join(body))

    def _limits(self):
        lim = {**{c[0]: c[3] for c in self.a_chapters + self.b_chapters}, "A0": 900}
        return {k: int(v * C.EN_WORDS) for k, v in lim.items()} if self.lang == "en" else lim

    def _checkable(self):
        return {**self.chapters, "card": self._card_md()}

    async def run(self) -> dict:
        t0 = time.time()
        if self.kind == "oss":
            col = await collect_oss(self.competitors[0], self.brand, data_budget_usd=self.data_budget)
        else:
            col = await collect(self.brand, self.competitors, market_db=self.market_db, data_budget_usd=self.data_budget,
                                use_similarweb="brand" if self.kind == "audit" else True)
        self.reg, self.audit_date = col["registry"], col["audit_date"]
        self.reg.lang = self.lang
        self.progress("collected", len(self.reg.items))
        t_collect = time.time() - t0
        await asyncio.gather(*[self._write(c[0]) for c in self.a_chapters])
        await self._card()
        await asyncio.gather(self._write("A0"), *[self._write(c[0]) for c in self.b_chapters])
        t_first = time.time() - t0
        if self.on_draft:
            self.on_draft(self.markdown())
        rounds, snapshots = [], []
        for rnd in range(self.max_rounds + 1):
            await self._enforce_length()
            issues = R.check(self._checkable(), self.card, self.reg.ids(), self.lang, self.audit_date,
                             evidence_text=self.reg.render(), brand=self.brand["name"], limits=self._limits())
            issues += self._length_issues()
            judged = None
            for _ in range(3):
                try:
                    judged = await S.score(self.llm, self.markdown(), self.reg.render(), rubric=self.rubric)
                    break
                except (RuntimeError, ValueError) as exc:
                    self.progress("judge_failed", str(exc)[:200])
            if judged is None:
                judged = {"total": 0, "items": [], "redlines": []}
            judge_red = await S.verify(self.llm, judged["redlines"], self._checkable(), self.reg.render())
            red = R.redlines(issues) + judge_red
            rounds.append({"round": rnd, "score": judged["total"], "items": judged["items"],
                           "redlines": red, "issues": issues, "judge_flagged": len(judged["redlines"]),
                           "chars": {p: sum(R.word_count(v) for k, v in self.chapters.items() if k.startswith(p)) for p in "AB"}})
            self.progress("scored", rnd, judged["total"], len(red), rounds[-1]["chars"])
            snapshots.append((dict(self.chapters), json.loads(json.dumps(self.card))))
            if (judged["total"] >= self.target and not red) or rnd == self.max_rounds:
                break
            fixes: dict = {}
            for i in (issues if rnd == 0 else R.redlines(issues)) + judge_red:
                for ch in str(i.get("chapter") or "card").replace("/", ",").split(","):
                    fixes.setdefault(ch.strip() or "card", []).append(
                        f"[{i['type']}] {i.get('detail') or i.get('quote', '')} {i.get('why', '')}".strip())
            card_fixes = [f for k in ("card", "结论卡", "Verdict card") for f in fixes.pop(k, [])]
            if judged["total"] >= SELL_SCORE:
                # Already over the bar: only the redlined sentences change, so the rest cannot regress.
                tasks = [self._patch(cid, f) for cid, f in fixes.items() if cid in self.chapters]
            elif rnd < self.max_rounds - 1:
                for item in judged["items"]:
                    if item["score"] < item["max"] * 0.8 and item["fix"]:
                        for ch in item["chapters"][:2]:
                            fixes.setdefault(ch, []).append(f"[{item['id']} {item['name']} {item['score']}/{item['max']}] {item['fix']}")
                tasks = [self._write(cid, f) for cid, f in fixes.items() if cid in self._limits()]
            else:
                tasks = [self._patch(cid, f) for cid, f in fixes.items() if cid in self.chapters]
            if card_fixes:
                # A0 and B chapters are rewritten against the corrected card, so they cannot contradict it.
                await self._card(card_fixes)
            await asyncio.gather(*tasks)
            if rnd == self.max_rounds - 1:
                await self._enforce_length()
                self._strip_units(judge_red + R.redlines(R.check(self._checkable(), self.card, self.reg.ids(), self.lang,
                                                                 self.audit_date, evidence_text=self.reg.render(),
                                                                 brand=self.brand["name"], limits=self._limits())))
        await self._clear_card_redlines(rounds[-1])
        self._clear_last_redlines(rounds[-1])
        snapshots[-1] = (dict(self.chapters), json.loads(json.dumps(self.card)))
        pick = best_round(rounds)
        self.chapters, self.card = snapshots[pick]
        final = rounds[pick]
        sellable = final["score"] >= SELL_SCORE and not final["redlines"]
        md = self.markdown()
        a_chars = sum(R.word_count(v) for k, v in self.chapters.items() if k.startswith("A"))
        b_chars = sum(R.word_count(v) for k, v in self.chapters.items() if k.startswith("B"))
        return {"status": "sellable" if sellable else "not_sellable", "score": final["score"], "rounds": rounds,
                "markdown": md, "card": self.card, "evidence": self.reg.items, "gaps": self.reg.gaps,
                "data_cost_usd": col["data_cost_usd"], "provider_calls": col["provider_calls"], "llm_usage": self.llm.usage,
                "a_chars": a_chars, "b_chars": b_chars,
                "timing": {"collect_s": round(t_collect), "first_draft_s": round(t_first), "total_s": round(time.time() - t0)}}
