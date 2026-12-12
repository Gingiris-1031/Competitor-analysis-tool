"""竞品调研 MVP 工具 — FastAPI 后端"""
import asyncio
import contextvars
import json as _json
import logging
import os
import time

log = logging.getLogger(__name__)
from fastapi import FastAPI, Request, Response
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel
from traceroot import observe
from typing import Optional
from urllib.parse import quote, urlparse

from modules.supabase_client import (
    verify_token_and_get_user,
    get_user_profile, save_report_to_db, list_user_reports,
)
from modules.polar_payment import (
    create_checkout as _polar_create_checkout,
    handle_webhook_event as _polar_handle_webhook_event,
    PRODUCTS as POLAR_PRODUCTS,
    verify_webhook_signature as polar_verify_signature,
    mark_event_seen as polar_mark_seen,
)
from modules.clink_payment import (
    create_checkout as clink_create_checkout,
    handle_webhook_event as clink_handle_webhook_event,
    verify_webhook_signature as clink_verify_signature,
    mark_event_seen as clink_mark_seen,
    CLINK_PRODUCTS,
    PLAN_CREDITS as CLINK_PLAN_CREDITS,
    plan_available as clink_plan_available,
)

# Active payment provider: 'clink' (default) or 'polar' (legacy fallback)
_PAYMENT_PROVIDER = os.environ.get("PAYMENT_PROVIDER", "clink").lower()

# Unified product list for /api/checkout validation
PRODUCTS = CLINK_PRODUCTS if _PAYMENT_PROVIDER == "clink" else POLAR_PRODUCTS

# Propagate the MCP sub-app's lifespan (StreamableHTTPSessionManager.run())
# through FastAPI's own lifespan — Starlette Mount does NOT call sub-app
# lifespans automatically, so without this the MCP endpoint raises
# "Task group is not initialized" on the first request.
from contextlib import asynccontextmanager as _asynccontextmanager

def _init_tracing() -> None:
    from pathlib import Path
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent / ".env")
    if not os.getenv("TRACEROOT_API_KEY"):
        return
    try:
        import traceroot
        traceroot.initialize()
    except Exception as e:
        log.warning("traceroot init failed, tracing disabled: %s", e)
        traceroot.initialize(enabled=False)


@_asynccontextmanager
async def _analook_lifespan(app_):
    _init_tracing()
    from modules import insforge_client as _ic
    _sweeper = asyncio.create_task(_report_v2_sweeper()) if _ic.enabled() else None
    from modules import preview_reminder as _pr
    _reminders = asyncio.create_task(_pr.loop()) if _ic.enabled() and _pr.enabled() else None
    try:
        from modules.mcp_app import mcp as _mcp
        async with _mcp.session_manager.run():
            yield
    except Exception as _mcp_lifespan_err:
        import logging as _log
        _log.getLogger(__name__).warning(
            "MCP lifespan not started (%s) — MCP endpoint will be unavailable, HTTP API unaffected",
            _mcp_lifespan_err,
        )
        yield
    finally:
        if _sweeper:
            _sweeper.cancel()
        if _reminders:
            _reminders.cancel()
        try:
            from modules.report_v2 import service as _report_v2
            await _report_v2.refund_unfinished()
        except Exception:
            pass
        # Flush buffered PostHog events on shutdown. Best-effort — a failed
        # flush must never take down the app.
        from modules import posthog_track
        posthog_track.shutdown()

# Interactive API docs + the OpenAPI schema hand an attacker a full map of
# every endpoint/parameter/model. Disable them in production by default; set
# EXPOSE_API_DOCS=1 to re-enable locally when you need the Swagger UI.
_EXPOSE_API_DOCS = os.environ.get("EXPOSE_API_DOCS", "").lower() in ("1", "true", "yes")
app = FastAPI(
    title="AnyRival — 竞品情报分析",
    lifespan=_analook_lifespan,
    docs_url="/docs" if _EXPOSE_API_DOCS else None,
    redoc_url="/redoc" if _EXPOSE_API_DOCS else None,
    openapi_url="/openapi.json" if _EXPOSE_API_DOCS else None,
)


_REQUEST_LANG: contextvars.ContextVar[str] = contextvars.ContextVar("analook_request_lang", default="en")


def _request_lang(request: Request) -> str:
    """API error language: ?lang=, then the page that made the call, then Accept-Language; default en."""
    lang = (request.query_params.get("lang") or "").strip().lower()
    if lang in ("en", "zh"):
        return lang
    referer = request.headers.get("referer") or ""
    if referer:
        ref = urlparse(referer)
        zh = ref.path == "/zh" or ref.path.startswith("/zh/") or "lang=zh" in ref.query
        return "zh" if zh else "en"
    return _accept_language_pick(request.headers.get("accept-language") or "")


def _accept_language_pick(header: str) -> str:
    """Highest-q of en/zh in Accept-Language; ties keep header order."""
    best, best_q = "en", 0.0
    for part in header.split(","):
        tag, _, params = part.strip().partition(";")
        base = tag.strip().lower().split("-")[0]
        if base not in ("en", "zh"):
            continue
        q = 1.0
        for param in params.split(";"):
            key, _, val = param.strip().partition("=")
            if key.strip() == "q":
                try:
                    q = float(val)
                except ValueError:
                    q = 0.0
        if q > best_q:
            best, best_q = base, q
    return best


def _msg(en: str, zh: str) -> str:
    return zh if _REQUEST_LANG.get() == "zh" else en


@app.middleware("http")
async def request_lang(request: Request, call_next):
    _REQUEST_LANG.set(_request_lang(request))
    return await call_next(request)


# Final-copy gate: 503 makes payment providers retry instead of acknowledging
# events that have not been persisted. Static pages and health remain available.
@app.middleware("http")
async def migration_maintenance(request: Request, call_next):
    from modules.migration_guard import maintenance_enabled, blocks_path
    if maintenance_enabled() and blocks_path(request.url.path):
        return JSONResponse(
            {"error": "maintenance", "message": "Database maintenance in progress. Please retry shortly."},
            status_code=503, headers={"Retry-After": "120", "Cache-Control": "no-store"})
    return await call_next(request)


@app.get("/internal/migration-status")
async def migration_status(request: Request):
    import hmac
    from modules.migration_guard import FLAG, maintenance_enabled
    if not FLAG.exists() or not hmac.compare_digest(
            request.headers.get("X-Migration-Token", ""), FLAG.read_text().strip()):
        return JSONResponse({"error": "forbidden"}, status_code=403)
    return {"maintenance": maintenance_enabled(),
            "running_jobs": sum(j.get("status") == "running" for j in jobs.values()),
            "running_audits": sum(j.get("status") == "running" for j in _growth_audit_jobs.values())}


@app.middleware("http")
async def persisted_report_privacy(request: Request, call_next):
    import re
    from modules.report_access import report_id_for_path, owner_can_read
    from modules.supabase_client import separate_data_backend, get_supabase
    from modules.migration_guard import maintenance_enabled
    report_id = report_id_for_path(request.url.path)
    if report_id and re.fullmatch(r"/(?:zh/)?report/(?:gp|qs|oa)-[a-z0-9]+", request.url.path):
        # These aliases only redirect to the v2 shared view, which enforces its own share toggle.
        report_id = None
    if report_id and separate_data_backend() and not maintenance_enabled():
        try:
            def read_access():
                return get_supabase().table("reports").select("user_id,is_public").eq("id", report_id).limit(1).execute().data
            rows = await asyncio.to_thread(read_access)
            row = rows[0] if rows else None
            if row and row.get("is_public") is False:
                user = await _extract_user(request)
                if not owner_can_read(row, user):
                    return JSONResponse({"error": "This report is private."}, status_code=403,
                                        headers={"Cache-Control": "no-store"})
        except Exception:
            return JSONResponse({"error": "Report access verification unavailable"}, status_code=503,
                                headers={"Cache-Control": "no-store"})
    return await call_next(request)


# ── Security response headers ────────────────────────────────────────────────
# Added on every response (defends clickjacking, MIME sniffing, protocol
# downgrade, referrer leakage). CSP is scoped to frame-ancestors only so it
# can't break inline scripts/styles the site relies on.
@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Content-Security-Policy", "frame-ancestors 'self'")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault(
        "Strict-Transport-Security", "max-age=63072000; includeSubDomains")
    response.headers.setdefault(
        "Permissions-Policy", "geolocation=(), microphone=(), camera=()")
    return response


# ── Compression and static caching ───────────────────────────────────────
# Text responses are gzipped; media, the MCP transport and event streams are
# passed through untouched. Versioned (?v=) CSS/JS/font/media files are
# immutable; other static assets are cached for a day; HTML is left alone.
from starlette.middleware.gzip import GZipMiddleware as _GZip

_GZIP_EXT = {"", ".html", ".css", ".js", ".mjs", ".json", ".txt", ".xml", ".md", ".svg", ".webmanifest", ".vtt"}
_STATIC_EXT = {".css", ".js", ".mjs", ".svg", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".ico", ".avif",
               ".woff", ".woff2", ".ttf", ".mp4", ".webm", ".vtt"}


def _ext(path: str) -> str:
    leaf = path.rsplit("/", 1)[-1]
    return ("." + leaf.rsplit(".", 1)[-1].lower()) if "." in leaf else ""


class _SelectiveGZip:
    def __init__(self, app, minimum_size: int = 1024):
        self.app, self.gzip = app, _GZip(app, minimum_size=minimum_size)

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            path = scope.get("path", "")
            accept = dict(scope.get("headers") or []).get(b"accept", b"")
            if (_ext(path) in _GZIP_EXT and not path.startswith("/mcp")
                    and b"text/event-stream" not in accept):
                return await self.gzip(scope, receive, send)
        return await self.app(scope, receive, send)


app.add_middleware(_SelectiveGZip, minimum_size=1024)


@app.middleware("http")
async def static_cache_headers(request: Request, call_next):
    response = await call_next(request)
    ext = _ext(request.url.path)
    if (request.method in ("GET", "HEAD") and response.status_code in (200, 206, 304)
            and ext in _STATIC_EXT and "cache-control" not in response.headers):
        response.headers["Cache-Control"] = ("public, max-age=31536000, immutable" if "v" in request.query_params
                                             else "public, max-age=86400")
    return response


# ── AI crawler log ────────────────────────────────────────────────────────
# Counts known AI/search crawler requests per bot and path for the GEO
# dashboard. A crawler fetch is not evidence of an AI citation.
@app.middleware("http")
async def ai_crawler_log(request: Request, call_next):
    response = await call_next(request)
    try:
        from modules.ai_crawlers import classify
        hit = classify(request.headers.get("user-agent"))
        if hit and request.method in ("GET", "HEAD"):
            from modules.posthog_track import track_crawler_hit
            track_crawler_hit(hit["bot"], hit["operator"], hit["purpose"],
                              request.url.path[:300], response.status_code)
    except Exception:
        pass
    return response


# ── canonical host redirect ─────────────────────────────────────────────
# Single-hop 301 to https://www.anyrival.com for the apex and for the old analook.com hosts.
# Fly.io terminates TLS at the edge, so request.url reports scheme="http"; always redirect to https.
# On the old hosts only page loads move: APIs, MCP, webhooks, the auth return (?code=) and the sign-in handoff page keep working
# there because existing clients and callbacks may not follow a 301.
_CANONICAL_HOST = "www.anyrival.com"
_OLD_HOSTS = {"analook.com", "www.analook.com"}
_OLD_HOST_KEEP = ("/api/", "/mcp", "/internal/", "/.well-known/", "/auth-handoff.html")


@app.middleware("http")
async def canonical_host_redirect(request: Request, call_next):
    host = (request.headers.get("host") or "").lower().split(":")[0]
    path = request.url.path
    move = host == "anyrival.com" or (
        host in _OLD_HOSTS
        and request.method in ("GET", "HEAD")
        and not path.startswith(_OLD_HOST_KEEP)
        and "code" not in request.query_params
    )
    if move:
        query = f"?{request.url.query}" if request.url.query else ""
        return JSONResponse(
            content=None,
            status_code=301,
            headers={"Location": f"https://{_CANONICAL_HOST}{path}{query}", "Cache-Control": "public, max-age=86400"},
        )
    return await call_next(request)


# ---------------------------------------------------------------------------
# Auth helpers
# ---------------------------------------------------------------------------

async def _extract_user(request: Request) -> dict | None:
    """Resolve legacy or safely linked InsForge bearer identities.

    Supabase remains the account/credit authority during the staged cutover.
    An InsForge token is accepted only after the verified identity is atomically
    bound to the same-email legacy account; otherwise it fails closed.
    """
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        return None
    token = auth[7:].strip()
    if not token:
        return None
    legacy_user = await verify_token_and_get_user(token)
    if legacy_user:
        return legacy_user
    try:
        from modules.insforge_client import link_insforge_identity, verify_user_token
        insforge_user = await verify_user_token(token)
        if insforge_user:
            return await link_insforge_identity(insforge_user)
    except Exception as exc:
        log.debug("InsForge identity bridge unavailable: %s", exc)
    return None


def _service_degraded_response() -> JSONResponse | None:
    """Return a 503 if Supabase is supposed to be configured but isn't.
    Use this at the top of any endpoint that needs Supabase to function —
    avoids returning a misleading 401 when the actual issue is server-side.
    Returns None when service is healthy or in dev mode."""
    from modules.supabase_client import get_supabase, get_auth_supabase, supabase_required
    if supabase_required() and (get_supabase() is None or get_auth_supabase() is None):
        return JSONResponse(
            {
                "error": _msg("Service temporarily unavailable: Supabase is not configured", "服务暂时不可用：Supabase 未正确配置"),
                "code": "SERVICE_DEGRADED",
                "hint": "Backend cannot reach Supabase. Check SUPABASE_URL / SUPABASE_SERVICE_KEY.",
            },
            status_code=503,
        )
    return None


async def _require_credits(request: Request, task: str | None = None):
    """
    检查用户积分。返回 (user, error_response)。
    - user = None & error = None         → Supabase NOT configured (dev mode), 放行
    - user = dict & error = None         → 验证成功，积分已扣减
    - user = None & error = JSONResponse → 拦截
        - 503 if Supabase IS supposed to be configured but client init failed
              (this used to silently fall to dev mode and drop reports/credits)
        - 401 if Supabase OK but user not authenticated
        - 402 if user authenticated but out of credits
    """
    user = await _extract_user(request)

    from modules.supabase_client import get_supabase, get_auth_supabase, supabase_required
    sb = get_supabase()

    if not sb or (supabase_required() and get_auth_supabase() is None):
        # Branch 1: dev mode (no SUPABASE_URL in env) → allow anonymous use.
        # Branch 2: SUPABASE_URL is set but client init failed → REFUSE.
        # The old code merged these two branches → reports for real users
        # were silently dropped during prod misconfig (the bug we just hit).
        if supabase_required():
            return None, JSONResponse(
                {
                    "error": _msg("Service temporarily unavailable: Supabase is not configured", "服务暂时不可用：Supabase 未正确配置"),
                    "code": "SERVICE_DEGRADED",
                    "hint": "Backend cannot reach Supabase. Reports cannot be saved. "
                            "Check SUPABASE_URL / SUPABASE_SERVICE_KEY env vars.",
                },
                status_code=503,
            )
        return None, None

    # 未登录 → 要求登录
    if not user:
        return None, JSONResponse(
            {"error": _msg("Please sign in first", "请先登录"), "code": "AUTH_REQUIRED"},
            status_code=401,
        )

    # 扣减积分（原子操作，余额不足时返回 402）；扣费记录挂到 request.state，
    # 任务整体失败时据此退回。
    from modules import credit_service
    from modules.credit_catalog import LEGACY_REPORT_TASK, task_credits
    task = task or LEGACY_REPORT_TASK
    surface = "api" if request.headers.get("Authorization", "").startswith("Bearer ak_") else "web"
    charged = await credit_service.charge(
        user, task_credits(task), reason=f"{task}_debit", surface=surface,
    )
    if not charged["ok"]:
        if charged["error"] in ("SERVICE_DEGRADED", "CHARGE_FAILED"):
            return None, JSONResponse(
                {"error": _msg("The credit service is temporarily unavailable. Please retry shortly.", "积分服务暂时不可用，请稍后重试"), "code": charged["error"]},
                status_code=503,
            )
        return None, JSONResponse(
            {"error": _msg("Not enough credits. Top up or upgrade your plan.", "积分不足，请购买 credits 或升级套餐"), "code": "CREDITS_EXHAUSTED",
             "required_credits": task_credits(task)},
            status_code=402,
        )
    request.state.credit_charge = charged["charge"]
    return user, None

# In-memory store for analysis jobs
jobs: dict = {}

# ---------------------------------------------------------------------------
# Domain-level result cache (in-memory, single-instance)
# key = domain string, value = {"timestamp": float, "job": dict}
# ---------------------------------------------------------------------------
DOMAIN_CACHE_TTL = 30 * 60  # 30 minutes
_domain_cache: dict = {}

JOB_TIMEOUT = 5 * 60  # 5 minutes max per analysis job


@app.get("/api/health")
async def health_check():
    """Service health for monitoring + frontend banner.

    Returns 200 with status='ok' when Supabase auth/persistence is wired up.
    Returns 503 with status='degraded' when Supabase is supposed to be
    configured (SUPABASE_URL is set) but the client failed to initialize —
    in that state user reports get dropped. Frontends should show a red
    banner so users know the service is degraded.
    """
    from modules.supabase_client import get_supabase, supabase_required

    keys = {
        "OPENROUTER_API_KEY":  bool(os.environ.get("OPENROUTER_API_KEY", "").strip()),
        "SUPABASE_URL": bool(os.environ.get("SUPABASE_URL", "").strip()),
        "POLAR_ACCESS_TOKEN": bool(os.environ.get("POLAR_ACCESS_TOKEN", "").strip()),
        "CLINK_SECRET_KEY": bool(os.environ.get("CLINK_SECRET_KEY", "").strip()),
        "TINYFISH_API_KEY": bool(os.environ.get("TINYFISH_API_KEY", "").strip()),
    }

    from modules.supabase_client import get_auth_supabase
    supabase_ok = get_supabase() is not None and get_auth_supabase() is not None
    degraded = supabase_required() and not supabase_ok

    body = {
        "status": "degraded" if degraded else "ok",
        "supabase_ok": supabase_ok,
        "supabase_required": supabase_required(),
        "keys_configured": sum(1 for v in keys.values() if v),
        "keys": keys,
    }

    if degraded:
        body["warning"] = (
            "SUPABASE_URL is set but client failed to initialize — "
            "reports & credits cannot be persisted. Check SUPABASE_SERVICE_KEY."
        )
    # NOTE: always return HTTP 200. Railway's platform healthcheck may be
    # pointed at this endpoint and would restart the container on 503,
    # creating a redeploy loop. Frontend / monitoring should read body.status
    # for degradation. Use /api/health/strict if you want HTTP-status-based
    # alerting from a tool that supports it.
    return body


@app.get("/api/health/strict")
async def health_check_strict():
    """Like /api/health, but returns HTTP 503 when degraded.

    Use this from external monitors (Pingdom / UptimeRobot / Healthchecks.io)
    that page on non-2xx. Do NOT point Railway's container healthcheck here
    or a misconfigured Supabase will restart the service in a loop.
    """
    body = await health_check()
    if isinstance(body, dict) and body.get("status") == "degraded":
        return JSONResponse(body, status_code=503)
    return body


@app.get("/api/auth/canary-config")
async def auth_canary_config():
    """Return browser-safe InsForge config only during an approved rollout.

    The anon key is intentionally public, but the server-side identity bridge
    separately enforces the rollout mode and canary email allowlist. The
    project-admin API key is never returned.
    """
    from modules.insforge_client import auth_rollout_mode

    mode = auth_rollout_mode()
    base_url = os.environ.get("INSFORGE_URL", "").strip().rstrip("/")
    anon_key = os.environ.get("INSFORGE_ANON_KEY", "").strip()
    if mode not in {"canary", "all"} or not base_url or not anon_key:
        return JSONResponse(
            {"error": "InsForge Auth canary is not enabled"},
            status_code=404,
            headers={"Cache-Control": "no-store"},
        )
    return JSONResponse(
        {"baseUrl": base_url, "anonKey": anon_key, "mode": mode},
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/health/live")
async def health_check_live():
    """Liveness probe — process is up. Always 200. Use this for Railway's
    container healthcheck if you want one."""
    return {"status": "live"}


# =========================================================================
# Payment endpoints — Polar.sh
# =========================================================================

@app.post("/api/checkout")
async def create_checkout_session(request: Request):
    """Create a checkout session (Clink by default, Polar as legacy fallback)."""
    body = await request.json()
    plan = body.get("plan", "")
    # Validate against active provider's product list
    active_products = CLINK_PRODUCTS if _PAYMENT_PROVIDER == "clink" else POLAR_PRODUCTS
    if (plan not in active_products and plan not in CLINK_PLAN_CREDITS) or not clink_plan_available(plan):
        return JSONResponse({"error": f"Invalid plan: {plan}"}, status_code=400)

    # Get user info if authenticated
    user_email = ""
    user_id = ""
    user = await _extract_user(request)
    if user:
        user_email = user.get("email", "")
        user_id = user.get("id", "")

    metadata = None
    if plan == "plan_unlock":
        # Sold only against the buyer's own locked preview, so it cannot be bought as cheap credits.
        from modules.report_v2 import service as report_v2
        preview_id = str(body.get("preview_id") or "")
        if not user:
            return JSONResponse({"error": _msg("Please sign in first", "请先登录"), "code": "AUTH_REQUIRED"}, status_code=401)
        if preview_id and preview_id not in report_v2.jobs:
            replay = _fly_replay_if_foreign(request)
            if replay:
                return replay
        found = await asyncio.to_thread(_load_report_v2, preview_id) if preview_id else None
        view = (found or {}).get("view") or {}
        if (not found or str(found["user_id"]) != str(user_id) or view.get("status") != "locked"
                or not view.get("preview") or view.get("converted")):
            return JSONResponse({"error": _msg("This preview has expired. Please start again.", "预览已失效，请重新开始"),
                                 "code": "PREVIEW_EXPIRED"}, status_code=409)
        metadata = {"preview_id": preview_id}

    success_url = body.get("success_url", "https://www.anyrival.com/?payment=success")
    cancel_url = body.get("cancel_url", "https://www.anyrival.com/pricing.html?payment=canceled")

    if _PAYMENT_PROVIDER == "clink":
        result = await clink_create_checkout(
            plan,
            user_email=user_email,
            user_id=user_id,
            success_url=success_url,
            cancel_url=cancel_url,
            metadata=metadata,
        )
    else:
        result = await _polar_create_checkout(
            plan,
            user_email=user_email,
            success_url=success_url,
            user_id=user_id,
            cancel_url=cancel_url,
        )

    if result.get("error"):
        return JSONResponse({"error": result["error"]}, status_code=500)

    return result


@app.post("/api/webhook/polar")
async def polar_webhook(request: Request):
    """Handle Polar webhook events (kept for legacy subscriptions still on Polar).

    New payments go through Clink (/api/webhook/clink). This endpoint stays
    active until all active Polar subscriptions have churned or been migrated.
    """
    body = await request.body()
    headers = {k.lower(): v for k, v in request.headers.items()}

    secret = os.environ.get("POLAR_WEBHOOK_SECRET", "").strip()
    if secret:
        if not polar_verify_signature(body, headers, secret):
            log.warning("Polar webhook: invalid signature, id=%s", headers.get("webhook-id", ""))
            return JSONResponse({"error": "Invalid signature"}, status_code=401)
    else:
        log.warning("Polar webhook: POLAR_WEBHOOK_SECRET not set — signature NOT verified")

    event_id = headers.get("webhook-id", "")
    if not polar_mark_seen(event_id):
        log.info("Polar webhook: duplicate event_id=%s, skipping", event_id)
        return {"received": True, "duplicate": True}

    try:
        import json as _json_wb
        event = _json_wb.loads(body)
    except Exception:
        return JSONResponse({"error": "Invalid JSON"}, status_code=400)

    result = await _polar_handle_webhook_event(event)
    return {"received": True, **result}


@app.post("/api/webhook/clink")
async def clink_webhook(request: Request):
    """Handle Clink webhook events (payment confirmations, subscription changes).

    Security: HMAC-SHA256 over "{X-Clink-Timestamp}.{raw_body}" with
    CLINK_WEBHOOK_SIGNING_KEY (copy from Developers > Webhooks in Clink dashboard).
    Idempotent via in-memory event-id store (Clink retries up to 10× over ~24 h).
    """
    body = await request.body()

    # --- Signature verification ---
    signing_key = os.environ.get("CLINK_WEBHOOK_SIGNING_KEY", "").strip()
    timestamp = request.headers.get("X-Clink-Timestamp", "")
    signature = request.headers.get("X-Clink-Signature", "")

    if signing_key:
        if not clink_verify_signature(body, timestamp, signature, signing_key):
            log.warning("Clink webhook: invalid signature, ts=%s", timestamp)
            return JSONResponse({"error": "Invalid signature"}, status_code=401)
    else:
        log.warning("Clink webhook: CLINK_WEBHOOK_SIGNING_KEY not set — signature NOT verified")

    # --- Idempotency ---
    # Use timestamp + first 32 chars of body hash as event id (Clink doesn't
    # expose a dedicated event-id header like Polar's webhook-id).
    import hashlib as _hs
    event_fingerprint = timestamp + "-" + _hs.sha256(body).hexdigest()[:32]
    if not clink_mark_seen(event_fingerprint):
        log.info("Clink webhook: duplicate fingerprint=%s, skipping", event_fingerprint)
        return {"received": True, "duplicate": True}

    # --- Parse ---
    try:
        import json as _json_cw
        event = _json_cw.loads(body)
    except Exception:
        return JSONResponse({"error": "Invalid JSON"}, status_code=400)

    # --- Process ---
    result = await clink_handle_webhook_event(event)
    return {"received": True, **result}


# =========================================================================
# Public API v1 — for agents (Claude Code, MCP, external integrations)
# Auth: Bearer API key or Supabase JWT
# =========================================================================



@app.get("/api/v1/status/{job_id}")
async def api_v1_status(job_id: str):
    """Agent API: Poll analysis status."""
    job = jobs.get(job_id)
    if not job:
        # Try persisted report
        report = _load_persisted_report(job_id)
        if report:
            return {"status": "completed", "report_url": f"/api/v1/report/{job_id}"}
        return JSONResponse({"error": "Job not found"}, status_code=404)
    return {
        "status": job["status"],
        "progress": job.get("progress", {}),
        "product_name": job.get("product_name", ""),
    }


@app.get("/api/v1/report/{job_id}")
async def api_v1_report(job_id: str):
    """Agent API: Get the full analysis report as JSON."""
    job = jobs.get(job_id)
    if job and job.get("report"):
        return job["report"]
    # Try persisted
    report = _load_persisted_report(job_id)
    if report:
        return report
    return JSONResponse({"error": "Report not found"}, status_code=404)


@app.get("/api/v1/report/{job_id}/markdown")
async def api_v1_report_markdown(job_id: str):
    """Agent API: Get the analysis report as Markdown text.

    Same live-render semantics as /api/export: prefer regenerating from the
    persisted structured report (survives restarts; immune to stale
    "export failed" stubs), fall back to the in-memory markdown."""
    job = jobs.get(job_id)
    report = (job or {}).get("report") or _load_persisted_report(job_id)
    if report:
        try:
            from modules.report import report_to_markdown
            fresh = report_to_markdown(report)
            if fresh and fresh.strip():
                return PlainTextResponse(fresh)
        except Exception as _e:
            log.error("v1 markdown: report_to_markdown failed for %s: %s", job_id, _e)
    md = (job or {}).get("markdown")
    if md and "export failed" not in md.lower():
        return PlainTextResponse(md)
    return JSONResponse({"error": "Markdown not found"}, status_code=404)


@app.get("/api/v1/reports")
async def api_v1_list_reports(request: Request):
    """
    List current user's recent reports (server-side history).
    Requires Bearer token. Returns [{id, url, product_name, created_at, status}].
    ``?all=1`` (account page) adds running and failed jobs with their v2 kind, status, score and charge id;
    ``offset``/``limit`` page through them.
    """
    if (degraded := _service_degraded_response()):
        return degraded
    user = await _extract_user(request)
    if not user:
        return JSONResponse({"error": "AUTH_REQUIRED"}, status_code=401)
    q = request.query_params
    try:
        limit, offset = min(max(int(q.get("limit") or 50), 1), 50), max(int(q.get("offset") or 0), 0)
    except ValueError:
        return JSONResponse({"error": "limit and offset must be integers", "code": "INVALID_ARGUMENT"}, status_code=400)
    rows = await list_user_reports(user["id"], limit=limit + 1, offset=offset, all_statuses=q.get("all") == "1")
    return {"reports": rows[:limit], "offset": offset, "has_more": len(rows) > limit}


# =========================================================================
# API Key management — long-lived keys for MCP and automation tooling
# Auth: Bearer Supabase JWT (to create/list/revoke keys)
# Usage: pass the returned key as Bearer token for any other endpoint
# =========================================================================

@app.post("/api/keys")
async def create_api_key(request: Request):
    """Generate a new long-lived API key for the authenticated user.

    Returns the raw key ONCE — it is never stored in plain text.
    Body: {"name": "My MCP key"}  (name is optional, defaults to "Default key")
    """
    user = await _extract_user(request)
    if not user:
        return JSONResponse({"error": "AUTH_REQUIRED"}, status_code=401)

    body = await request.json()
    name = body.get("name", "Default key")

    import secrets, hashlib
    raw_key = "ak_" + secrets.token_urlsafe(36)
    key_hash = hashlib.sha256(raw_key.encode()).hexdigest()
    key_prefix = raw_key[:8]

    from modules.supabase_client import get_supabase
    sb = get_supabase()
    sb.table("api_keys").insert({
        "user_id": user["id"],
        "key_hash": key_hash,
        "key_prefix": key_prefix,
        "name": name,
    }).execute()

    return JSONResponse({
        "key": raw_key,
        "prefix": key_prefix,
        "name": name,
        "note": "Save this key — it won't be shown again."
    })


@app.get("/api/keys")
async def list_api_keys(request: Request):
    """List all API keys for the authenticated user (never returns raw keys)."""
    user = await _extract_user(request)
    if not user:
        return JSONResponse({"error": "AUTH_REQUIRED"}, status_code=401)
    from modules.supabase_client import get_supabase
    sb = get_supabase()
    result = (
        sb.table("api_keys")
        .select("id, key_prefix, name, created_at, last_used_at, revoked_at")
        .eq("user_id", user["id"])
        .order("created_at", desc=True)
        .execute()
    )
    return JSONResponse({"keys": result.data or []})


@app.delete("/api/keys/{key_id}")
async def revoke_api_key(key_id: str, request: Request):
    """Revoke an API key by ID. Only the owning user can revoke their own keys."""
    user = await _extract_user(request)
    if not user:
        return JSONResponse({"error": "AUTH_REQUIRED"}, status_code=401)
    from modules.supabase_client import get_supabase
    sb = get_supabase()
    sb.table("api_keys").update({"revoked_at": "now()"}).eq("id", key_id).eq("user_id", user["id"]).execute()
    return JSONResponse({"ok": True})
# ---------------------------------------------------------------------------
# MCP API key management — keys are issued by AnyRival and stored only as
# SHA-256 hashes in InsForge. The raw value is returned once on creation.
# ---------------------------------------------------------------------------
class McpKeyCreateRequest(BaseModel):
    name: str = "MCP key"


async def _extract_mcp_key_owner(request: Request) -> dict | None:
    """Use the same stable account identity for browser and MCP-key controls."""
    return await _extract_user(request)


@app.get("/api/mcp/keys")
async def list_mcp_keys(request: Request):
    owner = await _extract_mcp_key_owner(request)
    if not owner:
        return JSONResponse({"error": "AUTH_REQUIRED"}, status_code=401)
    from modules.insforge_client import list_mcp_api_keys
    return {"keys": await list_mcp_api_keys(owner["id"])}


@app.post("/api/mcp/keys")
async def create_mcp_key(payload: McpKeyCreateRequest, request: Request):
    owner = await _extract_mcp_key_owner(request)
    if not owner:
        return JSONResponse({"error": "AUTH_REQUIRED"}, status_code=401)
    from modules.insforge_client import create_mcp_api_key
    created = await create_mcp_api_key(owner["id"], payload.name)
    if not created:
        return JSONResponse({"error": "MCP_KEY_CREATE_FAILED"}, status_code=503)
    return {"key": created["key"], "id": created["id"], "name": created["name"], "shown_once": True}


class McpKeyBudgetRequest(BaseModel):
    monthly_budget_credits: int | None = None


@app.patch("/api/mcp/keys/{key_id}")
async def update_mcp_key_budget(key_id: str, payload: McpKeyBudgetRequest, request: Request):
    owner = await _extract_mcp_key_owner(request)
    if not owner:
        return JSONResponse({"error": "AUTH_REQUIRED"}, status_code=401)
    if payload.monthly_budget_credits is not None and payload.monthly_budget_credits < 0:
        return JSONResponse({"error": "INVALID_BUDGET"}, status_code=400)
    from modules.insforge_client import set_mcp_key_budget
    if not await set_mcp_key_budget(owner["id"], key_id, payload.monthly_budget_credits):
        return JSONResponse({"error": "KEY_NOT_FOUND"}, status_code=404)
    return {"id": key_id, "monthly_budget_credits": payload.monthly_budget_credits}


@app.get("/api/credits/catalog")
async def credits_catalog():
    from modules.credit_catalog import catalogue
    return catalogue()


@app.get("/api/credits/balance")
async def credits_balance(request: Request):
    user = await _extract_user(request)
    if not user:
        return JSONResponse({"error": "AUTH_REQUIRED"}, status_code=401)
    from modules import credit_service
    balance = await credit_service.get_balance(user)
    try:
        balance["free_preview_available"] = not await credit_service.used_free_preview(user)
    except Exception:
        balance["free_preview_available"] = False
    return balance


@app.get("/api/credits/usage")
async def credits_usage(request: Request, limit: int = 50):
    user = await _extract_user(request)
    if not user:
        return JSONResponse({"error": "AUTH_REQUIRED"}, status_code=401)
    from modules import credit_service
    return {"usage": await credit_service.list_usage(user, limit)}


@app.delete("/api/mcp/keys/{key_id}")
async def revoke_mcp_key(key_id: str, request: Request):
    owner = await _extract_mcp_key_owner(request)
    if not owner:
        return JSONResponse({"error": "AUTH_REQUIRED"}, status_code=401)
    from modules.insforge_client import revoke_mcp_api_key
    if not await revoke_mcp_api_key(owner["id"], key_id):
        return JSONResponse({"error": "KEY_NOT_FOUND"}, status_code=404)
    return {"revoked": True}


def _without_private_state(record: dict) -> dict | None:
    """Hide the Growth Audit resume checkpoint (owner/charge) from readers.
    v2 reports are owner-only and served by /api/v2/report, so legacy readers get None."""
    report = record.get("report") if isinstance(record, dict) else None
    if isinstance(report, dict) and "report_v2" in report:
        return None
    if isinstance(report, dict) and "_growth_audit_job" in report:
        report = {k: v for k, v in report.items() if k != "_growth_audit_job"}
        record = {**record, "report": report}
    return record


def _load_persisted_report_record(job_id: str) -> dict | None:
    """Load one complete report record from disk → InsForge → Supabase.

    Keeping metadata and report JSON on one repository path prevents a report
    from being readable through ``/api/report`` but returning 404 on its SSR
    page after a deploy or when it only exists in InsForge.
    """
    # Disk
    _reports_dir = os.path.join(os.path.dirname(__file__), "reports")
    path = os.path.join(_reports_dir, f"{job_id}.json")
    if os.path.exists(path):
        try:
            with open(path) as f:
                data = _json.load(f)
            return _without_private_state(data)
        except Exception:
            pass
    # InsForge (primary for new reports)
    try:
        from modules.insforge_client import get_report_record_sync
        record = get_report_record_sync(job_id)
        if record and record.get("report"):
            return _without_private_state(record)
    except Exception:
        pass

    # Legacy Supabase fallback
    try:
        from modules.supabase_client import get_supabase
        sb = get_supabase()
        if sb:
            result = sb.table("reports").select(
                "id,url,product_name,report,markdown,is_public,status,created_at"
            ).eq("id", job_id).limit(1).execute()
            if result.data and result.data[0].get("report"):
                return _without_private_state(result.data[0])
    except Exception:
        pass
    return None


def _load_persisted_report(job_id: str) -> dict | None:
    """Backward-compatible report-only view of the unified record loader."""
    record = _load_persisted_report_record(job_id)
    return record.get("report") if record else None


def _detect_report_lang(explicit=None, query=None, referer=None,
                        accept_language=None, default: str = "en") -> str:
    """Resolve the report language consistently for web and agent APIs."""
    lang = str(explicit or query or "").strip().lower()
    if lang not in {"en", "zh"}:
        ref = str(referer or "").lower()
        accept = str(accept_language or "").lower()
        if "/zh/" in ref or "lang=zh" in ref or accept.startswith("zh"):
            lang = "zh"
        elif accept.startswith("en"):
            lang = "en"
        else:
            lang = default if default in {"en", "zh"} else "en"
    return lang








@app.post("/api/cancel/{job_id}")
async def cancel_job(job_id: str):
    """取消正在进行的分析任务"""
    job = jobs.get(job_id)
    if not job:
        return JSONResponse({"error": "Job not found"}, status_code=404)
    if job["status"] == "running":
        job["cancelled"] = True
        job["status"] = "cancelled"
        # Mark all pending/running steps as done so frontend stops spinning
        for k in job["progress"]:
            if job["progress"][k] in ("pending", "running"):
                job["progress"][k] = "done"
    return {"status": job["status"]}


# =========================================================================
# Growth Audit — Premium feature ($49 one-time or 10 credits)
# =========================================================================

# Growth Audit jobs (separate from regular analysis jobs)
_growth_audit_jobs: dict = {}

def growth_audit_credits() -> int:
    from modules.credit_catalog import task_credits
    return task_credits("run_growth_audit")


def _growth_audit_response(job: dict) -> dict:
    """Return the durable polling shape for an in-memory or restored job."""
    response = {
        "status": job["status"],
        "product_name": job.get("product_name"),
        "url": job.get("url"),
        "progress": job.get("progress"),
    }
    if job.get("reports"):
        response["reports"] = job["reports"]
        response["site_data_summary"] = job.get("site_data_summary")
    if job.get("timing"):
        response["timing"] = job["timing"]
    if job["status"] == "failed":
        response["error"] = job.get("error", "Unknown error")
    return response


async def _mark_growth_audit_failed(job_id: str, job: dict | None = None) -> None:
    """Flag the persisted row failed (keeping saved sections) so it never resumes."""
    try:
        from modules.supabase_client import get_supabase
        sb = get_supabase()
        if sb:
            result = sb.table("reports").update({"status": "failed"}).eq("id", job_id).execute()
            if not getattr(result, "data", None) and job is not None:
                # Failed before any checkpoint/section was saved: record it so
                # history and polling still show the failure after a restart.
                sb.table("reports").upsert({
                    "id": job_id,
                    "user_id": job.get("user_id"),
                    "url": job.get("url"),
                    "product_name": job.get("product_name") or "Growth Audit",
                    "report": {"_partial": True, "lang": job.get("lang", "zh")},
                    "markdown": "",
                    "is_public": True,
                    "status": "failed",
                }).execute()
    except Exception as exc:
        log.error("Failed to mark growth audit %s failed: %s", job_id, exc)


async def _restore_growth_audit(job_id: str) -> dict | None:
    """Load a persisted audit and resume it once when its worker disappeared."""
    try:
        from modules.supabase_client import get_supabase
        sb = get_supabase()
        if not sb:
            return None
        result = sb.table("reports").select(
            "id,user_id,url,product_name,report,status"
        ).eq("id", job_id).limit(1).execute()
        rows = result.data or []
        if not rows:
            return None
        row = rows[0]
        report = row.get("report") or {}
        if isinstance(report, str):
            report = _json.loads(report)
        if row.get("status") == "completed":
            return {
                "status": "completed",
                "product_name": row.get("product_name"),
                "url": row.get("url"),
                "progress": {k: "done" for k in ("fetch", "executive_summary", "diagnosis", "action_plan")},
                "reports": report.get("reports") or {},
                "site_data_summary": report.get("site_data_summary"),
            }
        if row.get("status") == "failed":
            return {
                "status": "failed",
                "error": "Growth audit failed",
                "product_name": row.get("product_name"),
                "url": row.get("url"),
                "progress": {},
                "reports": report.get("reports") or None,
            }
        state = report.get("_growth_audit_job") or {}
        if row.get("status") != "running" or not state:
            return None

        # Legacy audits can no longer be generated: close the interrupted job and refund its charge.
        job = {
            "status": "failed",
            "error": "Growth audit was interrupted",
            "product_name": row.get("product_name") or row.get("url"),
            "url": row.get("url"),
            "user_id": row.get("user_id"),
            "progress": {},
            "credit_charge": state.get("credit_charge"),
            "reports": None,
        }
        _growth_audit_jobs[job_id] = job
        await _refund_job_charge(job, "growth_audit_failed_refund")
        await _mark_growth_audit_failed(job_id, job)
        return job
    except Exception as exc:
        log.error("Failed to restore growth audit %s: %s", job_id, exc)
        return None


def _persist_report_v2(job_id: str, job: dict):
    """Keep v2 growth plans private to their owner on disk and in the reports table."""
    from modules.report_v2 import service as report_v2

    view = report_v2.public_view(job_id, job)
    if job["status"] in ("completed", "below_bar"):
        view["quality"] = report_v2.quality_summary(job.get("result"))
    elif job["status"] == "failed":
        view["error_detail"] = job.get("error_detail")
    _write_report_v2(job_id, job["user_id"], view, report_v2.cost_of(job),
                     charge_id=(job.get("credit_charge") or {}).get("charge_id"))


def _write_report_v2(job_id: str, user_id, view: dict, cost: dict | None = None, *, charge_id: str | None = None):
    """``cost`` is internal (what the job cost us); it is stored beside the view, never in it.
    ``charge_id`` links the report to its credit-ledger rows on the account page."""
    extra = {**({"cost": cost} if cost else {}), **({"charge_id": charge_id} if charge_id else {})}
    record = {"job_id": job_id, "user_id": user_id, "report_v2": view, **extra}
    try:
        os.makedirs(os.path.join(REPORTS_DIR, "v2"), exist_ok=True)
        with open(os.path.join(REPORTS_DIR, "v2", f"{job_id}.json"), "w", encoding="utf-8") as f:
            _json.dump(record, f, ensure_ascii=False, default=str)
    except Exception:
        pass
    if view["status"] in ("completed", "below_bar", "locked"):
        asyncio.create_task(save_report_to_db(
            job_id=job_id, user_id=user_id, url=view["product"]["url"],
            product_name=view["product"]["name"], report={"report_v2": view, **extra},
            markdown=view.get("markdown") or "", is_public=False,
        ))


async def _snapshot_report_v2(job_id: str, job: dict):
    """Mirror a running/failed v2 job into the shared reports table for the sibling machine."""
    from modules import insforge_client
    from modules.report_v2 import service as report_v2

    if job["status"] not in ("running", "failed"):
        return None
    view = report_v2.public_view(job_id, job)
    url, name = view["product"]["url"], view["product"].get("name") or ""
    if job["status"] == "failed":
        view["error_detail"] = job.get("error_detail")
        return await insforge_client.save_report(
            job_id, job["user_id"], url, name, {"report_v2": view, "snapshot_at": time.time()}, "", False, "failed")
    report = {"report_v2": view, "snapshot_at": time.time(), "owner": job["owner"],
              "released": bool(job.get("released")), "resume": report_v2.resume_state(job),
              "charge_id": (job.get("credit_charge") or {}).get("charge_id")}
    return await insforge_client.snapshot_report_v2(job_id, job["user_id"], url, name, report, job["owner"])


def _report_v2_from_record(record: dict) -> dict | None:
    report = record.get("report") or {}
    view = report.get("report_v2")
    if not view:
        return None
    age = time.time() - float(report.get("snapshot_at") or 0)
    if view.get("status") == "running" and report.get("snapshot_at") and age > _REPORT_V2_STALE_S:
        state = report.get("resume")
        resumable = bool(state) and int(state.get("resumes") or 0) < _report_v2_service.MAX_RESUMES
        if resumable and age < _REPORT_V2_GIVE_UP_S:
            # A sibling machine's sweeper will pick this job up within a minute.
            view = {**view, "resuming": True}
        else:
            view = {**view, "status": "failed", "stage": "done", "error": "ServerRestart", "progress": 100}
    return {"user_id": record.get("user_id"), "view": view, "charge_id": report.get("charge_id")}


_REPORT_V2_STALE_S = 60
_REPORT_V2_GIVE_UP_S = 900


async def _resume_orphaned_report_v2() -> int:
    """Restart running v2 jobs whose machine went away (deploy, crash, OOM). Returns jobs taken over."""
    from modules import insforge_client
    from modules.report_v2 import service as report_v2

    taken, now = 0, time.time()
    for row in await insforge_client.list_running_report_v2():
        job_id, report = row.get("id"), row.get("report") or {}
        state = report.get("resume") or {}
        if not job_id or job_id in report_v2.jobs or not state.get("spec"):
            continue
        if not report.get("released") and now - float(report.get("snapshot_at") or 0) < _REPORT_V2_STALE_S:
            continue
        owner = report_v2.new_owner()
        claimed = {**report, "owner": owner, "released": False, "snapshot_at": now}
        if not await insforge_client.claim_report_v2(job_id, report.get("owner"), claimed):
            continue
        if int(state.get("resumes") or 0) >= report_v2.MAX_RESUMES:
            await report_v2.abandon(job_id, state, owner)
        else:
            log.warning("report_v2 resuming orphaned job %s", job_id)
            report_v2.resume(job_id, state, owner, _persist_report_v2)
            taken += 1
    return taken


async def _report_v2_sweeper() -> None:
    import random

    await asyncio.sleep(random.uniform(5, 15))
    while True:
        try:
            await _resume_orphaned_report_v2()
        except Exception:
            log.warning("report_v2 sweeper failed", exc_info=True)
        await asyncio.sleep(30)

from modules.report_v2 import service as _report_v2_service  # noqa: E402
_report_v2_service.snapshot_hook = _snapshot_report_v2


def _load_report_v2(job_id: str) -> dict | None:
    from modules.report_v2 import service as report_v2

    job = report_v2.jobs.get(job_id)
    if job:
        return {"user_id": job["user_id"], "view": report_v2.public_view(job_id, job)}
    path = os.path.join(REPORTS_DIR, "v2", f"{job_id}.json")
    try:
        with open(path, encoding="utf-8") as f:
            data = _json.load(f)
        return {"user_id": data.get("user_id"), "view": data.get("report_v2"), "charge_id": data.get("charge_id")}
    except Exception:
        pass
    try:
        from modules.insforge_client import get_report_record_sync
        found = _report_v2_from_record(get_report_record_sync(job_id) or {})
        if found:
            return found
    except Exception:
        pass
    return None


_REPORT_V2_LABELS = {"plan": "完整增长方案", "audit": "增长诊断", "scan": "快速扫描", "oss": "开源增长归因"}
_REPORT_V2_LABELS_EN = {"plan": "the full growth plan", "audit": "a Growth Audit", "scan": "a quick scan",
                        "oss": "an open-source diagnosis"}


async def _start_report_v2(request: Request, kind: str):
    """Start a v2 job of ``kind``. Charges its task's credits; refunds them if the job fails
    or (plan/audit) the report misses the 70-point, zero-redline bar."""
    from modules import credit_service
    from modules.credit_catalog import task_credits
    from modules.report_v2 import service as report_v2

    user = await _extract_user(request)
    if not user:
        return JSONResponse({"error": _msg("Please sign in first", "请先登录"), "code": "AUTH_REQUIRED"}, status_code=401)
    if not report_v2.enabled_for(user):
        return JSONResponse({"error": _msg("This report type is not available yet", "新版报告尚未开放"), "code": "NOT_ENABLED"}, status_code=404)
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body"}, status_code=400)
    spec, err = report_v2.validate(body if isinstance(body, dict) else {}, kind)
    if err:
        return JSONResponse({"error": err, "code": "INVALID_ARGUMENT"}, status_code=400)
    task = report_v2.KINDS[kind]["task"]
    scan_credits = task_credits(report_v2.KINDS["scan"]["task"])
    required = task_credits(task)
    preview_id = str(body.get("from_preview") or "") if kind == "plan" else ""
    preview = None
    if preview_id:
        # Unlocking a locked preview: its quick-scan credits count toward the full plan, once.
        if preview_id not in report_v2.jobs:
            replay = _fly_replay_if_foreign(request)
            if replay:
                return replay
        preview = await asyncio.to_thread(_load_report_v2, preview_id)
        if (not preview or str(preview["user_id"]) != str(user["id"]) or preview_id in _claimed_previews
                or not report_v2.unlockable(preview["view"], spec)):
            return JSONResponse({"error": _msg("This preview has expired. Please start again.", "预览已失效，请重新开始"), "code": "PREVIEW_EXPIRED"}, status_code=409)
        _claimed_previews.add(preview_id)
        required -= scan_credits
        _mark_preview(preview_id, preview, True)
    if not preview and not body.get("rerun"):
        owned = await report_v2.find_owned(spec, user["id"])
        if owned:
            # Already bought: offer the stored report before charging for a fresh run.
            return JSONResponse({"error": _msg("You already have this report.", "这份报告你已经有了。"),
                                 "code": "ALREADY_OWNED", "required_credits": required, **owned}, status_code=409)
    # "Run again" means fresh data: never answer it with a cached copy.
    cached = None if body.get("rerun") else await report_v2.find_cached(spec, user.get("id"))
    charged = await credit_service.charge(user, required, reason=f"{task}_debit", surface="web")
    if not charged["ok"] and preview:
        _mark_preview(preview_id, preview, False)
        _claimed_previews.discard(preview_id)
    if not charged["ok"]:
        if charged["error"] in ("SERVICE_DEGRADED", "CHARGE_FAILED"):
            return JSONResponse({"error": _msg("The credit service is temporarily unavailable. Please retry shortly.", "积分服务暂时不可用，请稍后重试"), "code": charged["error"]}, status_code=503)
        if kind == "plan" and not preview and not await credit_service.used_free_preview(user):
            # Not enough for the full plan: write the verdict card and A0 now and offer to unlock the rest.
            pre = await credit_service.charge(user, scan_credits, reason=report_v2.PREVIEW_DEBIT, surface="web")
            if pre["ok"]:
                job_id = report_v2.start(user, spec, pre["charge"], _persist_report_v2, surface="web", preview=True)
                return {"job_id": job_id, "status": "running", "credits": scan_credits, "kind": kind, "preview": True,
                        "unlock_credits": required - scan_credits, "poll_url": f"/api/v2/report/{job_id}"}
        return JSONResponse({
            "error": _msg(f"Not enough credits: {_REPORT_V2_LABELS_EN[kind]} needs {required} credits",
                          f"积分不足（{_REPORT_V2_LABELS[kind]}需要 {required} 积分）"), "code": "CREDITS_EXHAUSTED",
            "required_credits": required, "upgrade_url": "https://www.anyrival.com/pricing.html",
        }, status_code=402)
    if cached:
        job_id = report_v2.start_cached(user, spec, charged["charge"], cached, _persist_report_v2, surface="web")
    else:
        job_id = report_v2.start(user, spec, charged["charge"], _persist_report_v2, surface="web")
    return {"job_id": job_id, "status": "completed" if cached else "running", "credits": required, "kind": kind,
            "poll_url": f"/api/v2/report/{job_id}"}


# Previews being unlocked in this process: two quick clicks must not both pass the snapshot check.
_claimed_previews: set[str] = set()


def _mark_preview(job_id: str, found: dict, converted: bool):
    """Record that a locked preview was turned into a full plan, so its credits are counted only once."""
    from modules.report_v2 import service as report_v2

    job = report_v2.jobs.get(job_id)
    if job:
        job["converted"] = converted
        _persist_report_v2(job_id, job)
    else:
        found["view"] = {**found["view"], "converted": converted}
        _write_report_v2(job_id, found["user_id"], found["view"], charge_id=found.get("charge_id"))


_UNSUB_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex"><title>AnyRival</title></head>
<body style="margin:0;font-family:-apple-system,Arial,'PingFang SC',sans-serif;color:#000;background:#fff">
<main style="max-width:520px;margin:64px auto;padding:32px;border:1px solid #000;border-radius:24px">
<div style="height:4px;background:#C0D696;border-radius:2px;margin:0 0 20px"></div>
<p style="font:700 26px Georgia,serif;margin:0 0 18px">AnyRival</p>
<p style="line-height:1.7;margin:0 0 10px">{en}</p><p style="line-height:1.7;margin:0">{zh}</p>
<p style="margin:22px 0 0"><a href="https://www.anyrival.com/" style="color:#000">www.anyrival.com</a></p></main></body></html>"""


@app.api_route("/api/email/unsubscribe", methods=["GET", "POST"])
async def email_unsubscribe(request: Request, t: str = ""):
    """Footer link (GET) shows a confirm button; that button and Gmail/Yahoo one-click (POST) opt out at once."""
    from modules import posthog_track, preview_reminder

    user_id = preview_reminder.verify_token(t)
    if not user_id:
        return HTMLResponse(_UNSUB_PAGE.format(en="This unsubscribe link is not valid. Reply to any of our emails and we will remove you.",
                                               zh="这个退订链接无效。回复任意一封我们的邮件，我们会帮你退订。"), status_code=400)
    if request.method == "GET":
        # Mail scanners prefetch links, so the footer link only confirms; the button (and one-click) POST.
        form = (f'<form method="post" action="/api/email/unsubscribe?t={_html.escape(t, quote=True)}" style="margin:18px 0 0">'
                '<button type="submit" style="background:#000;color:#fff;border:0;border-radius:999px;padding:12px 22px;'
                'font-size:15px;font-weight:700;cursor:pointer">Unsubscribe · 退订</button></form>')
        return HTMLResponse(_UNSUB_PAGE.format(en="Stop reminder emails from AnyRival?", zh="不再接收 AnyRival 的提醒邮件？" + form))
    if not await preview_reminder.opt_out(user_id):
        return HTMLResponse(_UNSUB_PAGE.format(en="We could not save this right now. Please try again in a minute.",
                                               zh="暂时没能保存，请过一分钟再试。"), status_code=503)
    posthog_track.track_server_event(user_id, "email_unsubscribed", {"campaign": preview_reminder.CAMPAIGN},
                                     event_id=f"email_unsubscribed:{user_id}")
    return HTMLResponse(_UNSUB_PAGE.format(en="You are unsubscribed. We will not send you reminder emails again.",
                                           zh="已退订，我们不会再给你发提醒邮件。"))


@app.post("/api/v2/growth-plan")
async def start_growth_plan(request: Request):
    """Own product vs 1-3 competitors: A research + B execution plan."""
    return await _start_report_v2(request, "plan")


@app.post("/api/v2/growth-audit")
async def start_growth_audit_v2(request: Request):
    """Own product only (0-3 optional benchmarks): diagnosis + 30-day plan."""
    return await _start_report_v2(request, "audit")


@app.post("/api/v2/quick-scan")
async def start_quick_scan(request: Request):
    """Collect evidence and return 3 sourced preliminary findings in about a minute."""
    return await _start_report_v2(request, "scan")


@app.post("/api/v2/oss-attribution")
async def start_oss_attribution(request: Request):
    """One GitHub repo: star breakouts, ±48h attribution, stargazer mix, README audit and a 30-day launch plan."""
    return await _start_report_v2(request, "oss")


_suggest_hits: dict[str, list[float]] = {}


@app.get("/api/v2/competitor-suggestions")
@observe(name="competitor_suggestions", type="agent")
async def competitor_suggestions(request: Request, url: str = ""):
    """Prefill 1-3 competitors for the workspace so users don't have to research them first."""
    from modules.report_v2 import service as report_v2

    ip = (request.headers.get("fly-client-ip") or request.headers.get("x-forwarded-for")
          or (request.client.host if request.client else "") or "").split(",")[0].strip()
    now = time.time()
    hits = [t for t in _suggest_hits.get(ip, []) if now - t < 3600]
    if len(hits) >= 20:
        return JSONResponse({"competitors": [], "error": "RATE_LIMITED"}, status_code=429)
    _suggest_hits[ip] = hits + [now]
    try:
        competitors = await asyncio.wait_for(report_v2.suggest_competitors(url), timeout=20)
    except Exception:
        competitors = []
    return {"competitors": competitors}


@app.get("/api/v2/growth-plan/{job_id}")
@app.get("/api/v2/report/{job_id}")
async def get_growth_plan(job_id: str, request: Request):
    user = await _extract_user(request)
    if not user:
        return JSONResponse({"error": _msg("Please sign in first", "请先登录"), "code": "AUTH_REQUIRED"}, status_code=401)
    if job_id not in report_v2_jobs():
        replay = _fly_replay_if_foreign(request)
        if replay:
            return replay
    found = await asyncio.to_thread(_load_report_v2, job_id)
    if not found or str(found["user_id"]) != str(user["id"]):
        return JSONResponse({"error": _msg("Report not found", "报告不存在"), "code": "NOT_FOUND"}, status_code=404)
    view = found["view"]
    if not _v2_finished(view):
        return _v2_live_in_lang(job_id, view, request.query_params.get("lang"))
    for key in [k for k in _v2_live_tr if k[0] == job_id]:
        _v2_live_tr.pop(key, None)
    extras = await asyncio.to_thread(_get_v2_extras, job_id)
    plan = await asyncio.to_thread(_v2_plan_type, user["id"])
    return {**_v2_in_lang(view, extras, request.query_params.get("lang")),
            "shared": bool(extras.get("shared")), "can_export": plan in _V2_PAID_PLANS}


# ── Growth-plan report extras: share link, downloads (paid plans) and cached translations ──
_V2_PAID_PLANS = ("pro", "team", "autopilot", "autopilot_team")
_v2_translating: dict = {}


# First take and verdict card of running jobs, translated for the other page language: (job, lang, part) -> entry.
_v2_live_tr: dict = {}


async def _translate_live_part(part: str, src, lang: str):
    from modules.report_v2.llm import LLM
    from modules.report_v2.translate import translate_card, translate_quick
    fn = translate_quick if part == "quick" else translate_card
    return await asyncio.wait_for(fn(LLM(), src, lang), timeout=120)


def _v2_live_in_lang(job_id: str, view: dict, lang: str | None) -> dict:
    """While a job runs, show its first take and verdict card in the page language; translations run in the background."""
    if lang not in ("en", "zh") or lang == view.get("lang") or view.get("status") not in ("running", "locked"):
        return view
    out, pending = {**view, "shown_lang": view.get("lang")}, False
    for part in ("quick", "card"):
        src = view.get(part)
        if not src or (part == "card" and not src.get("verdict")):
            continue
        sig = _json.dumps(src, sort_keys=True, ensure_ascii=False)
        entry = _v2_live_tr.get((job_id, lang, part))
        failed = bool(entry) and entry["task"].done() and (entry["task"].cancelled() or entry["task"].exception())
        if not entry or entry["sig"] != sig or (failed and entry["tries"] < 3):
            if len(_v2_live_tr) > 300:
                _v2_live_tr.clear()
            tries = entry["tries"] + 1 if failed and entry["sig"] == sig else 1
            entry = {"sig": sig, "tries": tries, "task": asyncio.create_task(_translate_live_part(part, src, lang))}
            _v2_live_tr[(job_id, lang, part)] = entry
        task = entry["task"]
        if not task.done():
            pending = True
        elif not task.cancelled() and not task.exception():
            out[part] = task.result()
            out["shown_lang"] = lang
    out["live_translating"] = pending
    return out


def _v2_finished(view: dict | None) -> bool:
    return bool(view) and view.get("status") in ("completed", "below_bar") and bool(view.get("markdown"))


def _v2_extras_path(job_id: str) -> str:
    return os.path.join(REPORTS_DIR, "v2", f"{job_id}.extras.json")


def _get_v2_extras(job_id: str) -> dict:
    from modules import insforge_client
    try:
        if insforge_client.enabled():
            record = insforge_client.get_report_record_sync(job_id) or {}
            return dict((record.get("report") or {}).get("extras") or {})
        with open(_v2_extras_path(job_id), encoding="utf-8") as f:
            return dict(_json.load(f))
    except Exception:
        return {}


async def _update_v2_extras(job_id: str, **changes) -> bool:
    from modules import insforge_client
    extras = await asyncio.to_thread(_get_v2_extras, job_id)
    for key, value in changes.items():
        if key == "translation":
            extras.setdefault("translations", {})[value[0]] = value[1]
        else:
            extras[key] = value
    if insforge_client.enabled():
        return await insforge_client.update_report_extras(job_id, extras)
    try:
        os.makedirs(os.path.join(REPORTS_DIR, "v2"), exist_ok=True)
        with open(_v2_extras_path(job_id), "w", encoding="utf-8") as f:
            _json.dump(extras, f, ensure_ascii=False)
        return True
    except Exception:
        return False


def _v2_plan_type(user_id: str) -> str | None:
    try:
        from modules.supabase_client import get_supabase
        sb = get_supabase()
        rows = sb.table("profiles").select("plan_type").eq("id", user_id).execute().data if sb else []
        return (rows or [{}])[0].get("plan_type")
    except Exception:
        return None


def _v2_in_lang(view: dict, extras: dict, lang: str | None) -> dict:
    """Swap in a cached translation of the Markdown and verdict card when one exists for ``lang``."""
    translations = extras.get("translations") or {}
    out = {**view, "translations": sorted(translations), "shown_lang": view.get("lang")}
    if lang and lang != view.get("lang") and lang in translations:
        out.update(markdown=translations[lang]["markdown"], card=translations[lang].get("card") or view.get("card"),
                   shown_lang=lang)
    return out


async def _own_finished_v2(job_id: str, request: Request):
    """(user, view, None) for the signed-in owner of a finished report, else (None, None, error response)."""
    user = await _extract_user(request)
    if not user:
        return None, None, JSONResponse({"error": _msg("Please sign in first", "请先登录"), "code": "AUTH_REQUIRED"},
                                        status_code=401)
    found = await asyncio.to_thread(_load_report_v2, job_id)
    if not found or str(found["user_id"]) != str(user["id"]) or not _v2_finished(found["view"]):
        return None, None, JSONResponse({"error": _msg("Report not found", "报告不存在"), "code": "NOT_FOUND"},
                                        status_code=404)
    return user, found["view"], None


def _v2_pro_required():
    return JSONResponse({"error": _msg("Sharing and downloads are included with Pro.", "分享和下载是 Pro 套餐的功能。"),
                         "code": "PRO_REQUIRED", "upgrade_url": "/pricing.html"}, status_code=402)


async def _translate_v2(job_id: str, view: dict, lang: str) -> None:
    from modules.report_v2.llm import LLM
    from modules.report_v2.translate import to_language
    out = await asyncio.wait_for(to_language(LLM(), view["markdown"], view.get("card") or {}, lang), timeout=900)
    if not await _update_v2_extras(job_id, translation=(lang, out)):
        raise RuntimeError("translation_not_saved")


@app.post("/api/v2/report/{job_id}/translate")
async def translate_report_v2(job_id: str, request: Request):
    """Free for the owner. Each report is translated once per language; the page polls this until done.
    A poll that lands on the sibling machine may start a second run; the first saved result wins either way."""
    body = await request.json() if request.headers.get("content-type", "").startswith("application/json") else {}
    lang = str((body or {}).get("lang") or "").lower()
    if lang not in ("en", "zh"):
        return JSONResponse({"error": "lang must be en or zh", "code": "BAD_LANG"}, status_code=400)
    _, view, err = await _own_finished_v2(job_id, request)
    if err:
        return err
    if lang == view.get("lang") or lang in ((await asyncio.to_thread(_get_v2_extras, job_id)).get("translations") or {}):
        _v2_translating.pop((job_id, lang), None)
        return {"status": "done"}
    task = _v2_translating.get((job_id, lang))
    if task and task.done():
        _v2_translating.pop((job_id, lang), None)
        if task.cancelled() or task.exception():
            log.warning("report_v2 translation failed job=%s lang=%s", job_id, lang)
            return {"status": "failed"}
    elif task:
        return {"status": "running"}
    _v2_translating[(job_id, lang)] = asyncio.create_task(_translate_v2(job_id, view, lang))
    return {"status": "running"}


async def _set_v2_shared(user_id: str, job_id: str, view: dict, enabled: bool, lang: str | None = None) -> tuple[int, dict]:
    """Turn a finished report's public link on or off for its owner. Shared by the web page and the MCP share_report tool."""
    if enabled and view.get("status") != "completed":
        return 409, {"error": _msg("Only reports that passed the quality bar can be shared.", "只有通过质量线的报告可以分享。"),
                     "code": "NOT_SHAREABLE"}
    if enabled and await asyncio.to_thread(_v2_plan_type, user_id) not in _V2_PAID_PLANS:
        return 402, {"error": _msg("Sharing and downloads are included with Pro.", "分享和下载是 Pro 套餐的功能。"),
                     "code": "PRO_REQUIRED", "upgrade_url": "/pricing.html"}
    if not await _update_v2_extras(job_id, shared=enabled):
        return 503, {"error": _msg("Could not save. Please try again.", "保存失败，请重试。"), "code": "SAVE_FAILED"}
    lang = lang if lang in ("en", "zh") else view.get("lang")
    prefix = "/zh" if lang == "zh" else ""
    return 200, {"shared": enabled, "url": f"https://www.anyrival.com{prefix}/growth-plan.html?job={job_id}&shared=1"}


@app.post("/api/v2/report/{job_id}/share")
async def share_report_v2(job_id: str, request: Request):
    body = await request.json() if request.headers.get("content-type", "").startswith("application/json") else {}
    user, view, err = await _own_finished_v2(job_id, request)
    if err:
        return err
    status, out = await _set_v2_shared(user["id"], job_id, view, bool((body or {}).get("enabled", True)), (body or {}).get("lang"))
    return out if status == 200 else JSONResponse(out, status_code=status)


@app.get("/api/v2/report/{job_id}/export")
async def export_report_v2(job_id: str, request: Request):
    user, view, err = await _own_finished_v2(job_id, request)
    if err:
        return err
    if await asyncio.to_thread(_v2_plan_type, user["id"]) not in _V2_PAID_PLANS:
        return _v2_pro_required()
    extras = await asyncio.to_thread(_get_v2_extras, job_id)
    shown = _v2_in_lang(view, extras, request.query_params.get("lang"))
    return {k: shown.get(k) for k in ("job_id", "kind", "product", "competitors", "markdown", "card", "shown_lang")}


@app.get("/api/v2/shared/{job_id}")
async def shared_report_v2(job_id: str, request: Request):
    """Read-only view of a report its owner chose to share; works without signing in."""
    found = await asyncio.to_thread(_load_report_v2, job_id)
    shareable = found and _v2_finished(found["view"]) and found["view"].get("status") == "completed"
    extras = await asyncio.to_thread(_get_v2_extras, job_id) if shareable else {}
    if not extras.get("shared"):
        return JSONResponse({"error": _msg("This link is no longer shared.", "这个分享链接已关闭。"), "code": "NOT_SHARED"},
                            status_code=404)
    shown = _v2_in_lang(found["view"], extras, request.query_params.get("lang"))
    keep = ("job_id", "task", "kind", "status", "stage", "progress", "product", "competitors", "repo", "lang", "card",
            "score", "sellable", "markdown", "translations", "shown_lang")
    return {**{k: shown.get(k) for k in keep}, "shared_view": True}


def report_v2_jobs() -> dict:
    from modules.report_v2 import service as report_v2
    return report_v2.jobs




def _fly_replay_if_foreign(request: Request):
    """Ask fly-proxy to replay this request on the sibling machine.

    Iris 2026-07-07 bug (ga-343df106 "stuck at 8%, so slow"): analysis jobs
    live in per-process memory dicts, but the app runs on TWO Fly machines.
    The POST that creates a job lands on machine A; fly-proxy then load-
    balances the polling GETs, and every poll that hits machine B gets a
    404 — the progress bar freezes forever even though the audit is running
    fine on A. Responding with `fly-replay: elsewhere=true` makes the proxy
    transparently retry the request on the other machine.

    Returns a Response to short-circuit with, or None to handle locally.
    Loop guard: replayed requests carry fly-replay-src, so a job missing on
    BOTH machines falls through to the normal 404.
    """
    if request.headers.get("fly-replay-src"):
        return None          # already replayed once — genuinely not found
    if not os.environ.get("FLY_MACHINE_ID"):
        return None          # not running on Fly (local dev)
    return Response(status_code=204, headers={"fly-replay": "elsewhere=true"})


@app.get("/api/growth-audit/{job_id}")
async def get_growth_audit_status(job_id: str, request: Request):
    """Poll Growth Audit job status and get results."""
    job = _growth_audit_jobs.get(job_id)
    if not job:
        replay = _fly_replay_if_foreign(request)
        if replay is not None:
            return replay
        job = await _restore_growth_audit(job_id)
        if not job:
            return JSONResponse({"error": "Job not found"}, status_code=404)
    return _growth_audit_response(job)


# ─── Growth Audit public share ─────────────────────────────────────────────
# Phase 2: lets a user share their completed audit at /share/audit/<job_id>.
# No auth required to read; the share URL is unguessable (full uuid hex).
@app.get("/api/share/audit/{job_id}")
async def get_growth_audit_share(job_id: str):
    """Public read-only view of a completed Growth Audit (no auth).

    Looks first in the in-memory jobs dict (warm cache), then falls back to
    Supabase `reports` table where _run_growth_audit persists completed
    audits when the user is authenticated.
    """
    # In-memory hit
    job = _growth_audit_jobs.get(job_id)
    if job and job.get("status") == "completed" and job.get("reports"):
        return {
            "product_name": job.get("product_name") or "Growth Audit",
            "url": job.get("url"),
            "reports": job["reports"],
            "site_data_summary": job.get("site_data_summary"),
            "shared_at": "now",
        }

    # Supabase fallback (audit was persisted on completion)
    try:
        from modules.supabase_client import get_supabase
        sb = get_supabase()
        if sb:
            # NOTE: the `reports` table uses `id` (not `job_id`) as PK —
            # save_report_to_db writes the audit's job_id into the `id`
            # column. The earlier query targeted a column that doesn't
            # exist, so the share endpoint silently 404'd for every
            # audit completed before the in-memory cache went away.
            result = sb.table("reports").select(
                "id,product_name,url,report,created_at,is_public,status"
            ).eq("id", job_id).limit(1).execute()
            rows = result.data or []
            if rows:
                row = rows[0]
                # Still-processing audits shouldn't render as 404s
                if row.get("status") and row["status"] != "completed":
                    return JSONResponse(
                        {"error": "Audit is still processing — try again in a moment."},
                        status_code=202,
                    )
                # Respect explicit opt-out (default for audits is is_public=true)
                if row.get("is_public") is False:
                    return JSONResponse(
                        {"error": "This audit is private."},
                        status_code=403,
                    )
                report_payload = row.get("report") or {}
                if isinstance(report_payload, str):
                    try:
                        report_payload = _json.loads(report_payload)
                    except Exception:
                        report_payload = {}
                reports = report_payload.get("reports") or {}
                if reports:
                    return {
                        "product_name": row.get("product_name") or "Growth Audit",
                        "url": row.get("url"),
                        "reports": reports,
                        "site_data_summary": report_payload.get("site_data_summary"),
                        "shared_at": row.get("created_at"),
                    }
    except Exception as e:
        log.error("Share fetch from Supabase failed: %s", e)

    return JSONResponse(
        {"error": "Audit not found or not yet completed."},
        status_code=404,
    )


@app.get("/share/audit/{job_id}")
async def share_audit_page(job_id: str):
    """Public, link-only share page. Serves the cream/Instrument-Serif themed
    static viewer which fetches /api/share/audit/{job_id} client-side.

    Server-side injects the per-audit OG image URL so Twitter / LinkedIn /
    Slack previews show a custom card with the product name instead of
    the generic growth-audit.png. Social-card crawlers don't execute JS,
    so this swap must happen here, not in the client.
    """
    from starlette.responses import HTMLResponse
    import re as _re_inj
    try:
        with open("static/share-audit.html", "r", encoding="utf-8") as f:
            html = f.read()
        og_url = f"https://www.anyrival.com/api/og/audit/{job_id}.png"
        # Swap both og:image and twitter:image content values
        html = _re_inj.sub(
            r'(<meta[^>]+(?:property="og:image"|name="twitter:image")[^>]+content=")[^"]*"',
            lambda m: m.group(1) + og_url + '"',
            html,
        )
        return HTMLResponse(content=html)
    except Exception as e:
        log.warning("share_audit_page template inject failed: %s", e)
        return FileResponse("static/share-audit.html")


# In-memory OG card cache. Cards rarely change once an audit completes,
# so we cap at 1024 entries (FIFO) — bigger LRU not worth the complexity.
_og_card_cache: dict[str, bytes] = {}
_OG_CACHE_MAX = 1024


@app.get("/api/og/audit/{job_id}.png")
async def og_card_audit(job_id: str):
    """Dynamic OG / Twitter share card for /share/audit/{job_id}.

    Renders 1200×630 PNG with the product name in Instrument Serif —
    so Twitter / LinkedIn / Slack previews show WHAT the audit is about
    instead of the generic homepage card. Cached in-memory.
    """
    from starlette.responses import Response

    if job_id in _og_card_cache:
        return Response(
            content=_og_card_cache[job_id],
            media_type="image/png",
            headers={"Cache-Control": "public, max-age=86400, immutable"},
        )

    # Pull product name + URL from the same data sources /api/share/audit uses.
    product_name = "your product"
    audit_url = "anyrival.com"
    score_band = None
    key_stats: list = []
    try:
        job = _growth_audit_jobs.get(job_id) or {}
        if job.get("reports"):
            product_name = job.get("product_name") or product_name
            audit_url = job.get("url") or audit_url
        else:
            from modules.supabase_client import get_supabase
            sb = get_supabase()
            if sb:
                rs = sb.table("reports").select(
                    "product_name,url,report"
                ).eq("id", job_id).limit(1).execute()
                rows = rs.data or []
                if rows:
                    product_name = rows[0].get("product_name") or product_name
                    audit_url = rows[0].get("url") or audit_url
    except Exception as e:
        log.warning("og_card_audit lookup failed for %s: %s", job_id, e)

    # Tasteful default stats line. We could pull real numbers from
    # site_data_summary but that's an extra DB hit and noisy — the static
    # tagline below works for most preview contexts.
    key_stats = ["10 data sources", "60-second teardown", "by Iris @ Gingiris"]

    try:
        from modules.og_card import render_audit_share_card
        png = render_audit_share_card(
            product_name=product_name,
            audit_url=audit_url,
            score_band=score_band,
            key_stats=key_stats,
        )
    except Exception as e:
        log.error("og_card render failed for %s: %s", job_id, e)
        # Fall back to the static homepage card so previews still render
        return FileResponse("static/assets/og/homepage.png")

    # FIFO eviction — drop oldest entry when full
    if len(_og_card_cache) >= _OG_CACHE_MAX:
        try:
            _og_card_cache.pop(next(iter(_og_card_cache)))
        except StopIteration:
            pass
    _og_card_cache[job_id] = png

    return Response(
        content=png,
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=86400, immutable"},
    )


# ─── 评分卡 + 竞品考古时间轴：已抽成独立模块，减少并行改 app.py 的冲突面 ──────
# 改这两个功能请去 modules/scorecard_routes.py / modules/timeline_routes.py。
from modules.scorecard_routes import register as _register_scorecard_routes
from modules.timeline_routes import register as _register_timeline_routes
_register_scorecard_routes(app, _require_credits, _extract_user)
_register_timeline_routes(app)


# ─── Growth Autopilot endpoints ────────────────────────────────────────────
# Phase 1 (today): CRUD on subscriptions + dashboard query. Cron worker and
# email digest land in Phase 2.

@app.get("/api/autopilot/subscriptions")
async def autopilot_list(request: Request):
    """List the current user's autopilot subscriptions."""
    user = await _extract_user(request)
    if not user:
        return JSONResponse({"error": _msg("Please sign in first", "请先登录"), "code": "AUTH_REQUIRED"}, status_code=401)
    from modules import autopilot
    return {"subscriptions": autopilot.list_user_subscriptions(user["id"])}


@app.post("/api/autopilot/subscriptions")
async def autopilot_subscribe(request: Request):
    """Create a new Growth Autopilot subscription for the authenticated user.

    Body: {"target_url": "...", "product_name": "...", "frequency": "weekly",
           "competitor_urls": ["..."]}
    """
    user = await _extract_user(request)
    if not user:
        return JSONResponse({"error": _msg("Please sign in first", "请先登录"), "code": "AUTH_REQUIRED"}, status_code=401)
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body"}, status_code=400)

    target_url = (body.get("target_url") or "").strip()
    if not target_url:
        return JSONResponse({"error": _msg("target_url is required", "缺少 target_url")}, status_code=400)

    from modules import autopilot
    try:
        row = autopilot.create_subscription(
            user_id=user["id"],
            target_url=target_url,
            product_name=body.get("product_name") or None,
            frequency=body.get("frequency") or "weekly",
            competitor_urls=body.get("competitor_urls") or [],
            lang=body.get("lang") or "en",
        )
        return {"subscription": row}
    except ValueError as e:
        return JSONResponse(
            {"error": str(e), "code": "TIER_LIMIT_OR_DUPLICATE"},
            status_code=402,
        )
    except Exception as e:
        log.error("autopilot subscribe failed: %s", e)
        return JSONResponse({"error": _msg("Server error. Please try again later.", "服务器错误，请稍后再试")}, status_code=500)


@app.patch("/api/autopilot/subscriptions/{sub_id}")
async def autopilot_update(sub_id: str, request: Request):
    """Update product_name / frequency / competitor_urls / status."""
    user = await _extract_user(request)
    if not user:
        return JSONResponse({"error": _msg("Please sign in first", "请先登录"), "code": "AUTH_REQUIRED"}, status_code=401)
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body"}, status_code=400)
    from modules import autopilot
    row = autopilot.update_subscription(user["id"], sub_id, body)
    if not row:
        return JSONResponse({"error": "Not found or no valid fields"}, status_code=404)
    return {"subscription": row}


@app.delete("/api/autopilot/subscriptions/{sub_id}")
async def autopilot_cancel(sub_id: str, request: Request):
    """Cancel (soft-delete) a subscription."""
    user = await _extract_user(request)
    if not user:
        return JSONResponse({"error": _msg("Please sign in first", "请先登录"), "code": "AUTH_REQUIRED"}, status_code=401)
    from modules import autopilot
    if autopilot.cancel_subscription(user["id"], sub_id):
        return {"ok": True}
    return JSONResponse({"error": "Not found"}, status_code=404)


@app.get("/api/autopilot/subscriptions/{sub_id}/dashboard")
async def autopilot_dashboard(sub_id: str, request: Request):
    """Return the progress timeline for one subscription: latest snapshot,
    latest diff, last 8 diffs as a trend strip."""
    user = await _extract_user(request)
    if not user:
        return JSONResponse({"error": _msg("Please sign in first", "请先登录"), "code": "AUTH_REQUIRED"}, status_code=401)

    from modules.supabase_client import get_supabase
    from modules import autopilot
    sb = get_supabase()
    if not sb:
        return JSONResponse({"error": "Supabase not configured"}, status_code=503)

    sub_rows = sb.table("autopilot_subscriptions").select("*").eq(
        "id", sub_id
    ).eq("user_id", user["id"]).execute()
    if not sub_rows.data:
        return JSONResponse({"error": "Not found"}, status_code=404)
    sub = sub_rows.data[0]

    snaps = autopilot.latest_two_snapshots(sub_id)
    last_diffs = sb.table("autopilot_diffs").select(
        "id,progress_score,resolved_findings,new_findings,persistent_findings,summary_md,created_at"
    ).eq("subscription_id", sub_id).order(
        "created_at", desc=True
    ).limit(8).execute()
    last_digests = sb.table("autopilot_digests").select(
        "id,resend_email_id,recipient,last_event,sent_at"
    ).eq("subscription_id", sub_id).order(
        "sent_at", desc=True
    ).limit(8).execute()

    return {
        "subscription":  sub,
        "latest_snapshot": snaps[0] if snaps else None,
        "diffs":         last_diffs.data or [],
        "digests":       last_digests.data or [],
    }


@app.get("/api/admin/api-balances")
async def admin_api_balances(request: Request):
    """Return live balance / health for every third-party API the app uses.

    Reuses AUTOPILOT_TICK_TOKEN (single admin token, no need for a separate
    secret). Header: X-Autopilot-Tick-Token.
    """
    expected = (os.environ.get("AUTOPILOT_TICK_TOKEN") or "").strip()
    if not expected:
        return JSONResponse({"error": "AUTOPILOT_TICK_TOKEN not configured"}, status_code=503)
    got = (request.headers.get("X-Autopilot-Tick-Token") or "").strip()
    if got != expected:
        return JSONResponse({"error": "forbidden"}, status_code=403)

    from modules.api_balances import check_all
    from datetime import datetime, timezone
    result = await check_all()
    result["checked_at"] = datetime.now(timezone.utc).isoformat()
    return result


@app.post("/api/admin/provider-alerts/check")
async def admin_provider_alerts_check(request: Request):
    """Run the protected provider-credit monitor.

    Header: X-Autopilot-Tick-Token. ``?dry_run=true`` validates the decision
    path without sending email or changing persistent alert state.
    """
    expected = (os.environ.get("AUTOPILOT_TICK_TOKEN") or "").strip()
    got = (request.headers.get("X-Autopilot-Tick-Token") or "").strip()
    if not expected:
        return JSONResponse({"error": "AUTOPILOT_TICK_TOKEN not configured"}, status_code=503)
    if got != expected:
        return JSONResponse({"error": "forbidden"}, status_code=403)
    dry_run = (request.query_params.get("dry_run") or "").lower() == "true"
    force = (request.query_params.get("force") or "").lower() == "true"
    from modules.provider_alerts import check_and_alert
    return await check_and_alert(force=force, dry_run=dry_run)


@app.get("/api/admin/recent-audits")
async def admin_recent_audits(request: Request):
    """Triage tool — list last N growth-audit rows with section presence/length
    so we can see which audits had a broken action_plan. Gated by
    AUTOPILOT_TICK_TOKEN.
    """
    expected = (os.environ.get("AUTOPILOT_TICK_TOKEN") or "").strip()
    if not expected:
        return JSONResponse({"error": "AUTOPILOT_TICK_TOKEN not configured"}, status_code=503)
    got = (request.headers.get("X-Autopilot-Tick-Token") or "").strip()
    if got != expected:
        return JSONResponse({"error": "forbidden"}, status_code=403)
    try:
        limit_q = int(request.query_params.get("limit") or 10)
    except Exception:
        limit_q = 10
    limit_q = max(1, min(limit_q, 50))
    from modules.supabase_client import get_supabase
    sb = get_supabase()
    if not sb:
        return JSONResponse({"error": "supabase not configured"}, status_code=503)
    rs = sb.table("reports").select(
        "id,product_name,url,status,created_at,report"
    ).like("id", "ga-%").order("created_at", desc=True).limit(limit_q).execute()
    rows = rs.data or []
    out = []
    for r in rows:
        rep = r.get("report") or {}
        if isinstance(rep, str):
            try:
                rep = _json.loads(rep)
            except Exception:
                rep = {}
        reports = (rep or {}).get("reports") or {}
        out.append({
            "id":            r.get("id"),
            "product_name":  r.get("product_name"),
            "url":           r.get("url"),
            "status":        r.get("status"),
            "created_at":    r.get("created_at"),
            "exec_len":      len((reports.get("executive_summary") or "")),
            "diag_len":      len((reports.get("diagnosis_report") or "")),
            "plan_len":      len((reports.get("action_plan") or "")),
            "lang":          (rep or {}).get("lang"),
            "sources":       (rep or {}).get("sources"),
        })
    return {"recent_audits": out}


@app.get("/api/admin/growth-audit-metrics")
async def admin_growth_audit_metrics(request: Request):
    """Observed Growth Audit latency from persisted reports.

    Timing lives in the report JSON so this works without a schema migration
    and lets us calculate the real average/P50/P95 once new runs complete.
    """
    expected = (os.environ.get("AUTOPILOT_TICK_TOKEN") or "").strip()
    if not expected:
        return JSONResponse({"error": "AUTOPILOT_TICK_TOKEN not configured"}, status_code=503)
    if (request.headers.get("X-Autopilot-Tick-Token") or "").strip() != expected:
        return JSONResponse({"error": "forbidden"}, status_code=403)
    try:
        limit_q = int(request.query_params.get("limit") or 100)
    except Exception:
        limit_q = 100
    limit_q = max(1, min(limit_q, 500))
    from modules.supabase_client import get_supabase
    sb = get_supabase()
    if not sb:
        return JSONResponse({"error": "supabase not configured"}, status_code=503)
    try:
        rows = (sb.table("reports").select("id,report").like("id", "ga-%")
                .eq("status", "completed").order("created_at", desc=True)
                .limit(limit_q).execute().data or [])
    except Exception as exc:
        # Supabase occasionally returns a transient upstream 5xx. Metrics
        # must fail closed without turning an admin observation into an app 500.
        log.warning("Growth audit metrics query failed: %s", exc)
        return JSONResponse({"error": "metrics temporarily unavailable"}, status_code=503)
    totals, stages, fallbacks = [], {}, 0
    for row in rows:
        report = row.get("report") or {}
        if isinstance(report, str):
            try:
                report = _json.loads(report)
            except Exception:
                continue
        timing = report.get("timing") or {}
        total = timing.get("total_seconds")
        if isinstance(total, (int, float)) and total >= 0:
            totals.append(float(total))
        for stage, seconds in (timing.get("stages") or {}).items():
            if isinstance(seconds, (int, float)) and seconds >= 0:
                stages.setdefault(stage, []).append(float(seconds))
        if (report.get("source") or report.get("sources") or {}).get("plan") == "deterministic fallback":
            fallbacks += 1
    totals.sort()
    def _percentile(p: float):
        if not totals:
            return None
        return round(totals[min(len(totals) - 1, int((len(totals) - 1) * p))], 3)
    return {
        "sample_size": len(totals),
        "completed_reports_scanned": len(rows),
        "average_seconds": round(sum(totals) / len(totals), 3) if totals else None,
        "p50_seconds": _percentile(0.50),
        "p95_seconds": _percentile(0.95),
        "fallback_plan_count": fallbacks,
        "stage_average_seconds": {
            stage: round(sum(values) / len(values), 3)
            for stage, values in stages.items() if values
        },
    }


async def _list_auth_users(strict: bool = False) -> list[dict]:
    """Every auth account as {id, email, created_at} (ISO string).

    strict: return [] instead of a partial list when the full REST read fails.
    """
    users = []
    try:
        import httpx as _httpx
        _sb_url = os.environ.get("SUPABASE_URL", "").rstrip("/")
        _sb_key = (os.environ.get("SUPABASE_SERVICE_KEY")
                   or os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
                   or "").strip()
        if strict and not (_sb_url and _sb_key):
            return []
        if _sb_url and _sb_key:
            _hdrs = {"apikey": _sb_key, "Authorization": f"Bearer {_sb_key}"}
            async with _httpx.AsyncClient(timeout=20) as _c:
                # per_page=1000 covers current scale; paginate just in case
                for _page in range(1, 6):  # up to 5000 users
                    _r = await _c.get(
                        f"{_sb_url}/auth/v1/admin/users",
                        params={"per_page": 1000, "page": _page},
                        headers=_hdrs,
                    )
                    if _r.status_code != 200:
                        log.warning("auth list_users HTTP %s on page %s: %s",
                                    _r.status_code, _page, _r.text[:200])
                        if strict:
                            return []
                        break
                    _batch = (_r.json() or {}).get("users") or []
                    if not _batch:
                        break
                    for u in _batch:
                        users.append({
                            "id": u.get("id"),
                            "email": u.get("email"),
                            "created_at": u.get("created_at"),
                        })
                    if len(_batch) < 1000:
                        break
    except Exception as e:
        log.warning("user-metrics list_users via REST failed: %s — falling back to supabase-py", e)
        if strict:
            return []
        from modules.supabase_client import get_auth_supabase
        for u in (get_auth_supabase().auth.admin.list_users() or []):
            users.append({
                "id": u.id,
                "email": u.email,
                "created_at": getattr(u, "created_at", None),
            })
    # created_at may be datetime obj — normalize to iso
    for u in users:
        if u["created_at"] and not isinstance(u["created_at"], str):
            try:
                u["created_at"] = u["created_at"].isoformat()
            except Exception:
                u["created_at"] = str(u["created_at"])
    return users


_widget_stats_cache: dict = {}


@app.get("/api/admin/widget-stats")
async def admin_widget_stats(request: Request):
    """Signup and paying-user counts for the owner's menu-bar widget.

    Uses its own read-only token (STATS_WIDGET_TOKEN, sent as a Bearer token) so
    the desktop never holds the admin token. Cached for a minute.
    """
    import hmac
    expected = (os.environ.get("STATS_WIDGET_TOKEN") or "").strip()
    if not expected:
        return JSONResponse({"error": "STATS_WIDGET_TOKEN not configured"}, status_code=503)
    got = (request.headers.get("Authorization") or "").removeprefix("Bearer ").strip()
    if not hmac.compare_digest(got.encode(), expected.encode()):
        return JSONResponse({"error": "forbidden"}, status_code=403)
    cached = _widget_stats_cache.get("value")
    if cached and time.time() - _widget_stats_cache["at"] < 60:
        return cached

    from modules import widget_stats
    from modules.insforge_client import list_credit_events
    from modules.supabase_client import get_supabase
    sb = get_supabase()
    purchases = await list_credit_events(widget_stats.PURCHASE_REASONS)
    users = await _list_auth_users(strict=True) if sb and purchases is not None else []
    if not users:
        return JSONResponse({"error": "data source unavailable"}, status_code=503)
    plans = sb.table("profiles").select("id,plan_type").neq("plan_type", "free").execute().data or []
    value = widget_stats.summarize(users, {p["id"]: p.get("plan_type") for p in plans}, purchases)
    _widget_stats_cache.update(value=value, at=time.time())
    return value


@app.get("/api/admin/user-metrics")
async def admin_user_metrics(request: Request):
    """Live weekly user metrics — registrations, activation, paid conversion.

    Same logic as scripts/user_metrics.py but served as JSON over HTTP so
    we don't need to ship SUPABASE_SERVICE_KEY around to anyone running
    the script locally. Gated by AUTOPILOT_TICK_TOKEN.
    """
    expected = (os.environ.get("AUTOPILOT_TICK_TOKEN") or "").strip()
    if not expected:
        return JSONResponse({"error": "AUTOPILOT_TICK_TOKEN not configured"}, status_code=503)
    got = (request.headers.get("X-Autopilot-Tick-Token") or "").strip()
    if got != expected:
        return JSONResponse({"error": "forbidden"}, status_code=403)

    from datetime import datetime, timedelta, timezone
    from collections import Counter
    from modules.supabase_client import get_supabase
    sb = get_supabase()
    if not sb:
        return JSONResponse({"error": "Supabase not configured"}, status_code=503)

    IRIS_EMAILS = {
        "iris103195@gmail.com",
        "gingiris1031@gmail.com",
        "iris.wei@gingiris.com",
    }
    now = datetime.now(timezone.utc)
    week_ago = now - timedelta(days=7)

    def _parse(s):
        if not s:
            return None
        try:
            return datetime.fromisoformat(s.replace("Z", "+00:00"))
        except Exception:
            return None

    # Pull users via direct REST (Iris 2026-06-19: supabase-py's
    # list_users() defaulted to 50 per page and only fetched the first
    # page → report showed 50 when reality is 100+). The /auth/v1/admin
    # endpoint accepts per_page=1000 in one shot, matching what
    # scripts/user_metrics.py does locally.
    users = await _list_auth_users()

    profiles_resp = sb.table("profiles").select(
        "id,email,plan_type,credits_balance,credits_used,created_at"
    ).execute()
    profiles = {p["id"]: p for p in (profiles_resp.data or [])}

    reports_resp = sb.table("reports").select(
        "id,user_id,url,product_name,created_at"
    ).limit(2000).execute()
    reports = reports_resp.data or []

    external = [u for u in users if (u.get("email") or "").lower() not in IRIS_EMAILS]
    total = len(external)

    rpu = Counter()
    last_per_user = {}
    for r in reports:
        uid = r.get("user_id")
        if not uid:
            continue
        rpu[uid] += 1
        ts = _parse(r.get("created_at", ""))
        if ts and (uid not in last_per_user or ts > last_per_user[uid]):
            last_per_user[uid] = ts

    activated = [u for u in external if rpu.get(u["id"], 0) > 0]
    active_this_week = [
        u for u in external
        if last_per_user.get(u["id"]) and last_per_user[u["id"]] >= week_ago
    ]
    paid = [u for u in external
            if profiles.get(u["id"], {}).get("plan_type") in ("pro", "team", "autopilot", "autopilot_team")]
    new_this_week = [u for u in external
                     if _parse(u.get("created_at") or "") and _parse(u["created_at"]) >= week_ago]
    external_reports = [
        r for r in reports
        if r.get("user_id")
        and (profiles.get(r["user_id"], {}).get("email", "")).lower() not in IRIS_EMAILS
    ]
    reports_this_week = [
        r for r in external_reports
        if _parse(r.get("created_at") or "") and _parse(r["created_at"]) >= week_ago
    ]
    url_counter = Counter(
        (r.get("url") or "")[:60] for r in external_reports if r.get("url")
    )

    act_pct = round(100 * len(activated) / total, 1) if total else 0
    paid_pct = round(100 * len(paid) / total, 1) if total else 0
    act_to_paid_pct = round(100 * len(paid) / max(len(activated), 1), 1)

    return {
        "checked_at": now.isoformat(),
        "window_days": 7,
        "totals": {
            "external_users":     total,
            "activated_users":    len(activated),
            "activation_pct":     act_pct,
            "active_this_week":   len(active_this_week),
            "paid_users":         len(paid),
            "paid_pct":           paid_pct,
            "activated_to_paid_pct": act_to_paid_pct,
            "external_reports":   len(external_reports),
            "reports_this_week":  len(reports_this_week),
            "new_signups_this_week": len(new_this_week),
        },
        "new_this_week": [
            {
                "email":      u.get("email"),
                "created_at": (u.get("created_at") or "")[:10],
                "reports":    rpu.get(u["id"], 0),
            } for u in new_this_week
        ],
        "active_this_week": [
            {
                "email":       u.get("email"),
                "last_report": last_per_user[u["id"]].strftime("%Y-%m-%d"),
                "total_reports": rpu[u["id"]],
            } for u in active_this_week
        ],
        "top_5_urls": [
            {"url": url, "count": n} for url, n in url_counter.most_common(5)
        ],
        "paid_users": [
            {
                "email": u.get("email"),
                "plan":  profiles.get(u["id"], {}).get("plan_type"),
            } for u in paid
        ],
    }


_background_ticks: set = set()


@app.post("/api/admin/autopilot/tick")
async def autopilot_tick(request: Request):
    """Cron entry point — runs the autopilot worker for due subscriptions.

    Authed with a static bearer token (env AUTOPILOT_TICK_TOKEN). NOT a
    user-facing endpoint. The GitHub Action workflow calls this hourly.
    """
    expected = (os.environ.get("AUTOPILOT_TICK_TOKEN") or "").strip()
    if not expected:
        return JSONResponse({"error": "AUTOPILOT_TICK_TOKEN not configured"}, status_code=503)
    got = (request.headers.get("X-Autopilot-Tick-Token") or "").strip()
    if got != expected:
        return JSONResponse({"error": "forbidden"}, status_code=403)

    try:
        limit = int(request.query_params.get("limit") or 10)
    except ValueError:
        limit = 10
    limit = max(1, min(limit, 50))

    from modules.autopilot_worker import tick_due
    from modules.provider_alerts import check_and_alert
    provider_health = await check_and_alert()
    # Each subscription is a ~10 minute v2 audit: run them after the response, not inside the cron request.
    task = asyncio.create_task(tick_due(limit=limit, persist=_persist_report_v2))
    _background_ticks.add(task)
    task.add_done_callback(_background_ticks.discard)
    return {"started": True, "limit": limit, "provider_health": provider_health}






async def _refund_job_charge(job: dict | None, reason: str) -> None:
    if not job or not job.get("credit_charge"):
        return
    from modules import credit_service
    await credit_service.refund(job["credit_charge"], reason=reason)








REPORTS_DIR = os.path.join(os.path.dirname(__file__), "reports")
os.makedirs(REPORTS_DIR, exist_ok=True)


def _persist_report(job_id: str, job: dict):
    """Save completed report to disk (JSON) and async-sync to Supabase."""
    # 1. 本地 JSON（保持原有行为）
    try:
        data = {
            "job_id": job_id,
            "product_name": job.get("product_name", ""),
            "url": job.get("url", ""),
            "report": job.get("report"),
            "markdown": job.get("markdown"),
        }
        path = os.path.join(REPORTS_DIR, f"{job_id}.json")
        with open(path, "w", encoding="utf-8") as f:
            _json.dump(data, f, ensure_ascii=False, default=str)
    except Exception:
        pass

    # 2. 同步写入 Supabase reports 表（异步，不阻塞返回）
    report = job.get("report")
    if report:
        user_id = job.get("user_id")
        # Free 套餐强制 is_public=True；Pro/Business 默认也先 public（Stripe 接好后再开关）
        asyncio.create_task(save_report_to_db(
            job_id=job_id,
            user_id=user_id,
            url=job.get("url", ""),
            product_name=job.get("product_name", ""),
            report=report,
            markdown=job.get("markdown", ""),
            is_public=True,
        ))


@app.get("/api/billing/subscription")
async def billing_subscription(request: Request):
    """Renewal date and pending cancellation of the signed-in user's Clink subscription."""
    if (degraded := _service_degraded_response()):
        return degraded
    user = await _extract_user(request)
    if not user:
        return JSONResponse({"error": "AUTH_REQUIRED"}, status_code=401)
    from modules.clink_payment import get_subscription, latest_subscription_id
    sid = await latest_subscription_id(user["id"])
    if not sid:
        return {"subscription": None}
    sub = await get_subscription(sid)
    return {"subscription": None if sub.get("error") else sub}


@app.post("/api/billing/cancel")
async def billing_cancel(request: Request):
    """Cancel at the end of the paid period. Access continues until then; the current period is not refunded."""
    if (degraded := _service_degraded_response()):
        return degraded
    user = await _extract_user(request)
    if not user:
        return JSONResponse({"error": "AUTH_REQUIRED"}, status_code=401)
    try:
        body = await request.json()
    except Exception:
        body = {}
    from modules.clink_payment import cancel_subscription, latest_subscription_id
    sid = await latest_subscription_id(user["id"])
    if not sid:
        return JSONResponse({"error": "No subscription on file. Email iris.wei@gingiris.com and we will cancel it the same day.",
                             "code": "NO_SUBSCRIPTION"}, status_code=404)
    sub = await cancel_subscription(sid, str((body or {}).get("reason") or "other_reasons"))
    if sub.get("error"):
        return JSONResponse({"error": "Cancellation failed. Email iris.wei@gingiris.com and we will cancel it the same day.",
                             "code": "CANCEL_FAILED"}, status_code=502)
    from modules.posthog_track import track_server_event
    track_server_event(user["id"], "subscription_cancel_requested", {"provider": "clink", "at_period_end": True})
    return {"subscription": sub}


@app.get("/api/me")
async def get_me(request: Request):
    """返回当前登录用户的 profile（积分余额、套餐类型等）。未登录返回 401。"""
    if (degraded := _service_degraded_response()):
        return degraded
    user = await _extract_user(request)
    if not user:
        return JSONResponse({"error": _msg("Please sign in first", "未登录"), "code": "AUTH_REQUIRED"}, status_code=401)
    profile = await get_user_profile(user["id"])
    if not profile:
        # profile 不存在（极少数情况，触发器可能延迟）
        return JSONResponse({
            "id": user["id"],
            "email": user["email"],
            "plan_type": "free",
            "credits_balance": 0,
        })

    # ── Free-tier cutover (2026-05-18): new free users get 2 instead of 3
    # The Supabase trigger still defaults to 3 for now. Until that's updated
    # at the DB level, we silently downgrade brand-new free users here on
    # first /api/me hit. Grandfathered for users created BEFORE the cutover.
    try:
        from modules.clink_payment import plan_credits
        from modules.polar_payment import FREE_TIER_CUTOVER_ISO
        from modules.supabase_client import normalize_new_free_tier_credits
        if (
            profile.get("plan_type") == "free"
            and profile.get("credits_monthly_quota") == 3
            and profile.get("credits_used", 0) == 0  # don't downgrade users mid-month
            and profile.get("created_at", "") > FREE_TIER_CUTOVER_ISO
        ):
            if normalize_new_free_tier_credits(user["id"]):
                new_quota = plan_credits("free")
                profile["credits_balance"] = new_quota
                profile["credits_monthly_quota"] = new_quota
    except Exception as e:
        import logging as _log
        _log.getLogger(__name__).debug("free-tier auto-downgrade skipped: %s", e)

    _track_signup(user["id"], user.get("email"), profile.get("created_at"))
    return profile


def _track_signup(user_id: str, email: str | None, created_at: str | None) -> None:
    """Server-side signup for every provider (Google included), once per account.

    Fires on the first /api/me within a day of account creation. The event time
    is the account's creation time, so repeats from other machines dedupe.
    """
    if not created_at:
        return
    from datetime import datetime, timedelta, timezone
    try:
        created = datetime.fromisoformat(str(created_at).replace("Z", "+00:00"))
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) - created > timedelta(days=1):
            return
        from modules.posthog_track import track_server_event
        track_server_event(user_id, "signup_completed", {}, event_id=f"signup:{user_id}",
                           email=email or None, timestamp=created)
    except Exception:
        pass


# ─── Referral-source survey (acquisition attribution) ──────────────────────
# All users hit a one-question modal on first authenticated page hit. The
# modal blocks until they answer. We need this because we have no other
# signal for "where did this user come from" — utm params are flaky and
# direct-paste from Twitter/LinkedIn lose them entirely.

_REFERRAL_SOURCES_ALLOWED = {
    "twitter", "linkedin", "google_search", "geo", "referral", "other",
}


@app.post("/api/partners/apply")
async def partner_apply(request: Request):
    """Public partner-program application; reviewed by hand."""
    from modules import partner_program
    ip = (request.headers.get("x-forwarded-for") or (request.client.host if request.client else "") or "").split(",")[0].strip()
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "INVALID_BODY"}, status_code=400)
    if isinstance(body, dict) and body.get("company_url"):
        return {"ok": True}
    app_row, err = partner_program.validate(body)
    if err:
        return JSONResponse({"error": err}, status_code=400)
    if partner_program.rate_limited(ip):
        return JSONResponse({"error": "RATE_LIMITED"}, status_code=429)
    if not await partner_program.submit(app_row):
        return JSONResponse({"error": "UNAVAILABLE"}, status_code=503)
    return {"ok": True}


@app.post("/api/profile/referral")
async def submit_referral_source(request: Request):
    """Record where the user heard about AnyRival.

    Body: {"source": "twitter" | "linkedin" | "google_search" | "geo" |
                     "referral" | "other",
           "other":  "optional free text — required when source='other'"}
    Idempotent: re-submitting overwrites silently. We don't gate that
    because someone might mis-tap; they should be able to fix it via
    UI later if we add an /account page.
    """
    user = await _extract_user(request)
    if not user:
        return JSONResponse({"error": _msg("Please sign in first", "请先登录"), "code": "AUTH_REQUIRED"}, status_code=401)
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body"}, status_code=400)

    source = (body.get("source") or "").strip().lower()
    other = (body.get("other") or "").strip()[:200] or None

    if source not in _REFERRAL_SOURCES_ALLOWED:
        return JSONResponse({
            "error": _msg("Invalid source value", "source 取值非法"),
            "allowed": sorted(_REFERRAL_SOURCES_ALLOWED),
        }, status_code=400)

    # source='other' requires free-text — otherwise drop the data entirely.
    if source == "other" and not other:
        return JSONResponse({
            "error": _msg("Please describe the source when choosing 'Other'", "选 'Other' 时请填写来源描述"),
        }, status_code=400)

    from modules.supabase_client import get_supabase
    sb = get_supabase()
    if not sb:
        return JSONResponse({"error": _msg("Supabase is not configured", "Supabase 未配置")}, status_code=503)

    from datetime import datetime, timezone
    try:
        sb.table("profiles").update({
            "referral_source": source,
            "referral_other":  other,
            "referral_at":     datetime.now(timezone.utc).isoformat(),
        }).eq("id", user["id"]).execute()
    except Exception as e:
        log.error("Failed to save referral_source for %s: %s", user["id"], e)
        return JSONResponse({"error": _msg("Save failed. Please retry.", "保存失败，请重试")}, status_code=500)

    return {"ok": True, "source": source}


# ─── First-touch attribution (objective acquisition capture) ───────────────
# Complements the self-report survey above. The browser (attribution.js) locks
# utm_* + referrer + landing path on the very first pageview; auth.js POSTs it
# here once the user is authenticated. Write-once: we only fill columns that
# are still NULL, so the channel that ORIGINALLY acquired the user is never
# overwritten by a later visit / second device.

_ATTR_FIELDS = (
    "utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term",
)


@app.post("/api/profile/attribution")
async def submit_first_touch_attribution(request: Request):
    """Record the user's first-touch acquisition attribution.

    Body (all optional): {
        "utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term",
        "referrer", "landing_path", "ts"
    }
    Write-once — only fills profiles columns that are currently NULL.
    Returns {"ok": True, "written": bool}.
    """
    user = await _extract_user(request)
    if not user:
        return JSONResponse({"error": _msg("Please sign in first", "请先登录"), "code": "AUTH_REQUIRED"}, status_code=401)
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body"}, status_code=400)

    def _clip(v, n):
        return (str(v).strip()[:n]) or None if v else None

    payload = {f"first_{k}": _clip(body.get(k), 200) for k in _ATTR_FIELDS}
    payload["first_referrer"] = _clip(body.get("referrer"), 500)
    payload["first_landing_path"] = _clip(body.get("landing_path"), 300)

    # Nothing meaningful to record (e.g. localStorage was empty) → no-op.
    if not any(payload.values()):
        return {"ok": True, "written": False}

    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    # Keep the browser's first-visit time (partner commissions use a 60-day window);
    # fall back to now when it is missing, malformed or implausible.
    try:
        first_seen = datetime.fromisoformat(str(body.get("ts")).replace("Z", "+00:00"))
        if first_seen.tzinfo is None or not (now - timedelta(days=730) <= first_seen <= now + timedelta(minutes=5)):
            raise ValueError
    except (TypeError, ValueError):
        first_seen = now
    payload["first_touch_at"] = min(first_seen, now).isoformat()

    from modules.supabase_client import get_supabase
    sb = get_supabase()
    if not sb:
        return JSONResponse({"error": _msg("Supabase is not configured", "Supabase 未配置")}, status_code=503)

    try:
        # Write-once: filter on first_touch_at IS NULL so a row that already
        # has attribution is left untouched (matches zero rows → no-op).
        res = (
            sb.table("profiles")
            .update(payload)
            .eq("id", user["id"])
            .is_("first_touch_at", "null")
            .execute()
        )
        written = bool(getattr(res, "data", None))
    except Exception as e:
        log.error("Failed to save first-touch attribution for %s: %s", user["id"], e)
        return JSONResponse({"error": _msg("Save failed", "保存失败")}, status_code=500)

    return {"ok": True, "written": written}


@app.post("/api/redeem")
async def redeem_promo_code(request: Request):
    """Redeem a promo code for bonus credits.

    Body: {"code": "GINGIRIS20"}
    Returns: {"ok": True, "credits_added": 20, "new_balance": 22}
    Errors: 401 AUTH_REQUIRED | 400 INVALID_CODE | 409 ALREADY_REDEEMED | 503 DB unavailable
    """
    user = await _extract_user(request)
    if not user:
        return JSONResponse({"error": _msg("Please sign in first", "请先登录"), "code": "AUTH_REQUIRED"}, status_code=401)

    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body"}, status_code=400)

    code = (body.get("code") or "").strip().upper()
    if not code:
        return JSONResponse({"error": _msg("Please enter a code", "请输入兑换码"), "code": "MISSING_CODE"}, status_code=400)

    from modules.supabase_client import get_supabase
    sb = get_supabase()
    if not sb:
        return JSONResponse({"error": "Service unavailable"}, status_code=503)

    # 1. Look up the promo code
    try:
        promo_result = sb.table("promo_codes").select(
            "code, credits_reward, max_uses, used_count, active"
        ).eq("code", code).eq("active", True).execute()
    except Exception as e:
        log.error("promo_codes lookup failed code=%s: %s", code, e)
        return JSONResponse({"error": _msg("Service temporarily unavailable. Please retry shortly.", "服务暂时不可用，请稍后重试")}, status_code=503)

    if not promo_result.data:
        return JSONResponse({"error": _msg("Invalid code", "无效的兑换码"), "code": "INVALID_CODE"}, status_code=400)

    promo = promo_result.data[0]

    # 2. Check max_uses
    if promo["max_uses"] is not None and promo["used_count"] >= promo["max_uses"]:
        return JSONResponse({"error": _msg("This code has reached its usage limit", "该兑换码已达到使用上限"), "code": "CODE_EXHAUSTED"}, status_code=400)

    # 3. Check if user already redeemed this code
    try:
        redemption_check = sb.table("promo_redemptions").select("id").eq(
            "user_id", user["id"]
        ).eq("code", code).execute()
    except Exception as e:
        log.error("promo_redemptions check failed user=%s code=%s: %s", user["id"], code, e)
        return JSONResponse({"error": _msg("Service temporarily unavailable. Please retry shortly.", "服务暂时不可用，请稍后重试")}, status_code=503)

    if redemption_check.data:
        return JSONResponse({"error": _msg("You have already used this code", "你已经使用过这个兑换码了"), "code": "ALREADY_REDEEMED"}, status_code=409)

    credits_to_add = promo["credits_reward"]

    # 4. Add credits to user profile
    try:
        profile_result = sb.table("profiles").select(
            "credits_balance"
        ).eq("id", user["id"]).single().execute()
        current_balance = profile_result.data["credits_balance"]
        new_balance = current_balance + credits_to_add

        sb.table("profiles").update({
            "credits_balance": new_balance
        }).eq("id", user["id"]).execute()
    except Exception as e:
        log.error("Failed to add credits user=%s code=%s: %s", user["id"], code, e)
        return JSONResponse({"error": _msg("Credit update failed. Please retry.", "积分更新失败，请重试")}, status_code=500)

    # 5. Record redemption + increment used_count
    try:
        sb.table("promo_redemptions").insert({
            "user_id": user["id"],
            "code": code,
        }).execute()
        sb.table("promo_codes").update({
            "used_count": promo["used_count"] + 1
        }).eq("code", code).execute()
    except Exception as e:
        # Non-fatal: credits already added, just log
        log.error("Failed to record promo redemption user=%s code=%s: %s", user["id"], code, e)

    # Mirror the approved bonus with an idempotent, non-PII audit event.
    # The Supabase balance update above remains authoritative during migration.
    try:
        from modules.insforge_client import record_account_credit_event
        profile = await get_user_profile(user["id"])
        if profile and not await record_account_credit_event(
            profile,
            int(credits_to_add),
            "promo_credit_grant",
            source_event_id=f"promo:{user['id']}:{code}",
            metadata={"promo_code": code},
        ):
            log.warning("Promo credit mirrored without an InsForge ledger row user=%s", user["id"])
    except Exception as mirror_error:
        log.warning("Promo credit ledger mirror failed user=%s: %s", user["id"], mirror_error)

    log.info("Promo code redeemed: user=%s code=%s credits_added=%d", user["id"], code, credits_to_add)
    return {"ok": True, "credits_added": credits_to_add, "new_balance": new_balance}


@app.get("/api/status/{job_id}")
async def get_status(job_id: str, request: Request):
    job = jobs.get(job_id)
    if not job:
        # Dual-machine split-brain: the job may live on the sibling machine.
        replay = _fly_replay_if_foreign(request)
        if replay is not None:
            return replay
        return JSONResponse({"error": "Job not found"}, status_code=404)
    resp = {
        "status": job["status"],
        "progress": job["progress"],
        "product_name": job["product_name"],
        "mode": job.get("mode", "url"),
    }
    # Progressive delivery: include partial results for completed modules
    # so the frontend can render sections as they arrive
    if job.get("results"):
        partial = {}
        for key, prog_key in [
            ("website", "website"), ("social", "social"), ("traffic", "traffic"),
            ("producthunt", "producthunt"), ("pricing", "pricing"),
            ("github_oss", "github_oss"), ("pr_news", "pr_news"),
            ("funding", "funding"),
        ]:
            if job["progress"].get(prog_key or key) == "done" and key in job["results"]:
                partial[key] = job["results"][key]
        if partial:
            resp["partial_results"] = partial
    return resp


@app.get("/api/report/{job_id}")
async def get_report(job_id: str, request: Request):
    # 1. Memory
    job = jobs.get(job_id)
    if job and job.get("report"):
        return job["report"]
    # 2. Persistent storage. Keep the blocking compatibility bridge off the
    # event loop; it reads disk → InsForge → legacy Supabase in that order.
    report = await asyncio.to_thread(_load_persisted_report, job_id)
    if report:
        return report
    if job and not job.get("report"):
        return JSONResponse({"error": "Report not ready", "status": job["status"]}, status_code=202)
    # 3. Dual-machine split-brain: an in-flight job may live on the sibling.
    replay = _fly_replay_if_foreign(request)
    if replay is not None:
        return replay
    return JSONResponse({"error": "Job not found"}, status_code=404)


# ─── Public reports gallery (Iris 2026-07-07: SEO/GEO play — surface all
# public customer reports at /reports/ with product categories) ────────────

_CATEGORY_RULES = [
    # (category, keyword regex over "product_name url") — first match wins.
    ("Crypto / Web3", r"crypto|web3|defi|blockchain|token|coin|nft|dao|wallet|exchange|trading|hyperliquid|solana|onchain|\.finance"),
    ("AI / Agents",   r"\bai\b|agent|gpt|llm|copilot|assistant|\.ai\b|neural|genai|chatbot"),
    ("Dev Tools",     r"\bdev\b|\bapi\b|sdk|cli|database|deploy|hosting|code|git|terminal|\.dev\b|framework|infra"),
    ("Design / Creative", r"design|creative|video|image|photo|音乐|music|art|render|canva|figma"),
    ("E-commerce",    r"shop|commerce|store|retail|merch|dropship"),
    ("Marketing / SEO", r"seo|marketing|growth|analytics|ads|campaign|content"),
    ("Productivity",  r"note|task|calendar|productivity|workspace|docs|wiki|crm|meeting"),
]
_public_reports_cache = {"ts": 0.0, "data": None}
_PUBLIC_REPORTS_CACHE_KEY = "public-report-gallery-v1"
_PUBLIC_REPORTS_CACHE_TTL = 300


def _categorize_report(name: str, url: str) -> str:
    import re as _re2
    hay = f"{name} {url}".lower()
    for cat, pat in _CATEGORY_RULES:
        if _re2.search(pat, hay):
            return cat
    return "SaaS / Other"


_GALLERY_LIMIT = 60


async def _public_reports_data():
    """Shared data source for the gallery API, the SSR gallery pages, and the
    dynamic sitemap. Returns the cached list of public report dicts.

    Deduped by domain (latest wins), partial audits excluded, 5-min cache.

    InsForge is the source of truth for the read. Its internal cache keeps the
    same small, safe gallery projection warm across both Fly machines; the
    process cache remains a zero-latency first hop for bursts on one machine.
    """
    if _public_reports_cache["data"] is not None and \
       time.time() - _public_reports_cache["ts"] < _PUBLIC_REPORTS_CACHE_TTL:
        return _public_reports_cache["data"]["reports"]
    try:
        from modules.insforge_client import (
            get_internal_cache,
            get_public_report_gallery_rows,
            set_internal_cache,
        )
        cached = await get_internal_cache(_PUBLIC_REPORTS_CACHE_KEY)
        if cached and isinstance(cached.get("reports"), list):
            _public_reports_cache["ts"] = time.time()
            _public_reports_cache["data"] = cached
            return cached["reports"]
        rows = await get_public_report_gallery_rows()
    except Exception as e:
        log.warning("public-reports query failed: %s", e)
        return []

    out, seen_domains = [], set()
    for r in rows:
        # Skip partial (still-generating / deploy-orphaned) audits
        if r.get("is_partial"):
            continue
        url = (r.get("url") or "").strip()
        if not url or url == "—":
            continue  # text/PDF analyses have no URL — skip in the gallery
        domain = urlparse(url if url.startswith("http") else f"https://{url}").netloc \
            .lower().replace("www.", "")
        if not domain or domain in seen_domains:
            continue
        seen_domains.add(domain)
        name = (r.get("product_name") or domain.split(".")[0].capitalize()).strip()
        out.append({
            "id": r["id"],
            "product_name": name[:60],
            "domain": domain,
            "kind": "growth-audit" if str(r["id"]).startswith("ga-") else "analysis",
            "category": _categorize_report(name, url),
            "created_at": (r.get("created_at") or "")[:10],
        })
    payload = {"reports": out}
    _public_reports_cache["ts"] = time.time()
    _public_reports_cache["data"] = payload
    try:
        await set_internal_cache(
            _PUBLIC_REPORTS_CACHE_KEY, payload, _PUBLIC_REPORTS_CACHE_TTL
        )
    except Exception:
        # The gallery itself stays available if an optional cache write fails.
        pass
    return out


@app.get("/api/public-reports")
async def public_reports(lang: str = "en"):
    """Reports for the /reports/ gallery: current-engine reports only (modules/featured_reports.py)."""
    from modules.featured_reports import gallery_items
    return {"reports": gallery_items(lang == "zh")}


@app.post("/api/report/{job_id}/translate")
async def translate_report(job_id: str, request: Request):
    """One-click report language toggle (Iris 2026-07-07 feature).

    Body: {"target": "zh" | "en"}
    Translates the AI-generated markdown of a completed report into the
    target language via LLM, caches the result under report._translations
    and persists it — so each report translates at most once per language;
    later toggles return instantly from cache.

    Handles both report shapes:
    - growth-audit (ga-*): report["reports"] = {executive_summary,
      diagnosis_report, action_plan}
    - competitor analysis: report["sections"]["ai_insights"]["content"]
    """
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body"}, status_code=400)
    target = (body.get("target") or "").strip().lower()
    if target not in ("en", "zh"):
        return JSONResponse({"error": "target must be 'en' or 'zh'"}, status_code=400)

    # ── Load the report (memory → disk → Supabase, same order as get_report) ──
    report = None
    job = jobs.get(job_id)
    if job and job.get("report"):
        report = job["report"]
    ga_job = _growth_audit_jobs.get(job_id)
    if report is None and ga_job and ga_job.get("reports"):
        # growth-audit in-memory shape: promote to the persisted result shape
        report = {"reports": ga_job["reports"], "url": ga_job.get("url"),
                  "product_name": ga_job.get("product_name")}
    if report is None:
        path = os.path.join(REPORTS_DIR, f"{job_id}.json")
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    report = _json.load(f).get("report")
            except Exception:
                pass
    if report is None:
        try:
            from modules.supabase_client import get_supabase
            sb = get_supabase()
            if sb:
                result = sb.table("reports").select("report").eq("id", job_id).limit(1).execute()
                if result.data and result.data[0].get("report"):
                    report = result.data[0]["report"]
        except Exception:
            pass
    if report is None:
        replay = _fly_replay_if_foreign(request)
        if replay is not None:
            return replay
        return JSONResponse({"error": "Report not found"}, status_code=404)

    # ── Cache hit? ──
    cached = (report.get("_translations") or {}).get(target)
    if cached:
        return {"target": target, "docs": cached, "cached": True}

    return JSONResponse({"error": _msg("This older report has no translation. New reports can switch language.",
                                       "这份旧报告没有译文，新版报告可以一键切换语言。"),
                         "code": "TRANSLATION_UNAVAILABLE"}, status_code=404)


@app.get("/api/export/{job_id}")
async def export_markdown(job_id: str):
    job = jobs.get(job_id)
    markdown = None
    report = None
    product_name = "report"
    if job:
        markdown = job.get("markdown")
        report = job.get("report")
        product_name = job.get("product_name", "report")
    if not report and not markdown:
        path = os.path.join(REPORTS_DIR, f"{job_id}.json")
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                data = _json.load(f)
            markdown = data.get("markdown")
            report = data.get("report")
            product_name = data.get("product_name", "report")
    # Supabase fallback — survives Fly.io restarts where memory/disk are lost
    if not report and not markdown:
        try:
            from modules.supabase_client import get_supabase
            sb = get_supabase()
            if sb:
                result = sb.table("reports").select("markdown,report,product_name").eq("id", job_id).limit(1).execute()
                if result.data:
                    markdown = result.data[0].get("markdown")
                    report = result.data[0].get("report")
                    product_name = result.data[0].get("product_name", "report") or "report"
        except Exception:
            pass
    # Regenerate markdown fresh from the structured report whenever we have it:
    # the stored markdown may be a stale "export failed" stub from a past
    # report_to_markdown crash (e.g. a None cpc/volume in the keyword table).
    # report_to_markdown is a cheap pure function, so always prefer a live render.
    if report:
        try:
            from modules.report import report_to_markdown
            fresh = report_to_markdown(report)
            if fresh and fresh.strip():
                markdown = fresh
        except Exception as _e:
            log.error("export: report_to_markdown failed for %s: %s", job_id, _e)
    if not markdown or "export failed" in markdown.lower():
        return JSONResponse({"error": "Report not ready"}, status_code=404)
    from urllib.parse import quote
    safe_name = quote(f"{product_name}_竞品调研.md")
    return PlainTextResponse(
        content=markdown,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{safe_name}"},
    )


@app.get("/api/share/{job_id}")
async def get_share_info(job_id: str):
    # Mirror get_report's 3-tier lookup (memory → disk → Supabase). Without the
    # Supabase fallback the report page itself loads (get_report has it) but the
    # Share button 404s for any report not in the warm in-memory cache — e.g.
    # after a Railway restart, or when opened from a shared link / history.
    job = jobs.get(job_id)
    product_name = None
    url = None
    lang = None
    if job:
        product_name = job.get("product_name")
        url = job.get("url")
        lang = job.get("lang")
    else:
        path = os.path.join(REPORTS_DIR, f"{job_id}.json")
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                data = _json.load(f)
            product_name = data.get("product_name")
            url = data.get("url")
            lang = ((data.get("report") or {}).get("meta") or {}).get("lang") or data.get("lang")
    # InsForge-aware fallback. New reports no longer necessarily exist in
    # Supabase, so a direct legacy lookup made Share fail while report loading
    # itself still worked.
    if not product_name:
        try:
            from modules.insforge_client import get_report_record_sync
            record = await asyncio.to_thread(get_report_record_sync, job_id)
            if record:
                product_name = record.get("product_name")
                url = record.get("url")
                lang = ((record.get("report") or {}).get("meta") or {}).get("lang")
        except Exception as e:
            log.error("Share info fetch from InsForge failed: %s", e)
    # Legacy Supabase remains a read fallback during the migration window.
    if not product_name:
        try:
            from modules.supabase_client import get_supabase
            sb = get_supabase()
            if sb:
                result = sb.table("reports").select("product_name,url,report").eq("id", job_id).limit(1).execute()
                if result.data:
                    product_name = result.data[0].get("product_name")
                    url = result.data[0].get("url")
                    lang = ((result.data[0].get("report") or {}).get("meta") or {}).get("lang")
        except Exception as e:
            log.error("Share info fetch from legacy Supabase failed: %s", e)
    if not product_name:
        return JSONResponse({"error": "Job not found"}, status_code=404)

    from urllib.parse import quote_plus
    # Route by job type: growth-audit IDs (prefix `ga-`) live at
    # /share/audit/{job_id}; classic analyze reports live at /report/{job_id}.
    # The old code always returned /report/, which 404'd silently for growth
    # audits (the report page loaded but the analyze API didn't have the job,
    # so the user got an empty homepage). Detect the prefix and route right.
    if job_id.startswith("ga-"):
        base_url = f"/share/audit/{job_id}"
    else:
        base_url = f"/report/{job_id}"
    utm = f"utm_source=gingiris_tool&utm_medium=share&utm_campaign=competitive_analysis&utm_content={quote_plus(product_name)}"
    share_url = f"{base_url}?{utm}"

    _en = (lang or "").lower().startswith("en")
    share_text = (f"🔍 {product_name} — Competitor Research Report · Powered by AnyRival"
                  if _en else f"🔍 {product_name} 竞品调研报告 — Powered by AnyRival")
    return {
        "job_id": job_id,
        "product_name": product_name,
        "share_url": share_url,
        "utm_params": utm,
        "share_text": share_text,
    }


@app.get("/report/{job_id}")
async def shared_report_page(job_id: str, request: Request):
    # Growth-audit IDs (prefix `ga-`) belong at /share/audit/{job_id}, not
    # here. Shared links from older Share buttons used this path and got
    # the homepage (which silently 404'd when fetching /api/report/{ga-…}).
    # Redirect with the query string preserved so the audit OG card +
    # UTM tracking still work.
    if job_id.startswith("ga-"):
        from starlette.responses import RedirectResponse
        qs = ("?" + request.url.query) if request.url.query else ""
        return RedirectResponse(url=f"/share/audit/{job_id}{qs}", status_code=302)
    import re
    if re.fullmatch(r"(gp|qs|oa)-[a-z0-9]+", job_id):
        from urllib.parse import urlencode
        from starlette.responses import RedirectResponse
        zh = request.query_params.get("lang", "") == "zh"
        path = "/zh/growth-plan.html" if zh else "/growth-plan.html"
        params = [("job", job_id), ("shared", "1")]
        if zh:
            params.append(("lang", "zh"))
        params.extend(
            (key, value) for key, value in request.query_params.multi_items()
            if key not in {"job", "shared", "lang"}
        )
        return RedirectResponse(url=f"{path}?{urlencode(params)}", status_code=302)
    # Serve zh/index.html for ?lang=zh or Referer from /zh/
    lang = request.query_params.get("lang", "")
    referer = request.headers.get("referer", "")
    zh = lang == "zh" or (not lang and "/zh/" in referer)
    if not zh and not lang:
        meta = await _lookup_report_meta(job_id)
        if meta and str(meta.get("lang", "")).startswith("zh"):
            from starlette.responses import RedirectResponse
            qs = ("?" + request.url.query) if request.url.query else ""
            return RedirectResponse(url=f"/zh/report/{job_id}{qs}", status_code=302)
    shell = "static/zh/workspace.html" if zh else "static/workspace.html"
    return await _serve_report_shell(shell, job_id, zh=zh)


@app.get("/zh/report/{job_id}")
async def shared_report_page_zh(job_id: str, request: Request):
    """Chinese-shell report page — same data, zh/index.html renders it."""
    if job_id.startswith("ga-"):
        from starlette.responses import RedirectResponse
        qs = ("?" + request.url.query) if request.url.query else ""
        return RedirectResponse(url=f"/share/audit/{job_id}{qs}", status_code=302)
    import re
    if re.fullmatch(r"(gp|qs|oa)-[a-z0-9]+", job_id):
        from urllib.parse import urlencode
        from starlette.responses import RedirectResponse
        params = [("job", job_id), ("shared", "1"), ("lang", "zh")]
        params.extend(
            (key, value) for key, value in request.query_params.multi_items()
            if key not in {"job", "shared", "lang"}
        )
        return RedirectResponse(
            url=f"/zh/growth-plan.html?{urlencode(params)}", status_code=302
        )
    return await _serve_report_shell("static/zh/workspace.html", job_id, zh=True)


# Serve static files
# Remote MCP server — mount BEFORE the catch-all static "/" mount.
# Exposes competitor-analysis tools over Streamable HTTP at /mcp for
# Claude Desktop / Cursor / other MCP clients. Auth via Bearer header.
try:
    from modules.mcp_app import build_mcp_app

    # The MCP streamable-HTTP endpoint lives at /mcp/ (trailing slash). A bare
    # POST /mcp — which is exactly the URL our docs tell clients to use —
    # otherwise 405s. Register a 307 (method + body preserving) redirect so the
    # documented no-slash URL works. Must be added BEFORE the mount so the
    # exact-path route wins over the /mcp/* prefix mount.
    @app.get("/mcp", include_in_schema=False)
    async def _mcp_browser_landing():
        # A browser/crawler GET is documentation intent, not an MCP transport
        # request. Keep it away from the streamable-HTTP endpoint, which
        # correctly returns 406 unless the client advertises MCP media types.
        return RedirectResponse(url="/docs/mcp.html", status_code=308)

    @app.api_route("/mcp", methods=["POST", "DELETE", "OPTIONS"], include_in_schema=False)
    async def _mcp_trailing_slash(request: Request):
        qs = ("?" + request.url.query) if request.url.query else ""
        return RedirectResponse(url=f"/mcp/{qs}", status_code=307)

    app.mount("/mcp", build_mcp_app(), name="mcp")
except Exception as _mcp_err:
    # Non-fatal: if mcp dep is missing or mounting fails, keep HTTP API running.
    import logging as _log
    _log.getLogger(__name__).warning("MCP server not mounted: %s", _mcp_err)

@app.get("/research/best-competitor-analysis-tools-2026.html", include_in_schema=False)
@app.get("/research/best-competitor-analysis-tools-2026", include_in_schema=False)
async def _merged_competitor_tools_ranking():
    # Duplicate ranking merged into the blog guide so one URL owns the query.
    return RedirectResponse(url="/blog/best-competitor-analysis-tools-2026.html", status_code=301)

@app.get("/unlock", include_in_schema=False)
async def _legacy_unlock_redirect():
    # Legacy conversion URL found by Google. The old page no longer exists;
    # consolidate any residual links/signals into the current pricing page.
    return RedirectResponse(url="/pricing.html", status_code=308)

@app.get("/go/{code}", include_in_schema=False)
async def _short_link(code: str, request: Request):
    from modules.short_links import resolve
    target = resolve(code.lower(), report=request.query_params.get("r"),
                     tag=request.query_params.get("u"))
    # 302 so a code can be repointed later without browsers caching the old target.
    return RedirectResponse(url=target or "/", status_code=302,
                            headers={"X-Robots-Tag": "noindex", "Cache-Control": "no-store"})

# ─── Extension-less path → .html alias ─────────────────────────────────────
# Starlette's StaticFiles(html=True) maps a DIRECTORY path to its index.html,
# but does NOT map a bare filename ("/pricing") to "/pricing.html". So users
# typing or linking to "/pricing", "/comparison", "/unsubscribe", etc. hit
# 404s even though the file exists. We register lightweight 308-permanent
# redirects for every existing .html file at /static root (and one level
# deep under /docs, /alternatives, /compare, /blog, /research) so the
# extension-less URL is the canonical one.
# ─── SEO: per-report SSR head injection + SSR gallery + dynamic sitemap ──────
# Crawlers (esp. AI crawlers GPTBot/PerplexityBot) often don't execute JS.
# The report/gallery pages are SPAs that fetch content client-side, so a bare
# crawl saw: (a) every /report/{id} canonical-tagged to the HOMEPAGE (Google
# then treats all 60 report pages as dupes of "/" and indexes none), and
# (b) a gallery whose 60 internal links + product names existed only after JS
# ran. These helpers inject the real per-report <head> + crawlable card links
# server-side so the reports become an indexable, AI-citable content asset.
import html as _html
import re as _seo_re


async def _lookup_report_meta(job_id: str):
    """Unified lookup (memory → disk → InsForge → Supabase)."""
    product_name = url = lang = None
    job = jobs.get(job_id)
    if job:
        product_name, url, lang = job.get("product_name"), job.get("url"), job.get("lang")
    if not product_name:
        try:
            record = await asyncio.to_thread(_load_persisted_report_record, job_id)
            if record:
                product_name, url = record.get("product_name"), record.get("url")
                report = record.get("report")
                lang = ((report.get("meta") or {}).get("lang")) if isinstance(report, dict) else None
        except Exception as e:
            log.warning("_lookup_report_meta failed for %s: %s", job_id, e)
    if not product_name:
        return None
    return {"product_name": product_name, "url": url or "", "lang": lang or ""}


def _report_seo(product_name: str, domain: str, zh: bool):
    """Build (title, description) for a competitor-analysis report page."""
    if zh:
        title = f"{product_name} 竞品分析报告 2026 — 流量 / SEO / 增长策略 | AnyRival"
        desc = (f"{product_name}（{domain}）的完整竞品情报：自然流量估算、SEO 关键词布局、"
                f"社媒声量、定价与增长策略。由 AnyRival 用 10 个数据源在 60 秒内生成。")
    else:
        title = f"{product_name} Competitor Analysis 2026 — Traffic, SEO & Growth Strategy | AnyRival"
        desc = (f"Full competitive intelligence on {product_name} ({domain}): organic traffic "
                f"estimates, SEO keyword footprint, social reach, pricing and growth strategy. "
                f"Generated by AnyRival across 10 data sources in 60 seconds.")
    return title, desc


def _legacy_report_notice(zh: bool) -> str:
    """/report/{id} pages all come from the pre-December-2026 engine; say so above the report."""
    if zh:
        text, link, href = ("这份报告由旧版 AnyRival（2026 年 12 月以前）生成，没有来源编号，也没有经过质量检查。",
                            "看一份现在的完整方案 →", "/zh/growth-plan.html?job=gp-a349d6d2a7&shared=1&lang=zh")
    else:
        text, link, href = ("This report was made by an earlier version of AnyRival (before December 2026). "
                            "It has no source IDs and did not go through our quality check.",
                            "See a current full plan →", "/growth-plan.html?job=gp-a349d6d2a7&shared=1")
    return ('<div id="legacy-report-notice" style="background:#F3F5EC;border-bottom:1px solid #C0D696;padding:10px 16px;'
            'text-align:center;font:14px/1.6 -apple-system,Arial,\'PingFang SC\',sans-serif;color:#000">'
            f'{text} <a href="{href}" style="color:#000;font-weight:700">{link}</a></div>')


async def _serve_report_shell(shell_path: str, job_id: str, zh: bool):
    """Serve the SPA shell with per-report SEO head injected.

    Unknown report IDs return a real noindex 404 instead of the homepage shell.
    This keeps typo and bot-generated URLs out of the search index.
    """
    from starlette.responses import HTMLResponse
    try:
        meta = await _lookup_report_meta(job_id)
        if not meta:
            lang = "zh-CN" if zh else "en"
            title = "报告不存在 | AnyRival" if zh else "Report not found | AnyRival"
            message = "该报告不存在或已被删除。" if zh else "This report does not exist or has been removed."
            home, reports = ("/zh/", "/zh/reports/") if zh else ("/", "/reports/")
            cta = "看样例报告 →" if zh else "Browse sample reports →"
            safe_id = _html.escape(quote(job_id, safe=''))
            other = f'/report/{safe_id}?lang=en' if zh else f'/zh/report/{safe_id}'
            return HTMLResponse(
                content=(
                    f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8">'
                    '<meta name="viewport" content="width=device-width,initial-scale=1">'
                    '<meta name="robots" content="noindex,nofollow">'
                    f'<title>{title}</title>'
                    '<link href="https://fonts.googleapis.com/css2?family=Josefin+Slab:wght@600;700&display=swap" rel="stylesheet">'
                    '<link href="https://cdn.jsdelivr.net/npm/lxgw-wenkai-webfont@1.7.0/lxgwwenkai-regular.css" rel="stylesheet"><link href="https://cdn.jsdelivr.net/npm/lxgw-wenkai-webfont@1.7.0/lxgwwenkai-bold.css" rel="stylesheet">'
                    '<style>body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:#fff;'
                    'color:#000;font-family:"Josefin Slab","LXGW WenKai",Georgia,serif;padding:24px}'
                    'main{max-width:520px;width:100%;border:1px solid #000;border-radius:24px;overflow:hidden}'
                    '.s{height:6px;background:#C0D696}.b{padding:36px}.top{display:flex;justify-content:space-between;align-items:center}'
                    '.top a{color:#000}.brand{font-size:28px;text-decoration:none}h1{font-weight:400;font-size:34px;margin:28px 0 10px}'
                    'p{font-size:17px;line-height:1.6}.cta{display:inline-block;margin-top:12px;padding:12px 22px;background:#000;'
                    'color:#fff;border-radius:999px;text-decoration:none}</style></head>'
                    f'<body><main><div class="s"></div><div class="b"><div class="top"><a class="brand" href="{home}">AnyRival</a>'
                    f'<a href="{other}" hreflang="{"en" if zh else "zh"}">{"EN" if zh else "中文"}</a></div>'
                    f'<h1>{title.split(" | ")[0]}</h1><p>{message}</p><a class="cta" href="{reports}">{cta}</a></div></main></body></html>'
                ),
                status_code=404,
                headers={"X-Robots-Tag": "noindex, nofollow"},
            )
        with open(shell_path, "r", encoding="utf-8") as f:
            htmldoc = f.read()
        name = meta["product_name"]
        raw_url = meta["url"] or ""
        domain = urlparse(raw_url if raw_url.startswith("http") else f"https://{raw_url}") \
            .netloc.lower().replace("www.", "") or name
        title, desc = _report_seo(name, domain, zh)
        path = f"/zh/report/{job_id}" if zh else f"/report/{job_id}"
        canonical = f"https://www.anyrival.com{path}"
        e = _html.escape
        # 1) title
        htmldoc = _seo_re.sub(r"<title>.*?</title>", f"<title>{e(title)}</title>", htmldoc, count=1, flags=_seo_re.S)
        # 2) description
        htmldoc = _seo_re.sub(r'(<meta\s+name="description"\s+content=")[^"]*(")',
                              lambda m: m.group(1) + e(desc) + m.group(2), htmldoc, count=1)
        # 3) canonical → the report's OWN url (fixes the homepage-canonical bug)
        htmldoc = _seo_re.sub(r'(<link\s+rel="canonical"\s+href=")[^"]*(")',
                              lambda m: m.group(1) + canonical + m.group(2), htmldoc, count=1)
        # 4) og:title / og:description / og:url
        htmldoc = _seo_re.sub(r'(<meta\s+property="og:title"\s+content=")[^"]*(")',
                              lambda m: m.group(1) + e(title) + m.group(2), htmldoc, count=1)
        htmldoc = _seo_re.sub(r'(<meta\s+property="og:description"\s+content=")[^"]*(")',
                              lambda m: m.group(1) + e(desc) + m.group(2), htmldoc, count=1)
        htmldoc = _seo_re.sub(r'(<meta\s+property="og:url"\s+content=")[^"]*(")',
                              lambda m: m.group(1) + canonical + m.group(2), htmldoc, count=1)
        # 4b) Strip the shell's homepage hreflang alternates — on a report page
        # they'd wrongly point Google to "/" and collide with the per-report
        # alternates we inject below.
        htmldoc = _seo_re.sub(r'\s*<link\s+rel="alternate"\s+hreflang="[^"]*"[^>]*>', "", htmldoc)
        # 5) Report + BreadcrumbList JSON-LD + hreflang, injected before </head>
        jsonld = {
            "@context": "https://schema.org", "@type": "Report",
            "name": title, "headline": title, "description": desc, "url": canonical,
            "about": {"@type": "Organization", "name": name,
                      "url": (raw_url if raw_url.startswith("http") else f"https://{domain}")},
            "isPartOf": {"@type": "CollectionPage", "name": "Competitor Intelligence Reports",
                         "url": "https://www.anyrival.com/reports/"},
            "publisher": {"@type": "Organization", "name": "AnyRival", "alternateName": "Analook",
                          "url": "https://www.anyrival.com",
                          "logo": {"@type": "ImageObject",
                                   "url": "https://www.anyrival.com/assets/favicon-192x192.png"}},
        }
        crumbs = {
            "@context": "https://schema.org", "@type": "BreadcrumbList",
            "itemListElement": [
                {"@type": "ListItem", "position": 1, "name": "Reports",
                 "item": "https://www.anyrival.com/reports/"},
                {"@type": "ListItem", "position": 2, "name": f"{name} Analysis", "item": canonical},
            ],
        }
        alt_en = f"https://www.anyrival.com/report/{job_id}"
        alt_zh = f"https://www.anyrival.com/zh/report/{job_id}"
        inject = (
            f'<script type="application/ld+json">{_json.dumps(jsonld, ensure_ascii=False)}</script>\n'
            f'<script type="application/ld+json">{_json.dumps(crumbs, ensure_ascii=False)}</script>\n'
            f'<link rel="alternate" hreflang="en" href="{alt_en}">\n'
            f'<link rel="alternate" hreflang="zh" href="{alt_zh}">\n'
            f'<link rel="alternate" hreflang="x-default" href="{alt_en}">\n'
        )
        htmldoc = htmldoc.replace("</head>", inject + "</head>", 1)
        htmldoc = htmldoc.replace('<body class="min-h-screen">', '<body class="min-h-screen">' + _legacy_report_notice(zh), 1)
        return HTMLResponse(content=htmldoc)
    except Exception as ex:
        log.warning("_serve_report_shell inject failed for %s: %s", job_id, ex)
        return FileResponse(shell_path)


def _render_gallery_cards(reports: list, zh: bool) -> str:
    """SSR the report cards as crawlable <a> links (JS re-renders on load)."""
    e = _html.escape
    out = []
    for r in reports:
        name = r.get("title") or r.get("product_name") or r.get("domain") or r["id"]
        domain = r.get("domain") or ""
        cat = r.get("category") or "SaaS / Other"
        href = e(r["href"])
        label = (f"{e(name)} 完整增长方案 — {e(cat)}" if zh
                 else f"{e(name)} full growth plan — {e(cat)}")
        out.append(f'<a href="{href}" data-cat="{e(cat)}" class="report-card-ssr">'
                   f'<strong>{e(name)}</strong> <span>{e(domain)}</span> '
                   f'<em>{label}</em></a>')
    return "\n".join(out)


async def _serve_gallery(shell_path: str, zh: bool):
    """Serve the reports gallery with SSR cards + a real ItemList schema."""
    from starlette.responses import HTMLResponse
    try:
        from modules.featured_reports import gallery_items
        reports = gallery_items(zh)
        with open(shell_path, "r", encoding="utf-8") as f:
            htmldoc = f.read()
        cards = _render_gallery_cards(reports, zh)
        # Inject crawlable cards right after the grid's opening tag; the client
        # JS overwrites #community-grid.innerHTML on load, so this is idempotent.
        htmldoc = _seo_re.sub(
            r'(<div\s+id="community-grid"[^>]*>)',
            lambda m: m.group(1) + "\n" + cards,
            htmldoc, count=1)
        # Comprehensive ItemList schema (the static one hardcoded only 3).
        base = "https://www.anyrival.com"
        items = []
        for i, r in enumerate(reports, 1):
            items.append({"@type": "ListItem", "position": i, "name": f'{r["title"]} growth plan',
                          "url": base + r["href"]})
        itemlist = {"@context": "https://schema.org", "@type": "ItemList",
                    "name": "AnyRival Competitor Intelligence Reports",
                    "numberOfItems": len(items), "itemListElement": items}
        htmldoc = htmldoc.replace(
            "</head>",
            f'<script type="application/ld+json">{_json.dumps(itemlist, ensure_ascii=False)}</script>\n</head>',
            1)
        return HTMLResponse(content=htmldoc)
    except Exception as ex:
        log.warning("_serve_gallery inject failed (%s): %s", shell_path, ex)
        return FileResponse(shell_path)


@app.get("/reports/")
@app.get("/reports/index.html")
async def reports_gallery_en():
    return await _serve_gallery("static/reports/index.html", zh=False)


@app.get("/zh/reports/")
@app.get("/zh/reports/index.html")
async def reports_gallery_zh():
    import os as _os
    shell = "static/zh/reports/index.html"
    if not _os.path.exists(shell):
        shell = "static/reports/index.html"
    return await _serve_gallery(shell, zh=True)


_sitemap_lang_cache: dict = {}


async def _sitemap_report_lang(job_id: str) -> str:
    """Report language for the sitemap; cached because a finished report's language never changes."""
    if job_id not in _sitemap_lang_cache:
        try:
            meta = await asyncio.wait_for(_lookup_report_meta(job_id), timeout=5)
        except Exception:
            return ""
        if not meta:
            return ""  # lookup failed or report not found yet: retry on the next sitemap request
        _sitemap_lang_cache[job_id] = str(meta.get("lang") or "")
    return _sitemap_lang_cache[job_id]


@app.get("/sitemap.xml")
async def dynamic_sitemap():
    """Static sitemap + every public analysis report URL appended.

    Only analysis reports (/report/{id}) are added — growth-audit share pages
    (/share/audit/ga-*) are intentionally noindex, so they stay out.
    """
    from starlette.responses import Response
    try:
        with open("static/sitemap.xml", "r", encoding="utf-8") as f:
            xml = f.read()
        reports = [r for r in (await _public_reports_data())[:_GALLERY_LIMIT]
                   if not str(r["id"]).startswith("ga-")]  # ga- share pages are noindex
        langs = await asyncio.gather(*(_sitemap_report_lang(r["id"]) for r in reports))
        today = time.strftime("%Y-%m-%d", time.gmtime())
        extra = []
        for r, lang in zip(reports, langs):
            rid = r["id"]
            lastmod = r.get("created_at") or today
            en_url = f"https://www.anyrival.com/report/{rid}"
            zh_url = f"https://www.anyrival.com/zh/report/{rid}"
            if lang.startswith("zh"):
                # /report/{id} 302s to /zh/report/{id} for Chinese reports, so list only the final URL.
                loc, alternates = zh_url, f'<xhtml:link rel="alternate" hreflang="zh" href="{zh_url}"/>'
            else:
                loc = en_url
                alternates = (f'<xhtml:link rel="alternate" hreflang="en" href="{en_url}"/>'
                              f'<xhtml:link rel="alternate" hreflang="zh" href="{zh_url}"/>')
            extra.append(
                f"  <url><loc>{loc}</loc>"
                f"<lastmod>{lastmod}</lastmod><changefreq>monthly</changefreq>"
                f"<priority>0.6</priority>{alternates}</url>")
        if extra and "</urlset>" in xml:
            # Ensure the xhtml namespace is present for hreflang alternates.
            if "xmlns:xhtml" not in xml:
                xml = xml.replace("<urlset ", '<urlset xmlns:xhtml="http://www.w3.org/1999/xhtml" ', 1)
            xml = xml.replace("</urlset>", "\n".join(extra) + "\n</urlset>")
        return Response(content=xml, media_type="application/xml")
    except Exception as ex:
        log.warning("dynamic_sitemap failed: %s", ex)
        return FileResponse("static/sitemap.xml")


def _register_html_aliases():
    from fastapi.responses import RedirectResponse
    import os as _os
    seen = set()
    # Walk static/ shallow (root) + the known sub-trees that have .html pages.
    roots = [
        ("", "static"),
        ("docs/", "static/docs"),
        ("compare/", "static/compare"),
        ("alternatives/", "static/alternatives"),
        ("blog/", "static/blog"),
        ("research/", "static/research"),
    ]
    for prefix, dirpath in roots:
        if not _os.path.isdir(dirpath):
            continue
        for fname in _os.listdir(dirpath):
            if not fname.endswith(".html") or fname == "index.html":
                continue
            stem = fname[:-5]  # strip .html
            route = f"/{prefix}{stem}"
            if route in seen:
                continue
            seen.add(route)
            target = f"/{prefix}{fname}"
            # Closure-binding trick so the lambda captures the right target.
            def _make(target_url):
                async def _alias():
                    return RedirectResponse(url=target_url, status_code=308)
                return _alias
            app.add_api_route(route, _make(target), methods=["GET", "HEAD"],
                              include_in_schema=False)
_register_html_aliases()
# ───────────────────────────────────────────────────────────────────────────

@app.api_route("/assets/video/{name}.mp4", methods=["GET", "HEAD"], include_in_schema=False)
async def demo_video_file(name: str, request: Request):
    import os as _os
    if not _seo_re.fullmatch(r"[a-z0-9-]+", name):
        return Response(status_code=404)
    path = _os.path.join("static", "assets", "video", name + ".mp4")
    if not _os.path.isfile(path):
        return Response(status_code=404)
    size = _os.path.getsize(path)
    headers = {"Accept-Ranges": "bytes", "Content-Type": "video/mp4"}
    m = _seo_re.fullmatch(r"bytes=(\d*)-(\d*)", request.headers.get("range", "").strip())
    if not m or (not m.group(1) and not m.group(2)):
        if request.method == "HEAD":
            return Response(headers={**headers, "Content-Length": str(size)})
        return FileResponse(path, headers=headers)
    if m.group(1):
        start, end = int(m.group(1)), min(int(m.group(2) or size - 1), size - 1)
    else:
        start, end = max(size - int(m.group(2)), 0), size - 1
    if start > end or start >= size:
        return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
    with open(path, "rb") as f:
        f.seek(start)
        body = f.read(end - start + 1) if request.method == "GET" else b""
    return Response(body, status_code=206, headers={**headers, "Content-Range": f"bytes {start}-{end}/{size}",
                                                   "Content-Length": str(end - start + 1)})


app.mount("/zh/js", StaticFiles(directory="static/zh/js"), name="zh-js")
app.mount("/zh", StaticFiles(directory="static/zh", html=True), name="zh-static")
app.mount("/js", StaticFiles(directory="static/js"), name="js")

# ---------------------------------------------------------------------------
# Admin: run database migrations (protected by AUTOPILOT_TICK_TOKEN)
# ---------------------------------------------------------------------------
@app.post("/api/admin/migrate")
async def admin_run_migration(request: Request):
    """Run pending DB migrations.

    Protected by X-Autopilot-Tick-Token header. Idempotent — safe to call
    multiple times.
    """
    expected = (os.environ.get("AUTOPILOT_TICK_TOKEN") or "").strip()
    if not expected:
        return JSONResponse({"error": "AUTOPILOT_TICK_TOKEN not configured"}, status_code=503)
    got = (request.headers.get("X-Autopilot-Tick-Token") or "").strip()
    if got != expected:
        return JSONResponse({"error": "forbidden"}, status_code=403)

    from modules.supabase_client import separate_data_backend
    if separate_data_backend():
        return JSONResponse({"error": "Use the reviewed target database migration scripts"}, status_code=409)

    sb = get_supabase()
    if not sb:
        return JSONResponse({"error": "Supabase not configured"}, status_code=503)

    results = []

    # Migration: api_keys table
    # We detect existence by attempting a select; if it raises PGRST205 the
    # table doesn't exist yet and we need to create it via raw SQL.
    # supabase-py doesn't expose DDL, so we use the Supabase REST /rpc path
    # with a helper function we create on first run.

    import hashlib, httpx

    supabase_url = os.environ.get("SUPABASE_URL", "").rstrip("/")
    service_key = os.environ.get("SUPABASE_SERVICE_KEY", "")

    CREATE_HELPER_SQL = """
CREATE OR REPLACE FUNCTION _analook_exec(sql text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER AS $$
BEGIN EXECUTE sql; END;
$$;
"""

    CREATE_API_KEYS_SQL = """
CREATE TABLE IF NOT EXISTS api_keys (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id      uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    key_hash     text NOT NULL UNIQUE,
    key_prefix   text NOT NULL,
    name         text NOT NULL DEFAULT 'Default key',
    created_at   timestamptz NOT NULL DEFAULT now(),
    last_used_at timestamptz,
    revoked_at   timestamptz
);
CREATE INDEX IF NOT EXISTS api_keys_key_hash_idx ON api_keys (key_hash);
CREATE INDEX IF NOT EXISTS api_keys_user_id_idx  ON api_keys (user_id);
ALTER TABLE api_keys ENABLE ROW LEVEL SECURITY;
DO $$ BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_policies WHERE tablename='api_keys' AND policyname='Users manage own api_keys'
  ) THEN
    CREATE POLICY "Users manage own api_keys"
      ON api_keys FOR ALL
      USING (auth.uid() = user_id)
      WITH CHECK (auth.uid() = user_id);
  END IF;
END $$;
"""

    headers = {
        "apikey": service_key,
        "Authorization": f"Bearer {service_key}",
        "Content-Type": "application/json",
    }

    async with httpx.AsyncClient(timeout=30) as client:
        # Step 1: create the helper function via PostgREST /rpc/... wait,
        # we can't do DDL via REST directly. Instead, we embed the migration
        # in the app startup and use supabase-py's raw SQL capability
        # through the admin endpoint at /rest/v1/rpc
        # Actually: we create a PL/pgSQL function that wraps EXECUTE,
        # then call it.  But we need to create it first — chicken-and-egg.
        #
        # Real solution: Supabase Management API (api.supabase.com/v1)
        # which accepts a service_role JWT for the project.
        mgmt_resp = await client.post(
            f"https://api.supabase.com/v1/projects/nkunysycqapregxubcil/database/query",
            headers={
                "Authorization": f"Bearer {service_key}",
                "Content-Type": "application/json",
            },
            json={"query": CREATE_API_KEYS_SQL},
        )
        results.append({
            "migration": "api_keys",
            "status": mgmt_resp.status_code,
            "body": mgmt_resp.text[:200],
        })

    return JSONResponse({"results": results})


app.mount("/", StaticFiles(directory="static", html=True), name="static")
