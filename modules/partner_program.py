"""Partner program applications: validate, keep a copy, and email the founder for manual review."""
import hashlib
import html
import logging
import os
import re
import time
from collections import defaultdict, deque
from datetime import datetime, timezone

import httpx

log = logging.getLogger(__name__)

REVIEWER = os.environ.get("ANALOOK_PARTNER_REVIEWER", "iris.wei@gingiris.com")
_FROM = "AnyRival <notify@mail.anyrival.com>"
_FIELDS = {"name": 120, "email": 200, "website": 300, "audience": 300, "plan": 1500}
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_RECENT: dict[str, deque] = defaultdict(deque)
_PER_HOUR = 5


def validate(body: dict) -> tuple[dict | None, str]:
    if not isinstance(body, dict):
        return None, "INVALID_BODY"
    app = {k: str(body.get(k) or "").strip()[:n] for k, n in _FIELDS.items()}
    missing = [k for k, v in app.items() if not v]
    if missing:
        return None, "MISSING_" + missing[0].upper()
    if not _EMAIL.match(app["email"]):
        return None, "INVALID_EMAIL"
    app["lang"] = "zh" if body.get("lang") == "zh" else "en"
    return app, ""


def rate_limited(ip: str) -> bool:
    now, q = time.time(), _RECENT[ip or "?"]
    while q and now - q[0] > 3600:
        q.popleft()
    if len(q) >= _PER_HOUR:
        return True
    q.append(now)
    return False


async def submit(app: dict) -> bool:
    """Store and notify. Succeeds if either the copy or the email went through."""
    app = {**app, "submitted_at": datetime.now(timezone.utc).isoformat()}
    from .insforge_client import set_internal_cache
    key = "partner_application:" + app["submitted_at"] + ":" + hashlib.sha256(app["email"].lower().encode()).hexdigest()[:10]
    stored = await set_internal_cache(key, app, ttl_seconds=2 * 365 * 86400)
    emailed = await _notify(app)
    if not (stored or emailed):
        log.error("Partner application lost: neither stored nor emailed")
    return stored or emailed


async def _notify(app: dict) -> bool:
    key = (os.environ.get("RESEND_API_KEY") or "").strip()
    if not key:
        return False
    rows = "".join(f"<p><b>{k}</b><br>{html.escape(str(v))}</p>" for k, v in app.items())
    try:
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.post(
                "https://api.resend.com/emails",
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                json={"from": _FROM, "to": [REVIEWER], "reply_to": app["email"],
                      "subject": f"AnyRival partner application: {app['name']}",
                      "html": f"<main style='font-family:sans-serif'>{rows}</main>",
                      "tags": [{"name": "campaign", "value": "partner_application"}]},
            )
        return r.status_code in (200, 201)
    except Exception as exc:
        log.warning("Partner application email failed: %s", exc)
        return False
