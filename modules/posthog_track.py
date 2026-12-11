"""PostHog tracking for AnyRival — single shared client + helpers.

One module-level PostHog client is shared by:
  - modules/mcp_app.py (MCP tool-call instrumentation via posthog.mcp)
  - data-source modules (``data_source_queried`` events)
so there is exactly one background flush queue per process.

Configured purely from environment (``POSTHOG_API_KEY`` / ``POSTHOG_HOST``),
which on Fly are set via ``flyctl secrets set`` — matching the rest of the app,
which reads config exclusively via ``os.environ.get``.
"""
import os
import time
import uuid as _uuid

from posthog import Posthog

_posthog = Posthog(
    # ``project_api_key`` is the supported constructor argument in the
    # PostHog Python SDK.  ``api_key`` is an instance attribute, not a
    # constructor keyword, in the currently resolved SDK version.
    project_api_key=os.environ.get("POSTHOG_API_KEY", ""),
    host=os.environ.get("POSTHOG_HOST", "https://us.i.posthog.com"),
)


def get_client():
    """Return the shared PostHog client (used by posthog.mcp.instrument)."""
    return _posthog


def track_data_source(source, fn_name, latency_ms, success, extra=None):
    """Fire-and-forget ``data_source_queried`` event. No-op when no API key.

    The ``source`` property is what powers the "which external API do clients
    actually rely on" dashboard panel.
    """
    if not _posthog.api_key:
        return
    props = {
        "source": source,
        "fn_name": fn_name,
        "latency_ms": latency_ms,
        "success": success,
        "$lib": "analook-backend",
    }
    if extra:
        props.update(extra)
    try:
        _posthog.capture(
            distinct_id="analook-backend",
            event="data_source_queried",
            properties=props,
        )
    except Exception:
        # Tracking must never break the analysis pipeline.
        pass


def track_mcp_tool_outcome(
    distinct_id, tool_name, outcome, status, latency_ms, *,
    error_class=None, call_id=None,
):
    """Record a privacy-safe MCP outcome for reliable operational metrics.

    Deliberately accepts only a stable hashed caller id plus classification
    fields. Do not add tool arguments, URLs, report IDs, emails, bearer tokens
    or result bodies here: MCP inputs and outputs may contain user data.
    """
    if not _posthog.api_key:
        return
    props = {
        "tool_name": tool_name,
        "outcome": outcome,
        "status": status,
        "latency_ms": latency_ms,
        "$lib": "analook-backend",
    }
    if error_class:
        props["error_class"] = str(error_class)[:80]
    if call_id:
        props["call_id"] = call_id
    try:
        _posthog.capture(
            distinct_id=distinct_id or "anonymous",
            event="mcp_tool_outcome",
            properties=props,
        )
    except Exception:
        pass


_INTERNAL_DOMAINS = ("@gingiris.com",)
_sent_ids: set[str] = set()


def track_crawler_hit(bot, operator, purpose, path, status_code):
    """``ai_crawler_hit``: one known AI/search crawler request. Path only, no query."""
    if not _posthog.api_key:
        return
    try:
        _posthog.capture(
            distinct_id=f"bot:{bot}",
            event="ai_crawler_hit",
            properties={"bot": bot, "operator": operator, "purpose": purpose,
                        "path": path, "status_code": status_code, "site": "analook",
                        "$lib": "analook-backend", "$process_person_profile": False},
        )
    except Exception:
        pass


def is_internal_email(email: str | None) -> bool:
    """Our own and test accounts never enter the funnel."""
    email = (email or "").strip().lower()
    if not email:
        return False
    extra = {e.strip().lower() for e in os.environ.get("ANALYTICS_EXCLUDE_EMAILS", "").split(",") if e.strip()}
    return email in extra or email.endswith(_INTERNAL_DOMAINS)


def _profile_email(user_id: str) -> str:
    try:
        from modules.supabase_client import get_supabase
        sb = get_supabase()
        if not sb:
            return ""
        rows = sb.table("profiles").select("email").eq("id", user_id).limit(1).execute().data or []
        return (rows[0].get("email") or "") if rows else ""
    except Exception:
        return ""


def track_server_event(user_id, event, properties=None, *, event_id=None,
                       email=None, timestamp=None):
    """Funnel events only the server can see reliably (signup, payment, credit use).

    ``distinct_id`` matches the browser's ``posthog.identify("user:<uuid>")`` so
    both halves join into one person. ``event_id`` becomes a stable event UUID;
    with a stable ``timestamp`` PostHog stores retried deliveries once. Pass no
    emails, URLs, report contents or payment IDs in ``properties``.
    """
    if not _posthog.api_key or not user_id:
        return False
    if event_id:
        if event_id in _sent_ids:
            return False
        if len(_sent_ids) > 20000:
            _sent_ids.clear()
        _sent_ids.add(event_id)
    if is_internal_email(email if email is not None else _profile_email(str(user_id))):
        return False
    props = {"$lib": "analook-backend", "source": "server", **(properties or {})}
    kwargs = {}
    if event_id:
        kwargs["uuid"] = str(_uuid.uuid5(_uuid.NAMESPACE_URL, "analook:" + event_id))
    if timestamp:
        kwargs["timestamp"] = timestamp
    try:
        _posthog.capture(distinct_id=f"user:{user_id}", event=event, properties=props, **kwargs)
        return True
    except Exception:
        return False


def timeit():
    """Return an ``elapsed_ms()`` callable.

    Usage::

        elapsed = timeit()
        ... do work ...
        track_data_source("DataForSEO", "foo", elapsed(), True)
    """
    start = time.monotonic()
    return lambda: int((time.monotonic() - start) * 1000)


def shutdown():
    """Flush + stop the shared client on app shutdown."""
    try:
        _posthog.shutdown()
    except Exception:
        pass
