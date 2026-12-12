"""Headline counts for the owner's menu-bar widget: real signups and paying users."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from .posthog_track import is_internal_email

OWNER_EMAILS = {"iris103195@gmail.com", "gingiris1031@gmail.com", "iris.wei@gingiris.com"}
PAID_PLANS = {"pro", "team", "autopilot", "autopilot_team"}
PURCHASE_REASONS = ("purchase_single_report", "purchase_topup", "subscription_credit_grant")
BEIJING = timezone(timedelta(hours=8))


def _parse(value) -> datetime | None:
    if not value:
        return None
    try:
        ts = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


def _external(email: str | None) -> bool:
    e = (email or "").strip().lower()
    return bool(e) and e not in OWNER_EMAILS and not is_internal_email(e)


def summarize(users: list[dict], plan_by_user: dict[str, str], purchases: list[dict],
              now: datetime | None = None) -> dict:
    """users: auth accounts {id, email, created_at}; purchases: ledger rows {legacy_user_id, created_at}.

    A paying user has at least one paid Clink checkout in the ledger, or a paid plan
    from before the ledger existed. "Today" is the Beijing calendar day.
    """
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(BEIJING).replace(hour=0, minute=0, second=0, microsecond=0)
    week_ago = now - timedelta(days=7)
    external = {u["id"]: u for u in users if u.get("id") and _external(u.get("email"))}

    created = [_parse(u.get("created_at")) for u in external.values()]
    first_paid: dict[str, datetime] = {}
    last_paid = None
    for row in purchases:
        uid, ts = row.get("legacy_user_id"), _parse(row.get("created_at"))
        if uid not in external or not ts:
            continue
        if uid not in first_paid or ts < first_paid[uid]:
            first_paid[uid] = ts
        last_paid = ts if last_paid is None or ts > last_paid else last_paid
    paid = set(first_paid) | {uid for uid in external if plan_by_user.get(uid) in PAID_PLANS}

    return {
        "checked_at": now.isoformat(),
        "signups": len(external),
        "signups_today": sum(1 for t in created if t and t >= today),
        "signups_7d": sum(1 for t in created if t and t >= week_ago),
        "paid_users": len(paid),
        "paid_today": sum(1 for t in first_paid.values() if t >= today),
        "paid_7d": sum(1 for t in first_paid.values() if t >= week_ago),
        "last_paid_at": last_paid.isoformat() if last_paid else None,
    }
