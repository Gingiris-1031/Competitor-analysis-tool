"""Evidence registry: every fact a chapter may cite gets an ID, entity, source URL and date."""
import re

BLOCKED_PAGE_MARKERS = (
    "just a moment", "one more step", "attention required", "verify you are human", "checking your browser",
    "enable javascript and cookies", "cf-browser-verification", "captcha", "access denied", "page not found",
    "404 not found", "we hit a snag", "something went wrong", "domain for sale", "buy this domain",
    "parked domain", "this site can’t be reached", "error 1020", "too many requests",
)


def blocked_reason(*texts) -> str | None:
    """Return the marker when page text is a challenge/error/parked page rather than the product."""
    blob = " ".join(t for t in texts if isinstance(t, str)).lower()
    if not blob.strip():
        return "empty_page"
    for marker in BLOCKED_PAGE_MARKERS:
        if marker in blob:
            return marker
    return None


class Registry:
    def __init__(self, audit_date: str):
        self.audit_date = audit_date
        self.items: list[dict] = []
        self.gaps: list[dict] = []
        self.lang = "zh"  # language the report is written in; English reports see English evidence labels

    def add(self, entity: str, kind: str, claim: str, url: str = "", date: str = "",
            source: str = "", confidence: str = "high") -> str:
        eid = f"E{len(self.items) + 1}"
        self.items.append({"id": eid, "entity": entity, "kind": kind, "claim": re.sub(r"\s+", " ", claim).strip(),
                           "url": url, "date": date or self.audit_date, "source": source,
                           "confidence": confidence})
        return eid

    def gap(self, entity: str, kind: str, reason: str, impact: str = ""):
        self.gaps.append({"entity": entity, "kind": kind, "reason": reason, "impact": impact})

    def ids(self) -> set[str]:
        return {i["id"] for i in self.items}

    def coverage(self) -> str:
        by: dict = {}
        for i in self.items:
            by.setdefault(i["entity"], {}).setdefault(i["kind"], []).append(i["id"])
        lines = [f"- {ent}：" + "；".join(f"{k}（{','.join(ids[:6])}{'…' if len(ids) > 6 else ''}）" for k, ids in kinds.items())
                 for ent, kinds in by.items()]
        return ("本次已采集的全部数据类别（本章证据表只列与本章相关的条目，其余在别章使用；"
                "不要把这里列出的类别写成「未采集」「缺失」）：\n" + "\n".join(lines))

    def render(self, kinds: tuple | None = None, lang: str | None = None) -> str:
        from .quick import claim_label, source_label
        lang = lang or self.lang
        rows = [i for i in self.items if not kinds or i["kind"] in kinds or i["kind"] == "brand_brief"]
        lines = [f"[{i['id']}] {i['entity']} · {i['kind']} · {source_label(i['source'], lang)} · {i['date']}"
                 f"{' · ' + i['url'] if i['url'] else ''}\n    {claim_label(i['claim'], lang)}" for i in rows]
        if self.gaps:
            gaps = [g for g in self.gaps if not kinds or g["kind"] in kinds]
            if gaps and lang == "en":
                lines.append("Gaps (our collection failed or the third party had no data; this does not mean the thing is "
                             "missing; never write that the site is down, lacks a title/description, has no pricing page "
                             "or has no such channel). Reasons are in Chinese: restate them in English, never copy the Chinese:")
                lines += [f"- {g['entity']} · {g['kind']}: {g['reason']}" for g in gaps]
            elif gaps:
                lines.append("缺口（我方采集失败或第三方无数据，不代表不存在；不许写成对方网站打不开、没有标题/描述、"
                             "没有价格页或没有该渠道）：")
                lines += [f"- {g['entity']} · {g['kind']}：{g['reason']}" for g in gaps]
        return "\n".join(lines)
