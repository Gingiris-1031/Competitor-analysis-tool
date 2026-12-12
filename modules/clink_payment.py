"""Clink 支付集成 — Checkout + Webhook + 信用额度管理

迁移自 Polar.sh。核心信用逻辑（_grant_credits, _set_plan）与
polar_payment.py 保持一致，防止并行运行期间出现分叉。

Clink API base: https://api.clinkbill.com/api
Auth: X-API-Key header  (Secret Key from Developers > API Keys)
Webhook signature: HMAC-SHA256 over "{X-Clink-Timestamp}.{raw_body}"
  verified via X-Clink-Signature header
"""

import hashlib
import hmac
import logging
import os
import time
from collections import OrderedDict

import httpx

from .credit_catalog import (ONE_OFF_PURCHASES, RETIRED_TOPUP_PACKS, SUBSCRIPTIONS, TOPUP_PACKS, one_off_credits,
                             pricing_version)

log = logging.getLogger(__name__)

# UAT: https://uat-api.clinkbill.com/api  |  Prod: https://api.clinkbill.com/api
_CLINK_ENV = os.environ.get("CLINK_ENV", "production").lower()
CLINK_API = (
    "https://uat-api.clinkbill.com/api"
    if _CLINK_ENV in ("uat", "sandbox", "test", "staging")
    else "https://api.clinkbill.com/api"
)

# ── In-memory idempotency store ───────────────────────────────────────────────
# Clink retries up to 10× with exponential backoff (≈ 1 day window).
# We track event IDs to avoid double-crediting on retry.
_seen_events: "OrderedDict[str, float]" = OrderedDict()
_SEEN_MAX = 2000
_SEEN_TTL = 26 * 60 * 60  # 26 h — safely covers Clink's ~24 h retry window


def mark_event_seen(event_id: str) -> bool:
    """Record an event id. Returns True if new, False if duplicate."""
    if not event_id:
        return True
    now = time.time()
    while _seen_events and (now - next(iter(_seen_events.values()))) > _SEEN_TTL:
        _seen_events.popitem(last=False)
    if event_id in _seen_events:
        return False
    _seen_events[event_id] = now
    while len(_seen_events) > _SEEN_MAX:
        _seen_events.popitem(last=False)
    return True


# ── Plan definitions (mirrors polar_payment.py) ───────────────────────────────
# Clink product IDs are set in the dashboard (Products tab) and stored as env
# vars so the dashboard can be reconfigured without a redeploy.
# Format: CLINK_PRODUCT_<PLAN_KEY_UPPER>
CLINK_PRODUCTS: dict[str, str] = {
    "pro":           os.environ.get("CLINK_PRODUCT_PRO", ""),
    "team":          os.environ.get("CLINK_PRODUCT_TEAM", ""),
    "single_report": os.environ.get("CLINK_PRODUCT_SINGLE", ""),
    "growth_audit":  os.environ.get("CLINK_PRODUCT_GROWTH_AUDIT", ""),
    "autopilot":     os.environ.get("CLINK_PRODUCT_AUTOPILOT", ""),
    "autopilot_team":os.environ.get("CLINK_PRODUCT_AUTOPILOT_TEAM", ""),
    **{f"topup_{p['usd']}": os.environ.get(f"CLINK_PRODUCT_TOPUP_{p['usd']}", "") for p in TOPUP_PACKS},
    **{k: os.environ.get(f"CLINK_PRODUCT_{k.upper()}", "") for k in ONE_OFF_PURCHASES},
}

# Corresponding Clink price IDs (one price per product for simple plans).
CLINK_PRICES: dict[str, str] = {
    "pro":           os.environ.get("CLINK_PRICE_PRO", ""),
    "team":          os.environ.get("CLINK_PRICE_TEAM", ""),
    "single_report": os.environ.get("CLINK_PRICE_SINGLE", ""),
    "growth_audit":  os.environ.get("CLINK_PRICE_GROWTH_AUDIT", ""),
    "autopilot":     os.environ.get("CLINK_PRICE_AUTOPILOT", ""),
    "autopilot_team":os.environ.get("CLINK_PRICE_AUTOPILOT_TEAM", ""),
    **{f"topup_{p['usd']}": os.environ.get(f"CLINK_PRICE_TOPUP_{p['usd']}", "") for p in TOPUP_PACKS},
    **{k: os.environ.get(f"CLINK_PRICE_{k.upper()}", "") for k in ONE_OFF_PURCHASES},
}

# Retired packs stay reverse-mappable so in-flight checkouts are still credited.
CLINK_RETIRED_PRODUCTS: dict[str, str] = {
    f"topup_{p['usd']}": os.environ.get(f"CLINK_PRODUCT_TOPUP_{p['usd']}", "") for p in RETIRED_TOPUP_PACKS
}
CLINK_RETIRED_PRICES: dict[str, str] = {
    f"topup_{p['usd']}": os.environ.get(f"CLINK_PRICE_TOPUP_{p['usd']}", "") for p in RETIRED_TOPUP_PACKS
}

# Pricing in USD cents (for non-registered product mode fallback)
# Clink originalAmount unit is USD (not cents)
PLAN_AMOUNTS_CENTS: dict[str, int] = {
    "pro":           19,    # $19/mo
    "team":          79,    # $79/mo
    "single_report":  5,    # $5 one-time
    "growth_audit":  19,    # $19/mo (Growth Audit subscription, 3 audits/mo)
    "autopilot":     49,    # $49/mo
    "autopilot_team":149,   # $149/mo
    **{f"topup_{p['usd']}": p["usd"] for p in TOPUP_PACKS},
    **{k: v["usd"] for k, v in ONE_OFF_PURCHASES.items()},
    **{f"topup_{p['usd']}": p["usd"] for p in RETIRED_TOPUP_PACKS},
}

PLAN_CREDITS: dict[str, int] = {
    "pro":           30,
    "team":          100,
    "single_report":  1,
    "growth_audit":  15,
    "autopilot":     30,
    "autopilot_team":100,
    "free":           2,
}

TOPUP_PLANS = {f"topup_{p['usd']}" for p in TOPUP_PACKS}
RETIRED_TOPUP_PLANS = {f"topup_{p['usd']}": p["credits"] for p in RETIRED_TOPUP_PACKS}
V2_ONLY_PLANS = TOPUP_PLANS | set(ONE_OFF_PURCHASES)
V2_FREE_CREDITS = int(os.environ.get("ANALOOK_V2_FREE_CREDITS", "30"))


def plan_credits(plan: str, default: int = 0) -> int:
    """Credits a plan grants under the active pricing version."""
    if pricing_version() == "v2":
        if plan in SUBSCRIPTIONS:
            return SUBSCRIPTIONS[plan]["credits_per_month"]
        if plan in TOPUP_PLANS:
            return next(p["credits"] for p in TOPUP_PACKS if f"topup_{p['usd']}" == plan)
        if plan in RETIRED_TOPUP_PLANS:
            return RETIRED_TOPUP_PLANS[plan]
        if plan in ONE_OFF_PURCHASES:
            return one_off_credits(plan)
        if plan == "free":
            return V2_FREE_CREDITS
    elif plan in V2_ONLY_PLANS or plan in RETIRED_TOPUP_PLANS:
        return 0
    return PLAN_CREDITS.get(plan, default)


def plan_amount_usd(plan: str) -> int:
    if pricing_version() == "v2" and plan in SUBSCRIPTIONS:
        return SUBSCRIPTIONS[plan]["usd_per_month"]
    return PLAN_AMOUNTS_CENTS[plan]


def plan_available(plan: str) -> bool:
    if plan in RETIRED_TOPUP_PLANS:
        return False
    return plan not in V2_ONLY_PLANS or pricing_version() == "v2"


# Subscription plans (monthly recurring) vs one-time plans
SUBSCRIPTION_PLANS = {"pro", "team", "autopilot", "autopilot_team"}


def _get_api_key() -> str:
    return os.environ.get("CLINK_SECRET_KEY", "").strip()


def _headers() -> dict:
    """Standard Clink API request headers."""
    return {
        "X-API-Key": _get_api_key(),
        "X-Timestamp": str(int(time.time() * 1000)),
        "Content-Type": "application/json",
    }


# ── Checkout session creation ─────────────────────────────────────────────────

async def create_checkout(
    product_key: str,
    user_email: str = "",
    user_id: str = "",
    success_url: str = "https://www.anyrival.com/?payment=success",
    cancel_url: str = "https://www.anyrival.com/pricing.html?payment=canceled",
    metadata: dict | None = None,
) -> dict:
    """Create a Clink hosted-page checkout session.

    Tries registered-product mode first (productId + priceId from env vars).
    Falls back to non-registered mode (priceDataList with inline amount) if
    product/price IDs are not configured.

    Returns {url, sessionId} on success, {error: str} on failure.
    """
    api_key = _get_api_key()
    if not api_key:
        return {"error": "Clink not configured (CLINK_SECRET_KEY missing)"}
    if product_key not in PLAN_AMOUNTS_CENTS:
        return {"error": f"Unknown plan: {product_key}"}

    payload: dict = {
        "uiMode": "hostedPage",
        "successUrl": success_url,
        "cancelUrl": cancel_url,
        "originalCurrency": "USD",
        "originalAmount": plan_amount_usd(product_key),
        # merchantReferenceId lets us reconcile in webhook without relying on email
        "merchantReferenceId": f"analook-{product_key}-{int(time.time())}",
        "metadata": {
            "product_key": product_key,
            **({"user_id": user_id} if user_id else {}),
            **(metadata or {}),
        },
    }

    # Customer resolution — prefer referenceCustomerId (our Supabase user id)
    # so returning customers are resolved even if they change email.
    # Clink requires at least one of: customerId, customerEmail, referenceCustomerId.
    # For unauthenticated users we generate an ephemeral reference so Clink
    # can create an anonymous customer record (they supply email at checkout).
    if user_id:
        payload["referenceCustomerId"] = user_id
    elif not user_email:
        # Anonymous checkout — Clink will collect email on the hosted page
        payload["referenceCustomerId"] = f"anon-{product_key}-{int(time.time())}"
    if user_email:
        payload["customerEmail"] = user_email

    # Registered product mode if IDs are configured
    product_id = CLINK_PRODUCTS.get(product_key, "")
    price_id = CLINK_PRICES.get(product_key, "")
    if product_id and price_id:
        payload["productId"] = product_id
        payload["priceId"] = price_id
    else:
        # Non-registered product mode: inline line item
        plan_display = product_key.replace("_", " ").title()
        payload["priceDataList"] = [
            {
                "name": f"AnyRival {plan_display}",
                "quantity": 1,
                "unitAmount": plan_amount_usd(product_key),
                "currency": "USD",
            }
        ]

    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(
                f"{CLINK_API}/checkout/session",
                headers=_headers(),
                json=payload,
            )
            if resp.status_code in (200, 201):
                resp_json = resp.json()
                # Clink wraps response: {code:200, msg:'Success', data:{sessionId,url,...}}
                # Non-200 code means error even if HTTP status is 200
                clink_code = resp_json.get("code", 0)
                if clink_code != 200:
                    msg = resp_json.get("msg", "unknown error")
                    log.error("Clink checkout error code=%s msg=%s", clink_code, msg)
                    return {"error": f"Clink error {clink_code}: {msg}"}
                data = resp_json.get("data") or {}
                return {
                    "url": data.get("url", ""),
                    "sessionId": data.get("sessionId", ""),
                    # keep "id" alias for backward compat with frontend
                    "id": data.get("sessionId", ""),
                }
            log.error("Clink checkout HTTP %s: %s", resp.status_code, resp.text[:300])
            return {"error": f"Clink HTTP {resp.status_code}: {resp.text[:200]}"}
    except Exception as exc:
        log.error("Clink checkout error: %s", exc)
        return {"error": f"Clink error: {str(exc)[:100]}"}


# ── Webhook signature verification ───────────────────────────────────────────

def verify_webhook_signature(
    raw_body: bytes,
    timestamp: str,
    signature: str,
    signing_key: str,
    tolerance_seconds: int = 5 * 60,
) -> bool:
    """Verify Clink webhook HMAC-SHA256 signature.

    Clink signs: HMAC-SHA256( key=signing_key, msg="{timestamp}.{raw_body}" )
    Headers: X-Clink-Timestamp, X-Clink-Signature
    """
    if not signing_key or not timestamp or not signature:
        return False
    # Replay protection: timestamp must be within ±tolerance of now
    try:
        ts_sec = int(timestamp) / 1000 if len(timestamp) == 13 else int(timestamp)
        if abs(time.time() - ts_sec) > tolerance_seconds:
            return False
    except (ValueError, TypeError):
        return False
    try:
        msg = f"{timestamp}.".encode() + raw_body
        expected = hmac.new(
            signing_key.encode("utf-8"), msg, hashlib.sha256
        ).hexdigest()
        return hmac.compare_digest(expected, signature.lower())
    except Exception:
        return False


# ── Webhook event handling ────────────────────────────────────────────────────

async def handle_webhook_event(event: dict) -> dict:
    """Dispatch a Clink webhook event to the appropriate handler.

    Accepts both the documented envelope ``{"id", "type": "order.succeeded",
    "data": {"object": {...}}}`` and the older ``{"order": {...}}`` shape.
    """
    group, obj, etype = _unwrap_event(event)
    if group == "order":
        return await _handle_order_event(obj, etype)
    if group == "subscription":
        return await _handle_subscription_event(obj, etype)
    if group == "session":
        return await _handle_session_event(obj, etype)
    log.info("Clink webhook: unhandled event type=%s keys=%s", etype, list(event.keys()))
    return {"action": "ignored", "type": etype, "keys": list(event.keys())}


def _unwrap_event(event: dict) -> tuple[str, dict, str]:
    etype = str(event.get("type") or "")
    data = event.get("data")
    if etype and isinstance(data, dict) and isinstance(data.get("object"), dict):
        return etype.split(".", 1)[0], data["object"], etype
    for group in ("order", "subscription", "session"):
        if isinstance(event.get(group), dict):
            return group, event[group], etype
    return "", {}, etype


def _status_is(obj: dict, etype: str, event_names: tuple, statuses: tuple) -> bool:
    if etype:
        return etype in event_names
    return (obj.get("status") or "").upper() in statuses


async def _resolve_user(obj: dict) -> tuple[str, str]:
    email = _extract_email(obj)
    user_id = _extract_user_id(obj)
    if user_id.startswith("anon-"):
        user_id = ""  # guest checkout reference, not an account id
    if not user_id and email:
        user_id = await _find_user_by_email(email) or ""
    return user_id, email


def _grant_key(obj: dict, product_key: str) -> str | None:
    """One credit grant per paid checkout (one-time) or per paid invoice (subscription).

    Clink sends session.complete and order.succeeded for the same one-time
    payment, so both map to the checkout session. Subscription periods are
    granted only from orders, keyed by invoice so renewals are not mistaken
    for the first period.
    """
    if product_key in SUBSCRIPTION_PLANS:
        ref = obj.get("invoiceId") or obj.get("orderId") or obj.get("id")
        return f"clink:invoice:{ref}" if ref else None
    ref = obj.get("sessionId") or obj.get("merchantReferenceId") or obj.get("orderId") or obj.get("id")
    return f"clink:checkout:{ref}" if ref else None


def _track_purchase(user_id: str, email: str, plan: str, source_event_id: str | None) -> None:
    """Payments are reported by the server so a closed checkout tab never loses one."""
    from .posthog_track import track_server_event
    try:
        revenue = plan_amount_usd(plan)
    except KeyError:
        revenue = 0
    track_server_event(
        user_id, "purchase_completed",
        {"plan": plan, "kind": "subscription" if plan in SUBSCRIPTION_PLANS else "one_time",
         "revenue": revenue, "currency": "USD", "provider": "clink"},
        event_id=f"purchase:{source_event_id}" if source_event_id else None,
        email=email or None,
    )


async def _handle_order_event(order: dict, etype: str = "") -> dict:
    """order.succeeded fulfils one-time purchases and every paid subscription period."""
    if not _status_is(order, etype, ("order.succeeded",), ("SUCCEEDED",)):
        return {"action": "order_ignored", "status": order.get("status") or etype}

    product_key = _extract_product_key(order)
    user_id, customer_email = await _resolve_user(order)
    log.info("Clink order.succeeded: product_key=%s user_id=%s", product_key, user_id)

    if user_id and product_key:
        key = _grant_key(order, product_key)
        sub_id = ""
        if product_key in SUBSCRIPTION_PLANS:
            sub_id = order.get("subscriptionId") or await _subscription_id_for_invoice(order.get("invoiceId") or "")
        if await _grant_credits(user_id, product_key, source_event_id=key, subscription_id=sub_id):
            _track_purchase(user_id, customer_email, product_key, key)
    return {"action": "order_succeeded", "plan": product_key, "email": customer_email}


async def _handle_subscription_event(sub: dict, etype: str = "") -> dict:
    """Subscription lifecycle only changes the plan; credits come from paid orders."""
    product_key = _extract_product_key(sub)
    user_id, customer_email = await _resolve_user(sub)

    if _status_is(sub, etype, ("subscription.activated", "subscription.trialing"),
                  ("ACTIVE", "ACTIVATED", "TRIALING")):
        if user_id and product_key in SUBSCRIPTION_PLANS:
            await _set_plan(user_id, product_key)
        return {"action": "subscription_activated", "plan": product_key}
    if _status_is(sub, etype, ("subscription.cancelled", "subscription.incomplete_expired"),
                  ("CANCELED", "CANCELLED", "EXPIRED")):
        if user_id:
            await _set_plan(user_id, "free")
            from .posthog_track import track_server_event
            track_server_event(user_id, "subscription_canceled", {"plan": product_key, "provider": "clink"},
                               email=customer_email or None)
        return {"action": "subscription_canceled", "email": customer_email}
    if _status_is(sub, etype, ("subscription.past_due",), ("PAST_DUE",)):
        log.warning("Clink subscription past_due: user_id=%s", user_id)
        return {"action": "subscription_past_due", "email": customer_email}
    return {"action": "subscription_ignored", "status": sub.get("status") or etype}


async def _handle_session_event(session: dict, etype: str = "") -> dict:
    """session.complete fulfils one-time purchases; subscriptions wait for the paid order."""
    if not _status_is(session, etype, ("session.complete", "session.completed"), ("COMPLETE", "COMPLETED")):
        return {"action": "session_ignored", "status": session.get("status") or etype}

    metadata = session.get("metadata") or {}
    product_key = metadata.get("product_key", "") or _extract_product_key(session)
    user_id, customer_email = await _resolve_user(session)
    log.info("Clink session.complete: product_key=%s user_id=%s", product_key, user_id)

    if user_id and product_key and product_key not in SUBSCRIPTION_PLANS:
        key = _grant_key(session, product_key)
        if await _grant_credits(user_id, product_key, source_event_id=key):
            _track_purchase(user_id, customer_email, product_key, key)
    return {"action": "session_completed", "plan": product_key, "email": customer_email}


# ── Helpers ───────────────────────────────────────────────────────────────────

def _extract_email(obj: dict) -> str:
    """Try common paths for customer email in Clink event payloads."""
    if not obj:
        return ""
    return (
        obj.get("customerEmail")
        or (obj.get("customer") or {}).get("email")
        or ""
    )


def _extract_user_id(obj: dict) -> str:
    """Extract our Supabase user_id from metadata or referenceCustomerId."""
    if not obj:
        return ""
    metadata = obj.get("metadata") or {}
    return (
        metadata.get("user_id")
        or obj.get("referenceCustomerId")
        or ""
    )


def _extract_product_key(obj: dict) -> str:
    """Derive plan key from metadata.product_key, or reverse-map product/price IDs."""
    if not obj:
        return ""
    metadata = obj.get("metadata") or {}
    key = metadata.get("product_key", "")
    if key:
        return key

    # Fallback: reverse-map by productId or priceId
    product_id = obj.get("productId", "")
    price_id = obj.get("priceId", "")
    for plan, pid in {**CLINK_PRODUCTS, **CLINK_RETIRED_PRODUCTS}.items():
        if pid and pid == product_id:
            return plan
    for plan, pid in {**CLINK_PRICES, **CLINK_RETIRED_PRICES}.items():
        if pid and pid == price_id:
            return plan

    # Last resort: infer from priceDataList name
    price_list = obj.get("priceDataList") or []
    if price_list:
        name = (price_list[0].get("name") or "").lower()
        for plan in PLAN_AMOUNTS_CENTS:
            if plan.replace("_", " ") in name:
                return plan
    return ""


async def _find_user_by_email(email: str) -> str | None:
    if not email:
        return None
    try:
        from .supabase_client import find_data_user_by_email
        return find_data_user_by_email(email)
    except Exception as exc:
        log.error("Clink _find_user_by_email failed: %s", exc)
    return None


async def _grant_credits(user_id: str, plan: str, source_event_id: str | None = None,
                         subscription_id: str = "") -> bool:
    """Add a plan's credits once per payment.

    The ledger row is written first: a duplicate source id means another event
    for the same payment already granted, so the balance is left alone.
    """
    credits = plan_credits(plan, 0)
    if not credits:
        return False
    if source_event_id and not mark_event_seen("grant:" + source_event_id):
        log.info("Clink grant already applied in-process: %s", source_event_id)
        return False
    try:
        from .supabase_client import get_supabase, get_user_profile, ensure_data_profile
        from .insforge_client import insert_account_credit_event
        if not ensure_data_profile(user_id):
            raise RuntimeError("Payment recipient profile provisioning failed")
        sb = get_supabase()
        if not sb:
            return False
        subscription = plan in SUBSCRIPTION_PLANS
        reason = ("subscription_credit_grant" if subscription
                  else "purchase_single_report" if plan == "single_report" or plan in ONE_OFF_PURCHASES
                  else "purchase_topup")
        profile = await get_user_profile(user_id)
        meta = {"provider": "clink", "plan": plan, **({"subscription_id": subscription_id} if subscription_id else {})}
        claim = None
        if profile and source_event_id:
            claim = await insert_account_credit_event(
                profile, credits, reason, source_event_id=source_event_id, metadata=meta,
            )
            if claim == "duplicate":
                log.info("Clink grant already recorded: %s", source_event_id)
                return False
            if claim == "failed":
                log.error("Clink ledger claim failed for %s; granting without cross-machine dedupe", source_event_id)
        try:
            cur = sb.table("profiles").select("credits_balance").eq("id", user_id).single().execute()
            current = (cur.data or {}).get("credits_balance") or 0
            if subscription:
                # v2 credits roll over: each paid period adds its grant on top of the balance.
                new_balance = current + credits if pricing_version() == "v2" else max(current, credits)
                update = {
                    "plan_type":             plan,
                    "credits_monthly_quota": credits,
                    "credits_balance":       new_balance,
                    "credits_used":          0,
                }
            else:
                new_balance = current + credits
                update = {"credits_balance": new_balance}
            sb.table("profiles").update(update).eq("id", user_id).execute()
        except Exception:
            if claim == "inserted":
                # Release the claim so a later delivery of this payment can still grant it.
                from .insforge_client import delete_account_credit_event
                await delete_account_credit_event(source_event_id)
                _seen_events.pop("grant:" + source_event_id, None)
            raise
        log.info("Clink granted %s to %s: balance %d→%d", plan, user_id, current, new_balance)
        if profile and not source_event_id and new_balance > current:
            from .insforge_client import record_account_credit_event
            await record_account_credit_event(profile, new_balance - current, reason, metadata=meta)
        return True
    except Exception as exc:
        log.error("Clink _grant_credits failed user=%s: %s", user_id, exc)
        return False


async def _set_plan(user_id: str, plan: str) -> None:
    """Change the plan label without touching the credit balance."""
    try:
        from .supabase_client import get_supabase
        sb = get_supabase()
        if not sb:
            return
        quota = plan_credits(plan, 0) if plan in SUBSCRIPTION_PLANS else 0
        sb.table("profiles").update({"plan_type": plan, "credits_monthly_quota": quota}).eq("id", user_id).execute()
        log.info("Clink set plan for %s: %s", user_id, plan)
    except Exception as exc:
        log.error("Clink _set_plan failed user=%s: %s", user_id, exc)


# ── Subscription self-service (account page) ──────────────────────────────────

async def _subscription_id_for_invoice(invoice_id: str) -> str:
    """Order webhooks carry the invoice but not the subscription; the invoice names it."""
    if not invoice_id or not _get_api_key():
        return ""
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(f"{CLINK_API}/subscription/invoice/{invoice_id}", headers=_headers())
        j = resp.json() if resp.content else {}
        if resp.status_code < 300 and j.get("code") == 200:
            return str((j.get("data") or {}).get("subscriptionId") or "")
        log.error("Clink invoice lookup failed: HTTP %s code=%s", resp.status_code, j.get("code"))
    except Exception as exc:
        log.error("Clink invoice lookup exception: %s", exc)
    return ""


async def latest_subscription_id(user_id: str) -> str:
    """The Clink subscription behind the user's most recent paid period, recorded on its credit grant."""
    from .insforge_client import list_account_credit_events
    rows = await list_account_credit_events(user_id, 5, reason="subscription_credit_grant")
    for row in rows:
        sid = (row.get("metadata") or {}).get("subscription_id")
        if sid:
            return str(sid)
    return ""


def _subscription_view(data: dict) -> dict:
    return {
        "status": str(data.get("status") or "").lower(),
        "current_period_end": data.get("currentPeriodEnd"),
        "cancel_at_period_end": bool(data.get("cancelAtPeriodEnd")),
    }


async def _subscription_call(method: str, path: str, body: dict | None = None) -> dict:
    if not _get_api_key():
        return {"error": "Clink not configured"}
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.request(method, f"{CLINK_API}{path}", headers=_headers(), json=body)
        j = resp.json() if resp.content else {}
        if resp.status_code >= 300 or j.get("code") != 200:
            log.error("Clink %s %s failed: HTTP %s code=%s", method, path, resp.status_code, j.get("code"))
            return {"error": f"Clink error {j.get('code') or resp.status_code}"}
        return _subscription_view(j.get("data") or {})
    except Exception as exc:
        log.error("Clink %s %s exception: %s", method, path, exc)
        return {"error": "Clink request failed"}


async def get_subscription(subscription_id: str) -> dict:
    return await _subscription_call("GET", f"/subscription/{subscription_id}")


CANCEL_REASONS = ("too_expensive", "need_more_features", "found_alternative", "no_longer_needed",
                  "poor_customer_service", "poor_usability", "poor_quality", "other_reasons")


async def cancel_subscription(subscription_id: str, reason_code: str = "other_reasons") -> dict:
    """Cancel at the end of the paid period: the plan stays active until then and is not refunded."""
    code = reason_code if reason_code in CANCEL_REASONS else "other_reasons"
    return await _subscription_call("POST", f"/subscription/{subscription_id}/cancel",
                                    {"cancelReasonCode": code, "reason": code.replace("_", " "),
                                     "cancelImmediately": False})
