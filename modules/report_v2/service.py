"""Run v2 growth-plan reports as background jobs shared by the web API and MCP.

Credits are charged by the caller before ``start``; this module refunds them
when a job fails or finishes below the sellable bar.
"""
import asyncio
import json
import logging
import os
import re
import time
import uuid
from urllib.parse import unquote_plus, urlparse

from traceroot import observe, update_current_trace

from modules.credit_catalog import MAX_GROWTH_PLAN_COMPETITORS, report_v2_mode

from .chapters import chapter_set
from .engine import Engine
from .redlines import check_card
from .translate import english_appendix

log = logging.getLogger(__name__)

TASK = "run_growth_plan"
# kind -> billed task, job-id prefix, typical wall time (s) per language, competitor range
KINDS = {
    "plan": {"task": "run_growth_plan", "prefix": "gp", "expected": {"zh": 900, "en": 900},
             "competitors": (1, MAX_GROWTH_PLAN_COMPETITORS)},
    "audit": {"task": "run_growth_audit", "prefix": "ga", "expected": {"zh": 600, "en": 600},
              "competitors": (0, MAX_GROWTH_PLAN_COMPETITORS)},
    "scan": {"task": "quick_scan", "prefix": "qs", "expected": {"zh": 45, "en": 45},
             "competitors": (0, MAX_GROWTH_PLAN_COMPETITORS)},
    "oss": {"task": "diagnose_oss_repo", "prefix": "oa", "expected": {"zh": 540, "en": 660},
            "competitors": (1, 1)},
}
AUDIT_BENCHMARKS = 2
AUDIT_DATA_BUDGET_USD = 2.0
# Includes about $0.026 per site for picking its Semrush country database.
SCAN_DATA_BUDGET_USD = 0.5
OSS_DATA_BUDGET_USD = 0.2
SCAN_TIMEOUT_S = 150
# Free growth-plan preview (verdict card + A0): no Similarweb, about $0.6 data + $0.3 LLM, under $1 per user.
PREVIEW_DATA_BUDGET_USD = 0.6
PREVIEW_TIMEOUT_S = 420
PREVIEW_EXPECTED_S = 180
JOB_TIMEOUT_S = int(os.getenv("ANALOOK_REPORT_V2_TIMEOUT_S", "2400"))
STAGES = ("collect", "research", "plan", "review", "done")

jobs: dict[str, dict] = {}
# Async (job_id, job) callback that writes a running job to the shared reports table, so the
# sibling Fly machine (and MCP calls landing there) can still answer polls for it.
snapshot_hook = None
SNAPSHOT_EVERY_S = 10
CACHE_DAYS = int(os.getenv("ANALOOK_REPORT_V2_CACHE_DAYS", "30"))
# Reports before this read only the US Semrush database; never serve them as copies.
CACHE_NOT_BEFORE = "2026-12-13T00:00:00"
CACHED_KINDS = ("plan", "audit")
MAX_RESUMES = 2


def new_owner() -> str:
    """Token naming the machine run that currently holds a job; a sibling takes over only by matching it."""
    return f"{os.getenv('FLY_MACHINE_ID') or 'local'}-{uuid.uuid4().hex[:8]}"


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
    url = f"{parsed.scheme}://{parsed.netloc}"
    ent = {"name": (name or "").strip() or host.split(".")[0].capitalize(), "url": url}
    path = parsed.path.rstrip("/")
    if path:
        query = []
        for parameter in parsed.query.split("&"):
            if not parameter:
                continue
            key = unquote_plus(parameter.partition("=")[0]).lower()
            if not key.startswith("utm_") and key not in {"ref", "gclid", "fbclid"}:
                query.append(parameter)
        ent["page"] = url + path + (f"?{'&'.join(query)}" if query else "")
    return ent


_GENERIC_DOMAINS = {
    "google.com", "youtube.com", "wikipedia.org", "reddit.com", "facebook.com", "twitter.com", "x.com",
    "linkedin.com", "medium.com", "github.com", "amazon.com", "apple.com", "microsoft.com", "quora.com",
    "instagram.com", "tiktok.com", "pinterest.com", "producthunt.com", "g2.com", "capterra.com",
    "stackoverflow.com", "forbes.com", "nytimes.com", "yahoo.com", "bing.com", "substack.com",
}


_suggest_cache: dict[str, tuple[float, list[str]]] = {}
_DOMAIN_RE = re.compile(r"^(?:[a-z0-9-]+\.)+[a-z]{2,}$")


_HOMEPAGE_MAX_BYTES = 200_000


async def _public_host(host: str) -> bool:
    import ipaddress
    import socket

    if not host:
        return False
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except OSError:
        return False
    return bool(infos) and all(ipaddress.ip_address(i[4][0].split("%")[0]).is_global for i in infos)


async def _homepage_summary(url: str) -> str:
    """Title + meta description, fetched only from public hosts and capped at 200 KB."""
    import httpx

    body = b""
    try:
        async with httpx.AsyncClient(timeout=8, follow_redirects=False,
                                     headers={"User-Agent": "Mozilla/5.0 (compatible; AnyRivalBot/1.0)"}) as client:
            for _ in range(4):
                u = httpx.URL(url)
                if u.scheme not in ("http", "https") or not await _public_host(u.host):
                    return ""
                async with client.stream("GET", u) as resp:
                    if resp.is_redirect and resp.headers.get("location"):
                        url = str(u.join(resp.headers["location"]))
                        continue
                    async for chunk in resp.aiter_bytes():
                        body += chunk
                        if len(body) >= _HOMEPAGE_MAX_BYTES:
                            break
                    break
    except Exception:
        return ""
    html = body[:_HOMEPAGE_MAX_BYTES].decode("utf-8", "ignore")
    title = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
    desc = re.search(r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']*)', html, re.I)
    return " | ".join(x.group(1).strip()[:300] for x in (title, desc) if x)


async def suggest_competitors(url: str, limit: int = 3) -> list[str]:
    """Up to `limit` direct competitors: homepage text plus Semrush overlap, picked by the LLM."""
    from . import aisa
    from .collect import best_semrush_db
    from .llm import LLM

    ent = _entity(url)
    if not ent:
        return []
    own = urlparse(ent["url"]).netloc.lower().removeprefix("www.")
    hit = _suggest_cache.get(own)
    if hit and time.time() - hit[0] < 86400:
        return hit[1][:limit]
    client = aisa.AisaClient(budget_usd=0.2)
    summary, (db, ov, _) = await asyncio.gather(_homepage_summary(ent["url"]), best_semrush_db(client, own))
    host = (ov or {}).get("Domain") or own
    rows, _ = await client.organic_competitors(host, db, limit=15) if db else ([], None)
    overlap = [str(r.get("Domain") or "").lower().removeprefix("www.") for r in rows]
    overlap = [d for d in overlap if d and d != own and d not in _GENERIC_DOMAINS]
    prompt = (f"Product domain: {own}\nHomepage: {summary or 'unavailable'}\n"
              f"Domains sharing search keywords (noisy, may be unrelated): {', '.join(overlap) or 'none'}\n\n"
              f"Name the {limit} most direct competitors: companies selling a similar product to the same buyer. "
              "Prefer well-known products. Use each company's exact official website domain (e.g. lemonsqueezy.com, not lemon.squeezy.com). "
              'Reply with JSON only: {"competitors": ["domain.com", ...]}. If you do not recognise the product, '
              "infer from the homepage text; return an empty list only if there is no information at all.")
    try:
        raw = await LLM().chat("You are a market analyst who maps software competitors.", prompt,
                               role="suggest", max_tokens=200, temperature=0, retries=1)
        found = json.loads(re.search(r"\{.*\}", raw, re.S).group(0)).get("competitors") or []
    except Exception:
        found = overlap
    out: list[str] = []
    for dom in found:
        d = str(dom).strip().lower().removeprefix("https://").removeprefix("http://").removeprefix("www.").split("/")[0]
        if _DOMAIN_RE.match(d) and d != own and d not in _GENERIC_DOMAINS and d not in out:
            out.append(d)
    out = out[:limit]
    if out:
        _suggest_cache[own] = (time.time(), out)
    return out


def kind_of(job: dict) -> str:
    return (job.get("spec") or {}).get("kind") or "plan"


def task_of(job: dict) -> str:
    return KINDS[kind_of(job)]["task"]


def _validate_oss(body: dict) -> tuple[dict | None, str | None]:
    """{repo, my_url?, lang}: the analysed repo is the engine's single competitor, the user's project its brand."""
    from .oss import parse_repo

    lang = (body.get("lang") or "zh").strip().lower()
    if lang not in ("zh", "en"):
        return None, "lang must be zh or en"
    parsed = parse_repo(str(body.get("repo") or body.get("github_repo") or body.get("url") or ""))
    if not parsed:
        return None, "repo must be a GitHub repository, e.g. github.com/owner/name"
    full = "/".join(parsed)
    target = {"name": full, "url": f"https://github.com/{full}", "repo": full}
    mine_raw = str(body.get("my_url") or body.get("own_url") or "").strip()
    mine = None
    if mine_raw:
        own = parse_repo(mine_raw)
        mine = ({"name": "/".join(own), "url": f"https://github.com/{'/'.join(own)}"} if own
                else _entity(mine_raw, body.get("own_name")))
        if not mine:
            return None, "my_url must be a GitHub repository or an http(s) website"
        if mine["url"].lower() == target["url"].lower():
            return None, "my_url must differ from repo"
    mine = mine or {"name": "Your project" if lang == "en" else "你的项目", "url": ""}
    return {"brand": mine, "competitors": [target], "lang": lang, "kind": "oss", "repo": full}, None


def validate(body: dict, kind: str = "plan") -> tuple[dict | None, str | None]:
    """Normalise {own_url, own_name, competitor_urls, lang} into an engine spec."""
    if kind == "oss":
        return _validate_oss(body)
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
    lo, hi = KINDS[kind]["competitors"]
    if not lo <= len(comps) <= hi:
        return None, f"competitor_urls needs {lo}-{hi} websites other than own_url"
    lang = (body.get("lang") or "zh").strip().lower()
    if lang not in ("zh", "en"):
        return None, "lang must be zh or en"
    return {"brand": brand, "competitors": comps, "lang": lang, "kind": kind}, None


def _progress_view(job: dict) -> dict:
    if job["status"] != "running":
        return {"progress": 100}
    kind = kind_of(job)
    a_chapters, b_chapters = chapter_set(kind)
    stage, done, rnd = job.get("stage"), set(job.get("drafted") or []), job.get("round") or 0
    a_total, b_total = len(a_chapters) + 2, len(b_chapters)
    elapsed = max(0, int(time.time() - job.get("started_at", time.time())))
    if job.get("preview"):
        pct = 15 if stage == "collect" else 40 + 25 * len(done & {"card", "A0"})
        return {"progress": pct, "round": 0, "elapsed_s": elapsed, "expected_s": PREVIEW_EXPECTED_S}
    if kind == "scan":
        pct = 20 if stage == "collect" else 80
    elif stage == "collect":
        pct = 3
    elif stage == "research":
        pct = 5 + 33 * sum(1 for c in done if c.startswith("A") or c == "card") / a_total
    elif stage == "plan":
        pct = 38 + 22 * sum(1 for c in done if c.startswith("B")) / b_total
    elif stage == "review":
        pct = min(92, 62 + 10 * rnd)
    elif stage == "translate":
        pct = 95
    else:
        pct = 98
    return {"progress": int(pct), "round": rnd, "elapsed_s": elapsed,
            "expected_s": KINDS[kind]["expected"].get(job["spec"]["lang"], 900)}


def public_view(job_id: str, job: dict) -> dict:
    res = job.get("result") or {}
    view = {
        "job_id": job_id,
        "task": task_of(job),
        "kind": kind_of(job),
        "status": job["status"],
        "stage": job.get("stage"),
        **_progress_view(job),
        "product": job["spec"]["brand"],
        "competitors": job["spec"]["competitors"],
        "repo": job["spec"].get("repo"),
        "lang": job["spec"]["lang"],
        "card": _preview_card(job.get("card") or res.get("card")) if job.get("preview") else job.get("card") or res.get("card"),
        "quick": job.get("quick"),
        "resumed": job.get("resumes", 0),
        "refunded": bool(job.get("refunded")),
        "refund_pending": bool(job.get("refund_pending")),
    }
    if job.get("preview"):
        from modules.credit_catalog import task_credits
        view.update(preview=True, converted=job.get("converted"),
                    unlock_credits=task_credits(KINDS["plan"]["task"]) - task_credits(KINDS["scan"]["task"]))
        if job["status"] == "locked" and res.get("card"):
            view["markdown"] = res.get("markdown")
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
    if job.get("cached_from"):
        view.update(cached_from=job["cached_from"], cached_at=job.get("cached_at"))
    return view


LOCKED_ACTION_FIELDS = ("why", "budget", "owner", "metric", "stop_rule")


def _preview_card(card: dict | None) -> dict | None:
    """A preview shows the verdict and the 3 action titles; how to run them (budget, owner, metric, stop rule) is paid."""
    if not card:
        return card
    actions = [{k: v for k, v in a.items() if k not in LOCKED_ACTION_FIELDS} for a in card.get("actions") or []]
    return {**card, "actions": actions, "actions_locked": True}


def quality_summary(res: dict | None, *, details: bool = False) -> list:
    """Per-round score and redline types, kept with the stored report so below-bar runs can be diagnosed.
    Draft excerpts (``details``) go only to server logs, never to stored reports."""
    def red(i):
        out = {"type": i.get("type"), "chapter": i.get("chapter")}
        if details:
            out["detail"] = str(i.get("detail") or i.get("quote") or "")[:200]
        return out
    return [{"round": r.get("round"), "score": r.get("score"), "judge_flagged": r.get("judge_flagged"),
             "redlines": [red(i) for i in r.get("redlines") or []]}
            for r in (res or {}).get("rounds") or []]


async def _refund(job: dict, reason: str) -> None:
    charge = job.get("credit_charge")
    if not charge or charge.get("source") == "dev" or job.get("_refund_in_progress"):
        return
    from modules import credit_service

    job["_refund_in_progress"] = True
    job.update(refunded=False, refund_pending=True)
    try:
        await credit_service.refund(charge, reason=reason)
    except Exception:
        log.exception("report_v2 refund failed")
    finally:
        # The refund API can return zero after a failed or already-applied RPC.
        # Only its confirmed cumulative amount establishes a full refund.
        amount = int(charge.get("amount") or 0)
        confirmed = amount > 0 and int(charge.get("refunded") or 0) >= amount
        job.update(refunded=confirmed, refund_pending=not confirmed)
        job.pop("_refund_in_progress", None)


def _card_ready(card: dict) -> bool:
    return bool(card.get("verdict")) and len(card.get("actions") or []) == 3


async def _snapshot(job_id: str, job: dict):
    if snapshot_hook is None:
        return None
    try:
        return await asyncio.wait_for(snapshot_hook(job_id, job), timeout=8)
    except Exception:
        log.warning("report_v2 snapshot failed job=%s", job_id, exc_info=True)
        return None


async def _heartbeat(job_id: str, job: dict) -> None:
    while job["status"] == "running":
        if await _snapshot(job_id, job) is False:
            # A sibling machine resumed this job (we looked dead to it); stop so only one copy runs.
            log.warning("report_v2 job %s taken over elsewhere; stopping local copy", job_id)
            jobs.pop(job_id, None)
            if job.get("task"):
                job["task"].cancel()
            return
        await asyncio.sleep(SNAPSHOT_EVERY_S)


@observe(name="growth_plan", type="agent")
async def _run(job_id: str, persist) -> None:
    update_current_trace(user_id=str(jobs[job_id].get("user_id") or ""), session_id=job_id)
    hb = asyncio.create_task(_heartbeat(job_id, jobs[job_id]))
    try:
        await _run_job(job_id, persist, hb)
    finally:
        hb.cancel()


def resume_state(job: dict) -> dict:
    """What a sibling machine needs to restart this job after a deploy or crash."""
    return {"spec": job["spec"], "user_id": job["user_id"], "surface": job.get("surface"),
            "credit_charge": job.get("credit_charge"), "resumes": job.get("resumes", 0),
            "quick": job.get("quick"), "preview": bool(job.get("preview"))}


def _job_from(state: dict, owner: str) -> dict:
    return {
        "status": "running", "stage": "collect", "spec": state["spec"], "user_id": str(state["user_id"]),
        "surface": state.get("surface") or "web", "credit_charge": state.get("credit_charge"), "refunded": False,
        "started_at": time.time(), "drafted": [], "round": 0, "owner": owner,
        "resumes": int(state.get("resumes") or 0) + 1, "quick": state.get("quick"),
        "preview": bool(state.get("preview")),
    }


def resume(job_id: str, state: dict, owner: str, persist) -> None:
    """Restart a job another machine lost, from scratch, under the same id and the same credit charge."""
    jobs[job_id] = _job_from(state, owner)
    jobs[job_id]["task"] = asyncio.create_task(_run(job_id, persist))


async def abandon(job_id: str, state: dict, owner: str) -> None:
    """Give up on a job that was lost too many times: refund it and record the failure."""
    job = _job_from(state, owner)
    job.update(status="failed", stage="done", error="ServerRestart")
    await _refund(job, f"{task_of(job)}_restart_refund")
    await _snapshot(job_id, job)


async def _stop(hb) -> None:
    hb.cancel()
    try:
        await hb
    except BaseException:
        pass


async def _quick(job: dict, eng) -> None:
    from .quick import take

    try:
        job["quick"] = await take(eng.llm, eng.reg, job["spec"]["brand"]["name"],
                                  [c["name"] for c in job["spec"]["competitors"]], job["spec"]["lang"])
    except Exception:
        log.warning("report_v2 quick take failed", exc_info=True)


async def _fail(job_id: str, job: dict, persist, hb, exc: BaseException) -> None:
    log.exception("report_v2 job %s failed", job_id, exc_info=exc)
    job.update(status="failed", stage="done", error=type(exc).__name__, error_detail=str(exc)[:300])
    await _refund(job, PREVIEW_REFUND if job.get("preview") else f"{task_of(job)}_failed_refund")
    await _stop(hb)
    await _snapshot(job_id, job)
    persist(job_id, job)


async def _add_benchmarks(spec: dict) -> None:
    """Growth Audit without named benchmarks: pick the closest competitors; none found is fine."""
    if spec["competitors"]:
        return
    try:
        found = await asyncio.wait_for(suggest_competitors(spec["brand"]["url"], AUDIT_BENCHMARKS), timeout=25)
    except Exception:
        log.warning("report_v2 audit benchmark suggestion failed", exc_info=True)
        found = []
    spec["competitors"] = [e for e in (_entity(d) for d in found) if e and e["url"] != spec["brand"]["url"]]


async def _run_scan(job_id: str, persist, hb) -> None:
    """Quick scan: collect evidence, then one fast call for 3 sourced preliminary findings (~45 s)."""
    from .collect import collect
    from .llm import LLM
    from .quick import scan_markdown, take

    job, spec, t0 = jobs[job_id], jobs[job_id]["spec"], time.time()
    try:
        async def go():
            col = await collect(spec["brand"], spec["competitors"], use_similarweb=False,
                                data_budget_usd=SCAN_DATA_BUDGET_USD)
            job["stage"] = "research"
            quick = await take(LLM(), col["registry"], spec["brand"]["name"],
                               [c["name"] for c in spec["competitors"]], spec["lang"])
            if not quick:
                raise RuntimeError("no evidence-backed findings")
            return col, quick
        col, quick = await asyncio.wait_for(go(), timeout=SCAN_TIMEOUT_S)
    except Exception as exc:
        await _fail(job_id, job, persist, hb, exc)
        return
    reg = col["registry"]
    job["quick"] = quick
    job["result"] = {"status": "sellable", "score": None, "card": None, "evidence": reg.items, "gaps": reg.gaps,
                     "markdown": scan_markdown(spec["brand"]["name"], quick, reg.items, col["audit_date"], spec["lang"]),
                     "data_cost_usd": col["data_cost_usd"], "timing": {"total_s": round(time.time() - t0)}}
    job.update(status="locked" if job.get("preview") else "completed", stage="done")
    await _stop(hb)
    persist(job_id, job)


# claude-sonnet-4-6 list price per token (input, cached input, output); an estimate until AIsa bills per job.
LLM_USD_PER_TOKEN = (3e-6, 0.3e-6, 15e-6)


def cost_of(job: dict) -> dict | None:
    """What a finished job cost us: AIsa data spend plus an estimate of the model spend."""
    res = job.get("result") or {}
    if res.get("data_cost_usd") is None and not res.get("llm_usage"):
        return None
    llm = res.get("llm_usage") or {}
    cached = int(llm.get("cached_tokens") or 0)
    p_in, p_cache, p_out = LLM_USD_PER_TOKEN
    llm_usd = (max(0, int(llm.get("prompt_tokens") or 0) - cached) * p_in + cached * p_cache
               + int(llm.get("completion_tokens") or 0) * p_out)
    data_usd = float(res.get("data_cost_usd") or 0)
    return {"data_usd": round(data_usd, 3), "llm_usd_est": round(llm_usd, 3), "total_usd_est": round(data_usd + llm_usd, 3),
            "llm_usage": llm, "surface": job.get("surface") or "web", "kind": kind_of(job),
            "preview": bool(job.get("preview"))}


PREVIEW_DEBIT, PREVIEW_REFUND = "run_growth_plan_preview_debit", "run_growth_plan_preview_refund"


async def _run_preview(job_id: str, persist, hb) -> None:
    """Free growth-plan preview: cheap evidence, a first take while waiting, then the verdict card and A0. Ends locked."""
    from .collect import collect
    from .quick import take

    job, spec, t0 = jobs[job_id], jobs[job_id]["spec"], time.time()

    def progress(event, *args):
        if event == "chapter" and args:
            job["drafted"].append(str(args[0]))

    eng = Engine(spec["brand"], spec["competitors"], lang=spec["lang"], kind="plan", progress=progress)
    try:
        async def go():
            col = await collect(spec["brand"], spec["competitors"], use_similarweb=False,
                                data_budget_usd=PREVIEW_DATA_BUDGET_USD)
            job["stage"] = "research"

            async def first_take():
                try:
                    job["quick"] = await take(eng.llm, col["registry"], spec["brand"]["name"],
                                              [c["name"] for c in spec["competitors"]], spec["lang"])
                except Exception:
                    log.warning("report_v2 preview quick take failed", exc_info=True)
            _, out = await asyncio.gather(first_take(), eng.preview(col))
            return col, out
        col, out = await asyncio.wait_for(go(), timeout=PREVIEW_TIMEOUT_S)
        if check_card(out["card"]) or not eng.chapters.get("A0"):
            raise RuntimeError("preview card or decision summary incomplete")
    except Exception as exc:
        await _fail(job_id, job, persist, hb, exc)
        return
    reg = col["registry"]
    job["card"] = out["card"]
    job["result"] = {"status": "sellable", "score": None, "card": out["card"], "evidence": reg.items, "gaps": reg.gaps,
                     "markdown": out["markdown"], "data_cost_usd": col["data_cost_usd"], "llm_usage": out["llm_usage"],
                     "timing": {"total_s": round(time.time() - t0)}}
    log.info("report_v2 preview %s done data_usd=%s llm=%s s=%s", job_id, col["data_cost_usd"], out["llm_usage"],
             round(time.time() - t0))
    job.update(status="locked", stage="done")
    await _stop(hb)
    persist(job_id, job)


async def _run_job(job_id: str, persist, hb) -> None:
    job = jobs[job_id]
    spec = job["spec"]
    kind = kind_of(job)
    if job.get("preview"):
        return await _run_preview(job_id, persist, hb)
    if kind == "scan":
        return await _run_scan(job_id, persist, hb)
    if kind == "audit":
        await _add_benchmarks(spec)
    b_ids = {c[0] for c in chapter_set(kind)[1]}
    eng: Engine | None = None

    def progress(event, *args):
        if event == "collected":
            job["stage"] = "research"
            job["quick_task"] = asyncio.create_task(_quick(job, eng))
        elif event == "chapter" and args and job["stage"] in ("research", "plan"):
            cid = str(args[0])
            if cid not in job["drafted"]:
                job["drafted"].append(cid)
            if cid.startswith("B"):
                job["stage"] = "plan"
            if b_ids <= set(job["drafted"]):
                job["stage"] = "review"
        elif event == "scored":
            job["stage"] = "review"
            job["round"] = int(args[0]) + 1 if args else job.get("round", 0) + 1
        if eng is not None and not job.get("card") and _card_ready(eng.card):
            job["card"] = dict(eng.card)

    eng = Engine(spec["brand"], spec["competitors"], lang=spec.get("lang", "zh"), progress=progress, kind=kind,
                 data_budget_usd={"audit": AUDIT_DATA_BUDGET_USD, "oss": OSS_DATA_BUDGET_USD}.get(kind, 4.0))
    try:
        res = await asyncio.wait_for(eng.run(), timeout=JOB_TIMEOUT_S)
        if spec["lang"] == "en":
            t_translate = time.time()
            res["markdown"] = await asyncio.wait_for(english_appendix(eng.llm, res["markdown"]), timeout=300)
            res.setdefault("timing", {})["translate_s"] = round(time.time() - t_translate)
    except Exception as exc:
        await _fail(job_id, job, persist, hb, exc)
        return
    job["result"] = res
    log.info("report_v2 job %s finished status=%s score=%s quality=%s timing=%s", job_id, res["status"],
             res.get("score"), quality_summary(res, details=True), res.get("timing"))
    log.info("report_v2 job %s cost %s", job_id, cost_of(job))
    job["card"] = res.get("card") or job.get("card")
    job["stage"] = "done"
    if res["status"] == "sellable":
        job["status"] = "completed"
    else:
        job["status"] = "below_bar"
        await _refund(job, f"{task_of(job)}_below_bar_refund")
    await _stop(hb)
    persist(job_id, job)
    if job["status"] == "completed":
        await _email_ready(job_id, job)


async def _email_ready(job_id: str, job: dict) -> None:
    if kind_of(job) != "audit" or not job.get("user_email") or job.get("email_notified"):
        return
    from modules.growth_audit_email import send_growth_audit_ready_email
    lang = job["spec"]["lang"]
    viewer = "/zh/growth-plan.html" if lang == "zh" else "/growth-plan.html"
    try:
        job["email_notified"] = await send_growth_audit_ready_email(
            to_email=job["user_email"], product_name=job["spec"]["brand"].get("name") or job["spec"]["brand"].get("url", ""),
            job_id=job_id, lang=lang, report_url=f"https://www.anyrival.com{viewer}?job={job_id}")
    except Exception as exc:
        log.warning("report_v2 ready email failed for %s: %s", job_id, exc)


def start(user: dict, spec: dict, charge: dict | None, persist, *, surface: str = "web", preview: bool = False) -> str:
    """``preview``: a growth plan started without enough credits. Writes the verdict card and A0 only, at the
    quick-scan price, and ends ``locked`` so the page can offer to unlock the full plan."""
    job_id = f"{KINDS[spec.get('kind') or 'plan']['prefix']}-{uuid.uuid4().hex[:10]}"
    jobs[job_id] = {
        "status": "running", "stage": "collect", "spec": spec, "user_id": str(user["id"]), "user_email": user.get("email"),
        "surface": surface, "credit_charge": charge, "refunded": False, "preview": preview,
        "started_at": time.time(), "drafted": [], "round": 0, "owner": new_owner(), "resumes": 0,
    }
    jobs[job_id]["task"] = asyncio.create_task(_run(job_id, persist))
    return job_id


def _norm_url(url: str | None) -> str:
    return (url or "").strip().rstrip("/").lower()


def _target(ent: dict) -> str:
    return _norm_url(ent.get("page") or ent.get("url"))


def unlockable(view: dict | None, spec: dict) -> bool:
    """A locked, not yet converted preview of exactly this growth plan."""
    if not view or view.get("status") != "locked" or not view.get("preview") or view.get("converted"):
        return False
    product = view.get("product") or {}
    return (view.get("lang") == spec["lang"] and (view.get("kind") or "plan") == (spec.get("kind") or "plan")
            and _target(product) == _target(spec["brand"])
            and sorted(_target(c) for c in view.get("competitors") or [])
            == sorted(_target(c) for c in spec["competitors"]))


OWNED_KINDS = ("plan", "audit", "oss")


async def find_owned(spec: dict, user_id) -> dict | None:
    """The requester's own delivered report (or locked preview) for this exact spec, any age: offered before a re-run."""
    kind = spec.get("kind") or "plan"
    # A repo-only open-source diagnosis has no baseline URL; its report is stored under an empty URL.
    url = spec["brand"].get("url") or ("" if kind == "oss" else None)
    if kind not in OWNED_KINDS or not user_id or url is None:
        return None
    from modules import insforge_client

    try:
        rows = await asyncio.wait_for(
            insforge_client.find_report_v2(url, "2026-01-01T00:00:00", [str(user_id)]), timeout=5)
    except Exception:
        return None
    for row in rows:
        view = (row.get("report") or {}).get("report_v2") or {}
        if same_report(view, spec) or unlockable(view, spec):
            return {"job_id": row.get("id"), "created_at": row.get("created_at"), "status": view.get("status"),
                    "score": view.get("score"), "kind": view.get("kind") or "plan"}
    return None


def same_report(view: dict, spec: dict) -> bool:
    """A stored sellable report answers this spec: same kind, language, product (URL and name) and competitor set.
    An audit asked without benchmarks matches whatever benchmarks the engine picked last time."""
    product = view.get("product") or {}
    auto_benchmarks = (spec.get("kind") or "plan") == "audit" and not spec["competitors"]
    return bool(
        view.get("sellable") and view.get("markdown")
        and (view.get("kind") or "plan") == (spec.get("kind") or "plan")
        and view.get("lang") == spec["lang"]
        and _target(product) == _target(spec["brand"])
        and (product.get("name") or "").strip().lower() == (spec["brand"].get("name") or "").strip().lower()
        and (auto_benchmarks or sorted(_target(c) for c in view.get("competitors") or [])
             == sorted(_target(c) for c in spec["competitors"])))


def cache_owners(user_id=None) -> list[str]:
    """Accounts whose reports may be served: the precompute account(s) and the requester themself."""
    owners = [o.strip() for o in os.getenv("ANALOOK_REPORT_V2_CACHE_OWNERS", "").split(",") if o.strip()]
    return owners + ([str(user_id)] if user_id else [])


async def find_cached(spec: dict, user_id=None) -> dict | None:
    """A sellable report for the same spec from the last CACHE_DAYS days, served instead of a 15-minute run.
    Age counts from the original report, so serving copies never extends it."""
    owners = cache_owners(user_id)
    if (spec.get("kind") or "plan") not in CACHED_KINDS or CACHE_DAYS <= 0 or not spec["brand"].get("url") or not owners:
        return None
    from modules import insforge_client

    since = max(time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() - CACHE_DAYS * 86400)), CACHE_NOT_BEFORE)
    try:
        rows = await asyncio.wait_for(insforge_client.find_report_v2(spec["brand"]["url"], since, owners), timeout=5)
    except Exception:
        return None
    for row in rows:
        view = (row.get("report") or {}).get("report_v2") or {}
        born = str(view.get("cached_at") or row.get("created_at") or "")
        if born[:19].replace(" ", "T") >= since and same_report(view, spec):
            return {**view, "cached_from": view.get("cached_from") or row.get("id"), "cached_at": born}
    return None


def start_cached(user: dict, spec: dict, charge: dict | None, cached: dict, persist, *, surface: str = "web") -> str:
    """Hand the caller their own completed copy of a cached report at once."""
    job_id = f"{KINDS[spec.get('kind') or 'plan']['prefix']}-{uuid.uuid4().hex[:10]}"
    res = {k: cached.get(k) for k in ("score", "markdown", "evidence", "gaps", "timing", "card")}
    jobs[job_id] = {
        "status": "completed", "stage": "done", "spec": spec, "user_id": str(user["id"]), "user_email": user.get("email"),
        "surface": surface, "credit_charge": charge, "refunded": False, "started_at": time.time(), "drafted": [],
        "round": 0, "owner": new_owner(), "resumes": 0, "result": {**res, "status": "sellable"},
        "card": cached.get("card"), "cached_from": cached.get("cached_from"), "cached_at": cached.get("cached_at"),
    }
    persist(job_id, jobs[job_id])
    return job_id


async def refund_unfinished() -> int:
    """On shutdown, hand running jobs to a sibling machine; refund them only when no hand-off is possible."""
    count = 0
    for job_id, job in list(jobs.items()):
        if job["status"] != "running":
            continue
        job["released"] = True
        if await _snapshot(job_id, job):
            count += 1
            continue
        job.update(status="failed", stage="done", error="ServerRestart")
        await _refund(job, f"{task_of(job)}_restart_refund")
        await _snapshot(job_id, job)
        count += 1
    return count
