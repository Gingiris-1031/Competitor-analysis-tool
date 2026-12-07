"""Run v2 growth-plan reports as background jobs shared by the web API and MCP.

Credits are charged by the caller before ``start``; this module refunds them
when a job fails or finishes below the sellable bar.
"""
import asyncio
import logging
import os
import uuid
from urllib.parse import urlparse

from modules.credit_catalog import MAX_GROWTH_PLAN_COMPETITORS, report_v2_mode

from .engine import Engine
from .translate import to_english

log = logging.getLogger(__name__)

TASK = "run_growth_plan"
JOB_TIMEOUT_S = int(os.getenv("ANALOOK_REPORT_V2_TIMEOUT_S", "2400"))
STAGES = ("collect", "research", "plan", "review", "done")

jobs: dict[str, dict] = {}


def enabled_for(user: dict | None) -> bool:
    mode = report_v2_mode()
    if mode == "on":
        return True
    if mode != "internal" or not user:
        return False
    emails = {e.strip().lower() for e in os.getenv("ANALOOK_INTERNAL_EMAILS", "").split(",") if e.strip()}
    ids = {i.strip() for i in os.getenv("ANALOOK_INTERNAL_USER_IDS", "").split(",") if i.strip()}
    return (user.get("email") or "").lower() in emails or str(user.get("id")) in ids


def _entity(url: str, name: str | None = None) -> dict | None:
    raw = (url or "").strip()
    if not raw:
        return None
    if "://" not in raw:
        raw = "https://" + raw
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https") or "." not in parsed.netloc:
        return None
    host = parsed.netloc.lower().removeprefix("www.")
    return {"name": (name or "").strip() or host.split(".")[0].capitalize(), "url": f"{parsed.scheme}://{parsed.netloc}"}


def validate(body: dict) -> tuple[dict | None, str | None]:
    """Normalise {own_url, own_name, competitor_urls, lang} into an engine spec."""
    brand = _entity(body.get("own_url") or body.get("url") or "", body.get("own_name") or body.get("product_name"))
    if not brand:
        return None, "own_url must be an http(s) website"
    raw = body.get("competitor_urls") or body.get("competitors") or []
    if isinstance(raw, str):
        raw = [u for u in raw.replace("\n", ",").split(",")]
    comps, seen = [], {brand["url"]}
    for item in raw:
        ent = _entity(item.get("url", ""), item.get("name")) if isinstance(item, dict) else _entity(str(item))
        if ent and ent["url"] not in seen:
            seen.add(ent["url"])
            comps.append(ent)
    if not 1 <= len(comps) <= MAX_GROWTH_PLAN_COMPETITORS:
        return None, f"competitor_urls needs 1-{MAX_GROWTH_PLAN_COMPETITORS} websites other than own_url"
    lang = (body.get("lang") or "zh").strip().lower()
    if lang not in ("zh", "en"):
        return None, "lang must be zh or en"
    return {"brand": brand, "competitors": comps, "lang": lang}, None


def public_view(job_id: str, job: dict) -> dict:
    res = job.get("result") or {}
    view = {
        "job_id": job_id,
        "task": TASK,
        "status": job["status"],
        "stage": job.get("stage"),
        "product": job["spec"]["brand"],
        "competitors": job["spec"]["competitors"],
        "lang": job["spec"]["lang"],
        "card": job.get("card") or res.get("card"),
        "refunded": bool(job.get("refunded")),
    }
    if job["status"] in ("completed", "below_bar"):
        view.update(
            score=res.get("score"),
            sellable=job["status"] == "completed",
            markdown=res.get("markdown"),
            evidence=res.get("evidence"),
            gaps=res.get("gaps"),
            timing=res.get("timing"),
        )
    if job["status"] == "failed":
        view["error"] = job.get("error")
    return view


async def _refund(job: dict, reason: str) -> None:
    if job.get("refunded") or not job.get("credit_charge"):
        return
    from modules import credit_service

    try:
        await credit_service.refund(job["credit_charge"], reason=reason)
        job["refunded"] = True
    except Exception:
        log.exception("report_v2 refund failed")


def _card_ready(card: dict) -> bool:
    return bool(card.get("verdict")) and len(card.get("actions") or []) == 3


async def _run(job_id: str, persist) -> None:
    job = jobs[job_id]
    spec = job["spec"]
    eng: Engine | None = None

    def progress(event, *args):
        if event == "collected":
            job["stage"] = "research"
        elif event == "chapter" and args and str(args[0]).startswith("B"):
            job["stage"] = "plan"
        elif event == "scored":
            job["stage"] = "review"
        if spec["lang"] == "zh" and eng is not None and not job.get("card") and _card_ready(eng.card):
            job["card"] = dict(eng.card)

    eng = Engine(spec["brand"], spec["competitors"], lang="zh", progress=progress)
    try:
        res = await asyncio.wait_for(eng.run(), timeout=JOB_TIMEOUT_S)
        if spec["lang"] == "en":
            job["stage"] = "translate"
            res.update(await asyncio.wait_for(to_english(eng.llm, res["markdown"], res["card"]), timeout=900))
    except Exception as exc:
        log.exception("report_v2 job %s failed", job_id)
        job.update(status="failed", stage="done", error=type(exc).__name__)
        await _refund(job, "run_growth_plan_failed_refund")
        persist(job_id, job)
        return
    job["result"] = res
    job["card"] = res.get("card") or job.get("card")
    job["stage"] = "done"
    if res["status"] == "sellable":
        job["status"] = "completed"
    else:
        job["status"] = "below_bar"
        await _refund(job, "run_growth_plan_below_bar_refund")
    persist(job_id, job)


def start(user: dict, spec: dict, charge: dict | None, persist, *, surface: str = "web") -> str:
    job_id = f"gp-{uuid.uuid4().hex[:10]}"
    jobs[job_id] = {
        "status": "running", "stage": "collect", "spec": spec, "user_id": str(user["id"]),
        "surface": surface, "credit_charge": charge, "refunded": False,
    }
    asyncio.create_task(_run(job_id, persist))
    return job_id


async def refund_unfinished() -> int:
    """Refund jobs a shutdown would orphan; call from the app's lifespan exit."""
    count = 0
    for job in jobs.values():
        if job["status"] == "running":
            job.update(status="failed", error="ServerRestart")
            await _refund(job, "run_growth_plan_restart_refund")
            count += 1
    return count
