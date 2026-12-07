"""
Analook Remote MCP (Model Context Protocol) server.

Exposes Analook's competitor-analysis features as MCP tools for AI agents
(Claude Desktop, Cursor, etc.) via Streamable HTTP transport at `/mcp`.

User configures their MCP client with an Analook MCP API key:
    {
      "analook": {
        "url": "https://analook.com/mcp",
        "headers": { "Authorization": "Bearer anl_mcp_<key>" }
      }
    }

Tools:
  - analyze_competitor(url, product_name?, lang?)  auth-required → starts job
  - get_report_status(job_id)                      owner-only → poll status
  - get_report(job_id)                             owner-only → full JSON
  - get_report_markdown(job_id)                    owner-only → markdown text
  - list_my_reports()                              auth-required → user's history
  - run_growth_audit(url, product_name?, lang?)    auth-required → 3-report audit (10 credits)
  - get_growth_audit(job_id)                       owner-only → audit reports
  - browse_public_reports(category?)               public → gallery discovery
"""
# NOTE: do NOT add `from __future__ import annotations` here.
# FastMCP's Tool.from_function introspects param annotations at registration
# time via `issubclass(param.annotation, Context)`. With the future import,
# annotations become strings and issubclass raises TypeError — on some mcp
# versions (e.g. 1.12.x) this aborts server mount with no useful error,
# which is exactly what happened to us in prod on Railway.

import contextvars
import functools
import hashlib
import logging
import os
import time
import uuid
from typing import Optional

from mcp.server.fastmcp import FastMCP
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Bearer token plumbing
# ---------------------------------------------------------------------------
# Each incoming MCP HTTP request runs in its own asyncio task; ContextVar gives
# us request-scoped storage without threading state through every tool.
_current_token: contextvars.ContextVar[str] = contextvars.ContextVar(
    "analook_mcp_bearer", default=""
)


def _posthog_distinct_id() -> str:
    """Return a stable, non-reversible analytics identifier for an MCP caller.

    Never send the bearer token itself to analytics: it is a credential. MCP
    keys are high-entropy, so a SHA-256 digest gives PostHog a stable actor
    without exposing the raw key outside Analook.
    """
    token = _current_token.get()
    if not token:
        return "anonymous"
    return "mcp:" + hashlib.sha256(token.encode("utf-8")).hexdigest()


class BearerAuthMiddleware(BaseHTTPMiddleware):
    """Stash the incoming Authorization: Bearer <token> into a ContextVar
    so MCP tools can read it without the caller threading it explicitly.

    Unauthenticated requests are allowed through only for public discovery;
    account and report tools reject unauthenticated calls clearly.
    """

    async def dispatch(self, request: Request, call_next) -> Response:
        # Desktop clients generally omit Origin. When a browser supplies one,
        # reject foreign origins to prevent DNS-rebinding style cross-origin MCP
        # calls against a user's configured server.
        origin = (request.headers.get("origin") or "").rstrip("/")
        if origin and origin not in {"https://analook.com", "https://www.analook.com"}:
            return JSONResponse({"error": "INVALID_ORIGIN"}, status_code=403)
        raw = request.headers.get("authorization", "")
        token = raw[7:].strip() if raw[:7].lower() == "bearer " else ""
        tok = _current_token.set(token)
        try:
            return await call_next(request)
        finally:
            _current_token.reset(tok)


# ---------------------------------------------------------------------------
# FastMCP server
# ---------------------------------------------------------------------------
# FastMCP serves at settings.streamable_http_path (default "/mcp") inside
# its own app. We mount that app at "/mcp" on FastAPI, so to avoid the
# full path becoming "/mcp/mcp" we flatten the inner path to "/".
# stateless_http=True: no server-side MCP session state. analook runs on 2 Fly
# machines behind a round-robin proxy; with the default (stateful) mode a
# client's initialize lands on machine A but its follow-up tools/call can be
# load-balanced to machine B, which has never seen that session → intermittent
# "Bad Request: No valid session ID provided". Stateless makes every request
# self-contained so either machine can serve it. (Same class of split-brain as
# the in-memory jobs dict we fixed with fly-replay.)
mcp = FastMCP("Analook", streamable_http_path="/", stateless_http=True)


async def _resolve_user() -> Optional[dict]:
    """Resolve an InsForge-backed MCP key, then accept a transition JWT."""
    token = _current_token.get()
    if not token:
        return None
    try:
        from modules.insforge_client import resolve_mcp_api_key
        key = await resolve_mcp_api_key(token)
        if key:
            return {
                "id": str(key["owner_id"]), "email": "",
                "auth_type": "mcp_api_key", "mcp_key_id": str(key["id"]),
            }
    except Exception:
        pass
    # Transitional browser-token compatibility: an InsForge identity must be
    # linked to the matching legacy account before it can access legacy credits
    # or reports. The public documentation never asks users to copy a session
    # token; MCP API keys remain the documented integration path.
    try:
        from modules.insforge_client import link_insforge_identity, verify_user_token
        user = await verify_user_token(token)
        if user:
            linked = await link_insforge_identity(user)
            if linked:
                linked["auth_type"] = "insforge_jwt"
                return linked
    except Exception:
        pass
    try:
        from modules.supabase_client import verify_token_and_get_user
    except Exception:
        return None
    user = await verify_token_and_get_user(token)
    if user:
        user["auth_type"] = "legacy_jwt"
    return user


async def _charge_task(user: dict, task: str) -> tuple[Optional[dict], Optional[dict]]:
    """Charge one task to the account balance shared with the web app."""
    from modules import credit_service
    from modules.credit_catalog import task_credits

    required = task_credits(task)
    surface = "mcp" if user.get("auth_type") == "mcp_api_key" else "mcp_jwt"
    charged = await credit_service.charge(user, required, reason=f"{task}_debit", surface=surface)
    if charged["ok"]:
        return charged["charge"], None
    if charged["error"] == "KEY_BUDGET_EXCEEDED":
        return None, {
            "error": "KEY_BUDGET_EXCEEDED",
            "hint": f"{task} needs {required} credits, over this API key's monthly budget. "
                    "Raise the budget in Analook account settings.",
        }
    if charged["error"] in ("SERVICE_DEGRADED", "CHARGE_FAILED"):
        return None, {"error": "SERVER_ERROR", "hint": "Credit service unavailable, retry shortly."}
    return None, {
        "error": "INSUFFICIENT_CREDITS",
        "required_credits": required,
        "hint": f"{task} needs {required} credits. Top up at https://www.analook.com/pricing",
    }


def _auth_required_error() -> dict:
    return {
        "error": "AUTH_REQUIRED",
        "hint": (
            "This tool requires authentication. Add your Analook MCP API key "
            "to the MCP client config: "
            "headers: { Authorization: 'Bearer anl_mcp_<your_key>' }. "
            "Create or revoke a key in Analook account settings."
        ),
    }


def _track_mcp_tool(tool_name: str):
    """Emit one privacy-safe outcome per tool call without changing behavior.

    FastMCP validates request shapes before it invokes a tool, so framework
    validation remains separately visible through PostHog's native telemetry.
    This wrapper covers the application layer and gives the operational
    dashboard a stable same-call denominator via an opaque call id.
    """
    def decorator(fn):
        @functools.wraps(fn)
        async def wrapped(*args, **kwargs):
            from modules.posthog_track import track_mcp_tool_outcome

            started = time.monotonic()
            call_id = str(uuid.uuid4())
            distinct_id = _posthog_distinct_id()
            try:
                result = await fn(*args, **kwargs)
            except Exception as exc:
                track_mcp_tool_outcome(
                    distinct_id, tool_name, "execution_failure", "exception",
                    int((time.monotonic() - started) * 1000),
                    error_class=type(exc).__name__, call_id=call_id,
                )
                raise

            # Returned errors are deliberately classified from a fixed allowlist
            # rather than emitting message text, which could contain private
            # report data or user-provided input.
            error = result.get("error") if isinstance(result, dict) else None
            failed_status = result.get("status") == "failed" if isinstance(result, dict) else False
            elapsed_ms = int((time.monotonic() - started) * 1000)
            if error in {"INVALID_URL", "INVALID_ARGUMENT", "VALIDATION_ERROR"}:
                track_mcp_tool_outcome(
                    distinct_id, tool_name, "validation_error", "rejected", elapsed_ms,
                    error_class=error, call_id=call_id,
                )
            elif error in {"SERVER_ERROR"} or failed_status:
                track_mcp_tool_outcome(
                    distinct_id, tool_name, "execution_failure", "failed", elapsed_ms,
                    error_class="ServerError" if error else "ToolError", call_id=call_id,
                )
            else:
                track_mcp_tool_outcome(
                    distinct_id, tool_name, "success", "ok", elapsed_ms, call_id=call_id,
                )
            return result
        return wrapped
    return decorator


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------
@mcp.tool()
@_track_mcp_tool("analyze_competitor")
async def analyze_competitor(
    url: str, product_name: Optional[str] = None, lang: Optional[str] = None
) -> dict:
    """Submit a competitor analysis job.

    Analyzes a competitor's website across 15+ data sources (SEO, traffic,
    social, Product Hunt, GitHub, Wayback Machine history, AI-generated
    insights, etc.) and returns a job_id. Use get_report_status(job_id) to
    poll and get_report(job_id) to retrieve results when status='completed'.

    Typical analysis takes 2-5 minutes. Requires authentication and charges
    the quick_scan price (see estimate_cost) to your Analook account balance,
    shared with the web app. Failed jobs are refunded automatically.

    Args:
        url: Competitor website URL (e.g. 'https://linear.app' or 'lovable.dev')
        product_name: Optional product name override (defaults to domain)
        lang: Report language, 'en' (default) or 'zh' for Chinese output

    Returns:
        {job_id: str, status: 'started', poll_url: str} on success
        {error: str, hint?: str} on auth/validation failure
    """
    user = await _resolve_user()
    if not user:
        return _auth_required_error()

    # Reuse the existing HTTP handler's logic by importing the needed helpers
    # and internal state directly (same-process access — no HTTP round-trip).
    try:
        from app import (
            jobs, _persist_report, _run_analysis_with_timeout,
            normalize_url_or_raise,  # may not exist; we guard below
        )
    except ImportError:
        from app import jobs, _persist_report, _run_analysis_with_timeout
        normalize_url_or_raise = None

    from urllib.parse import urlparse

    # Normalize URL
    raw = (url or "").strip()
    if not raw:
        return {"error": "INVALID_URL", "hint": "Provide a non-empty URL"}
    if "://" not in raw:
        raw = "https://" + raw
    try:
        parsed = urlparse(raw)
        if not parsed.netloc:
            raise ValueError("no netloc")
    except Exception:
        return {"error": "INVALID_URL", "hint": f"Could not parse: {url!r}"}

    # Allowlist schemes: prevent file://, javascript:, data:, ssh:// etc.
    # _run_analysis fetches this URL, so an unvalidated scheme is an SSRF/local-file read risk.
    if parsed.scheme not in ("http", "https"):
        return {"error": "INVALID_URL", "hint": "Only http/https URLs are supported"}

    domain = parsed.netloc.lower()
    if domain.startswith("www."):
        domain = domain[4:]
    if not domain or "." not in domain:
        return {"error": "INVALID_URL", "hint": f"Invalid domain: {domain!r}"}

    # Deduct credit (fails if balance is 0).
    # NOTE: _run_analysis_with_timeout does NOT deduct — deduction happens here
    # once, matching the HTTP /api/analyze flow. Don't add deduction to
    # _run_analysis_with_timeout or we double-charge MCP users.
    charge, charge_error = await _charge_task(user, "quick_scan")
    if charge_error:
        return charge_error

    # Start the job in the shared jobs dict. Full uuid hex to avoid
    # collisions with HTTP-originated job_ids (shared dict).
    import asyncio as _aio

    job_id = uuid.uuid4().hex
    while job_id in jobs:
        job_id = uuid.uuid4().hex

    # IMPORTANT: schema must match the HTTP /api/analyze job schema exactly,
    # since _run_analysis mutates job["progress"]["website"] (dict keys) and
    # reads job["results"]. A flat progress string breaks _run_analysis.
    normalized_url = f"https://{domain}" if parsed.scheme == "https" else raw
    _lang = (lang or "").strip().lower()
    if _lang not in ("en", "zh"):
        _lang = "en"  # MCP agents default to English output
    jobs[job_id] = {
        "status": "running",
        "product_name": product_name or domain,
        "url": normalized_url,
        "user_id": user["id"],
        "lang": _lang,
        "cancelled": False,
        "credit_charge": charge,
        "progress": {
            "website": "pending",
            "social": "pending",
            "propagation": "pending",
            "traffic": "pending",
            "pricing": "pending",
            "traffic_peaks": "pending",
            "growth_analysis": "pending",
            "report": "pending",
            "pr_news": "pending",
        },
        "results": {},
        "report": None,
        "markdown": None,
    }
    # Fire-and-forget the analysis background task
    _aio.create_task(_run_analysis_with_timeout(job_id))

    return {
        "job_id": job_id,
        "status": "started",
        "poll_url": f"/api/v1/status/{job_id}",
        "hint": "Poll get_report_status(job_id) every 10-20s until status='completed'",
    }


@mcp.tool()
@_track_mcp_tool("get_report_status")
async def get_report_status(job_id: str) -> dict:
    """Poll an analysis job's status.

    Args:
        job_id: ID returned from analyze_competitor()

    Returns:
        {status: 'running'|'completed'|'failed', progress?: str, report_url?: str}
    """
    user = await _resolve_user()
    if not user:
        return _auth_required_error()
    try:
        from app import jobs, _load_persisted_report
    except ImportError:
        return {"error": "SERVER_ERROR", "hint": "analook app not initialized"}

    job = jobs.get(job_id)
    if job and str(job.get("user_id") or "") == str(user["id"]):
        out: dict = {"status": job.get("status", "unknown")}
        if job.get("progress"):
            out["progress"] = job["progress"]
        if job.get("status") == "completed":
            out["report_url"] = f"/api/v1/report/{job_id}"
        if job.get("status") == "failed" and job.get("error"):
            out["error"] = job["error"]
        return out

    # Check persisted storage
    try:
        from modules.insforge_client import get_report_record
        record = await get_report_record(job_id)
    except Exception:
        record = None
    if record and str(record.get("user_id") or "") == str(user["id"]):
        return {"status": "completed", "report_url": f"/api/v1/report/{job_id}"}

    return {"status": "not_found", "job_id": job_id}


@mcp.tool()
@_track_mcp_tool("get_report")
async def get_report(job_id: str) -> dict:
    """Fetch the full competitor analysis report as structured JSON.

    Reports contain: website snapshot, Wayback Machine history, SEO/traffic
    data (DataForSEO), social media presence, Product Hunt launches, GitHub
    stats, pricing, funding, AI-generated business insights, growth
    playbooks, and more.

    Args:
        job_id: ID from analyze_competitor(); status must be 'completed'

    Returns:
        The full report dict (nested structure), or {error} if not found / not ready.
    """
    user = await _resolve_user()
    if not user:
        return _auth_required_error()
    try:
        from app import jobs, _load_persisted_report
    except ImportError:
        return {"error": "SERVER_ERROR"}

    job = jobs.get(job_id)
    if job and str(job.get("user_id") or "") == str(user["id"]) and job.get("report"):
        return job["report"]
    try:
        from modules.insforge_client import get_report_record
        record = await get_report_record(job_id)
    except Exception:
        record = None
    if record and str(record.get("user_id") or "") == str(user["id"]):
        return record.get("report") or {"error": "REPORT_NOT_FOUND", "job_id": job_id}
    return {"error": "REPORT_NOT_FOUND", "job_id": job_id}


@mcp.tool()
@_track_mcp_tool("get_report_markdown")
async def get_report_markdown(job_id: str) -> dict:
    """Fetch the competitor analysis report as human-readable Markdown.

    Suitable for piping into agents that prefer text over structured JSON,
    or for direct display to end users.

    Args:
        job_id: ID from analyze_competitor(); status must be 'completed'

    Returns:
        {markdown: str} or {error: str}
    """
    user = await _resolve_user()
    if not user:
        return _auth_required_error()
    try:
        from app import jobs
    except ImportError:
        return {"error": "SERVER_ERROR"}

    job = jobs.get(job_id)
    if job and str(job.get("user_id") or "") == str(user["id"]) and job.get("markdown"):
        return {"markdown": job["markdown"]}
    try:
        from modules.insforge_client import get_report_record
        record = await get_report_record(job_id)
        if record and str(record.get("user_id") or "") == str(user["id"]):
            md = record.get("markdown")
            if md:
                return {"markdown": md}
    except Exception:
        pass
    return {"error": "MARKDOWN_NOT_FOUND", "job_id": job_id}


@mcp.tool()
@_track_mcp_tool("list_my_reports")
async def list_my_reports() -> dict:
    """List your recent competitor analysis reports (up to 50).

    Requires authentication. Returns a lightweight list (id, url,
    product_name, created_at, status) — use get_report(job_id) to fetch
    the full report for any of them.

    Returns:
        {reports: [{id, url, product_name, created_at, status}, ...]}
    """
    user = await _resolve_user()
    if not user:
        return _auth_required_error()
    try:
        from modules.supabase_client import list_user_reports
    except Exception:
        return {"error": "SERVER_ERROR"}
    rows = await list_user_reports(user["id"], limit=50)
    return {"reports": rows}


@mcp.tool()
@_track_mcp_tool("run_growth_audit")
async def run_growth_audit(
    url: str, product_name: Optional[str] = None, lang: Optional[str] = None
) -> dict:
    """Run a full Growth Audit — three linked strategic reports for a product.

    Unlike analyze_competitor (a single 15-signal intelligence snapshot), a
    Growth Audit produces an Executive Summary + a Diagnosis Report + a 30-day
    Action Plan, grounded in real channel/tactic playbooks. Best for 'how do I
    grow THIS product' rather than 'what is this competitor doing'.

    Takes ~4-6 minutes. Requires authentication and charges the
    run_growth_audit price (see estimate_cost); failed audits are refunded
    automatically. Poll with get_growth_audit(job_id) until status='completed'.

    Args:
        url: Product website URL to audit
        product_name: Optional product name override (defaults to domain)
        lang: Report language, 'en' (default) or 'zh'
    """
    user = await _resolve_user()
    if not user:
        return _auth_required_error()

    raw = (url or "").strip()
    if not raw:
        return {"error": "INVALID_URL", "hint": "Provide a non-empty URL"}
    if "://" not in raw:
        raw = "https://" + raw
    from urllib.parse import urlparse
    try:
        parsed = urlparse(raw)
        if not parsed.netloc:
            raise ValueError("no netloc")
    except Exception:
        return {"error": "INVALID_URL", "hint": f"Could not parse: {url!r}"}
    if parsed.scheme not in ("http", "https"):
        return {"error": "INVALID_URL", "hint": "Only http/https URLs are supported"}

    _lang = (lang or "").strip().lower()
    if _lang not in ("en", "zh"):
        _lang = "en"

    try:
        from app import (
            _growth_audit_jobs, _run_growth_audit,
        )
    except ImportError:
        return {"error": "SERVER_ERROR", "hint": "growth audit unavailable"}
    charge, charge_error = await _charge_task(user, "run_growth_audit")
    if charge_error:
        return charge_error

    import asyncio as _aio
    job_id = f"ga-{uuid.uuid4().hex[:8]}"
    while job_id in _growth_audit_jobs:
        job_id = f"ga-{uuid.uuid4().hex[:8]}"
    normalized_url = raw
    _growth_audit_jobs[job_id] = {
        "status": "running",
        "product_name": product_name or parsed.netloc,
        "url": normalized_url,
        "lang": _lang,
        "user_id": user["id"],
        "credit_charge": charge,
        "progress": {
            "fetch": "pending",
            "executive_summary": "pending",
            "diagnosis": "pending",
            "action_plan": "pending",
        },
        "reports": None,
    }
    _aio.create_task(_run_growth_audit(job_id, normalized_url, product_name, _lang))
    return {
        "job_id": job_id,
        "status": "started",
        "hint": "Poll get_growth_audit(job_id) every 20-30s until status='completed'",
    }


@mcp.tool()
@_track_mcp_tool("run_growth_plan")
async def run_growth_plan(
    own_url: str, competitor_urls: list[str], own_name: Optional[str] = None, lang: Optional[str] = "zh"
) -> dict:
    """Run the complete A+B growth plan: evidence-backed research on 1-3 competitors
    plus an execution plan for your own product, with a conclusion card first.

    Every figure carries a source, date and confidence. Charges run_growth_plan
    credits (see estimate_cost); refunded in full if the job fails or the report
    misses the quality bar (75/100 and no hard redlines). Takes ~10-20 minutes.
    Poll get_growth_plan(job_id); the conclusion card appears before the full report.

    Args:
        own_url: Your product website
        competitor_urls: 1-3 competitor websites
        own_name: Optional display name for your product
        lang: Report language; only 'zh' for now
    """
    user = await _resolve_user()
    if not user:
        return _auth_required_error()
    try:
        from app import _persist_report_v2
        from modules.report_v2 import service as report_v2
    except ImportError:
        return {"error": "SERVER_ERROR", "hint": "growth plan unavailable"}
    if not report_v2.enabled_for(user):
        return {"error": "NOT_ENABLED", "hint": "run_growth_plan is not open for this account yet"}
    spec, err = report_v2.validate({
        "own_url": own_url, "own_name": own_name, "competitor_urls": competitor_urls, "lang": lang or "zh",
    })
    if err:
        return {"error": "INVALID_ARGUMENT", "hint": err}
    charge, charge_error = await _charge_task(user, report_v2.TASK)
    if charge_error:
        return charge_error
    job_id = report_v2.start(user, spec, charge, _persist_report_v2, surface="mcp")
    return {"job_id": job_id, "status": "started",
            "hint": "Poll get_growth_plan(job_id) every 60s; card arrives first, status='completed' when done"}


@mcp.tool()
@_track_mcp_tool("get_growth_plan")
async def get_growth_plan(job_id: str) -> dict:
    """Read a growth plan's status, conclusion card, score and Markdown report. Free."""
    user = await _resolve_user()
    if not user:
        return _auth_required_error()
    try:
        from app import _load_report_v2
    except ImportError:
        return {"error": "SERVER_ERROR", "hint": "growth plan unavailable"}
    found = _load_report_v2(job_id)
    if not found or str(found["user_id"]) != str(user["id"]):
        return {"error": "NOT_FOUND", "hint": f"No growth plan {job_id} for this account"}
    return found["view"]


@mcp.tool()
@_track_mcp_tool("get_growth_audit")
async def get_growth_audit(job_id: str) -> dict:
    """Fetch a Growth Audit's three reports (Executive Summary, Diagnosis,
    Action Plan) as Markdown.

    Args:
        job_id: ID from run_growth_audit() (starts with 'ga-')

    Returns:
        {status, reports: {executive_summary, diagnosis_report, action_plan}}
        while running, only {status, progress} is returned.
    """
    user = await _resolve_user()
    if not user:
        return _auth_required_error()
    try:
        from app import _growth_audit_jobs
    except ImportError:
        return {"error": "SERVER_ERROR"}

    job = _growth_audit_jobs.get(job_id)
    if job and str(job.get("user_id") or "") == str(user["id"]):
        status = job.get("status", "running")
        if status == "completed" and job.get("reports"):
            return {"status": "completed", "reports": job["reports"]}
        if status == "failed":
            return {"status": "failed", "error": job.get("error", "unknown")}
        return {"status": status, "progress": job.get("progress", {})}

    # InsForge survives restarts and cross-machine requests.
    try:
        from modules.insforge_client import get_report_record
        record = await get_report_record(job_id)
        if record and str(record.get("user_id") or "") == str(user["id"]):
            rep = record.get("report") or {}
            reports = rep.get("reports")
            if reports and not rep.get("_partial"):
                return {"status": "completed", "reports": reports}
            if reports:
                return {"status": "running", "reports": reports}
    except Exception as e:
        log.warning("get_growth_audit supabase fallback failed: %s", e)
    return {"status": "not_found", "job_id": job_id}


@mcp.tool()
@_track_mcp_tool("browse_public_reports")
async def browse_public_reports(category: Optional[str] = None) -> dict:
    """Browse Analook's public competitor-intelligence report gallery.

    Returns recently published public reports (product name, domain, category,
    and a link). No authentication or credits required — a fast way to discover
    existing analyses before spending a credit on a fresh one.

    Args:
        category: Optional filter, e.g. 'AI / Agents', 'Dev Tools',
                  'Crypto / Web3', 'Marketing / SEO', 'SaaS / Other'
    """
    try:
        from app import _public_reports_data
    except ImportError:
        return {"error": "SERVER_ERROR"}
    reports = await _public_reports_data()
    if category:
        cl = category.strip().lower()
        reports = [r for r in reports if cl in (r.get("category") or "").lower()]
    out = []
    for r in reports[:60]:
        rid = r["id"]
        path = f"/share/audit/{rid}" if str(rid).startswith("ga-") else f"/report/{rid}"
        out.append({
            "id": rid,
            "product_name": r.get("product_name"),
            "domain": r.get("domain"),
            "category": r.get("category"),
            "url": f"https://www.analook.com{path}",
        })
    return {"count": len(out), "reports": out}


@mcp.tool()
@_track_mcp_tool("estimate_cost")
async def estimate_cost(
    task: Optional[str] = None, competitors: int = 0, pages: int = 1
) -> dict:
    """Quote the credit price of a task before running it. Free, no auth.

    Args:
        task: quick_scan, run_growth_audit, analyze_competitor,
              diagnose_oss_repo, run_growth_plan, seo_snapshot,
              social_deep_dive, geo_visibility, traffic_sources or
              page_screenshots. Omit to get the full price list, top-up packs
              and subscriptions.
        competitors: run_growth_plan only, 1-3
        pages: page_screenshots only

    Returns:
        {task, credits, list_price_usd, available, requires, refund_policy}
    """
    from modules.credit_catalog import catalogue, estimate

    if not task:
        return catalogue()
    result = estimate(task.strip(), competitors=competitors, pages=pages)
    if result.get("error") == "UNKNOWN_TASK":
        result["error"] = "INVALID_ARGUMENT"
    return result


@mcp.tool()
@_track_mcp_tool("get_balance")
async def get_balance() -> dict:
    """Return the account credit balance shared by the web app, API and every
    MCP key of this account. Free.
    """
    user = await _resolve_user()
    if not user:
        return _auth_required_error()
    from modules import credit_service
    return await credit_service.get_balance(user)


@mcp.tool()
@_track_mcp_tool("list_usage")
async def list_usage(limit: int = 50) -> dict:
    """List recent credit charges and refunds for this account, newest first.
    Free.

    Args:
        limit: 1-200 rows (default 50)
    """
    user = await _resolve_user()
    if not user:
        return _auth_required_error()
    from modules import credit_service
    return {"usage": await credit_service.list_usage(user, limit)}


# ---------------------------------------------------------------------------
# ASGI app — mount this at /mcp in the main FastAPI app
# ---------------------------------------------------------------------------
def build_mcp_app():
    """Build the Streamable HTTP ASGI app, wrapped with Bearer middleware."""
    # Instrument BEFORE generating the ASGI app. FastMCP materializes its
    # middleware stack in streamable_http_app(); doing this afterwards means
    # PostHog cannot observe stateless sessions or tool calls.
    try:
        from modules.posthog_track import get_client
        from posthog.mcp import instrument
        from posthog.mcp.types import MCPAnalyticsOptions, UserIdentity
        instrument(
            mcp,
            get_client(),
            MCPAnalyticsOptions(
                enable_conversation_id=True,
                enable_exception_autocapture=True,
                identify=lambda request, extra: UserIdentity(
                    distinct_id=_posthog_distinct_id(),
                    properties={
                        "auth_type": (
                            "authenticated" if _current_token.get() else "anonymous"
                        ),
                    },
                ),
            ),
        )
    except Exception as _ph_err:
        log.warning("PostHog MCP instrumentation skipped: %s", _ph_err, exc_info=True)

    raw_app = mcp.streamable_http_app()
    # Starlette apps support add_middleware AFTER instantiation only if the
    # middleware stack hasn't been built yet; FastMCP's app is already built.
    # So we wrap it manually using a simple ASGI adapter.
    from starlette.applications import Starlette
    from starlette.routing import Mount

    wrapped = Starlette(
        routes=[Mount("/", app=raw_app)],
        middleware=[],
    )
    wrapped.add_middleware(BearerAuthMiddleware)

    return wrapped
