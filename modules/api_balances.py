"""API key balance / health checker.

Queries each third-party provider's balance or auth endpoint and returns
a normalized {provider: {status, balance_usd, balance_native, limit, note}}
dict. Used by /api/admin/api-balances so Iris can see who needs topping up
in one place.

Conservative timeouts (8s each) and parallel via asyncio.gather so the
whole report comes back in under 10s even if half the providers are slow.

Providers covered:
  - AIsa (LLM + data APIs) — /v1/credits/balance, "low" below AISA_LOW_BALANCE_USD (default $10)
  - OpenRouter (LLM fallback when AIsa is not configured) — /credits
  - TinyFish (web fetch) — no public balance, returns "check dashboard"
  - Resend (email) — no balance API, returns "free tier 3000/mo, check dashboard"
  - GitHub — rate limit endpoint
  - Polar — usage-based, no balance
"""
import asyncio
import logging
import os
from base64 import b64encode
from typing import Any, Optional

import httpx

log = logging.getLogger(__name__)

_TIMEOUT = 8.0


def _key(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def _missing(provider: str) -> dict:
    return {
        "provider": provider,
        "status":   "missing",
        "note":     "Env var not set",
    }


# ─── Per-provider checkers ───────────────────────────────────────────────────


async def _openrouter(c: httpx.AsyncClient) -> dict:
    key = _key("OPENROUTER_API_KEY")
    if not key:
        return _missing("OpenRouter")
    try:
        r = await c.get(
            "https://openrouter.ai/api/v1/auth/key",
            headers={"Authorization": f"Bearer {key}"},
        )
        if r.status_code != 200:
            return {"provider": "OpenRouter", "status": "error", "note": f"HTTP {r.status_code}: {r.text[:120]}"}
        data = (r.json() or {}).get("data") or {}
        usage = float(data.get("usage") or 0)
        limit = data.get("limit")
        balance = (float(limit) - usage) if limit is not None else None
        if balance is None:
            cr = await c.get("https://openrouter.ai/api/v1/credits", headers={"Authorization": f"Bearer {key}"})
            if cr.status_code == 200:
                credits = (cr.json() or {}).get("data") or {}
                balance = round(float(credits.get("total_credits") or 0) - float(credits.get("total_usage") or 0), 2)
        return {
            "provider":     "OpenRouter",
            "status":       "ok",
            "balance_usd":  balance,
            "usage_usd":    usage,
            "limit_usd":    limit,
            "note":         data.get("label") or "",
        }
    except Exception as e:
        return {"provider": "OpenRouter", "status": "error", "note": str(e)[:120]}


async def _tinyfish(c: httpx.AsyncClient) -> dict:
    key = _key("TINYFISH_API_KEY")
    if not key:
        return _missing("TinyFish")
    # TinyFish has no balance endpoint and no /health on the fetch host.
    # Probe by submitting the cheapest possible fetch (example.com markdown).
    # Auth header is X-API-Key, not Authorization Bearer.
    try:
        r = await c.post(
            "https://api.fetch.tinyfish.ai",
            headers={"X-API-Key": key, "Content-Type": "application/json"},
            json={"urls": ["https://example.com"], "format": "markdown"},
        )
        if r.status_code == 200:
            return {"provider": "TinyFish", "status": "ok",
                    "note": "Key valid. Balance not exposed via API; check tinyfish.ai dashboard."}
        if r.status_code == 401:
            return {"provider": "TinyFish", "status": "error", "note": "Key invalid (401)"}
        if r.status_code == 402:
            return {"provider": "TinyFish", "status": "exhausted", "note": "Out of credits (402)"}
        if r.status_code == 429:
            return {"provider": "TinyFish", "status": "rate_limited", "note": "Rate limited (429)"}
        return {"provider": "TinyFish", "status": "unknown",
                "note": f"HTTP {r.status_code}: {r.text[:120]}"}
    except Exception as e:
        return {"provider": "TinyFish", "status": "error", "note": str(e)[:120]}


async def _resend(c: httpx.AsyncClient) -> dict:
    key = _key("RESEND_API_KEY")
    if not key:
        return _missing("Resend")
    try:
        r = await c.get(
            "https://api.resend.com/api-keys",
            headers={"Authorization": f"Bearer {key}"},
        )
        if r.status_code == 200:
            return {"provider": "Resend", "status": "ok", "note": "Key valid. Free tier = 3000 emails/mo + 100/day. Usage at resend.com/emails."}
        return {"provider": "Resend", "status": "error", "note": f"HTTP {r.status_code}"}
    except Exception as e:
        return {"provider": "Resend", "status": "error", "note": str(e)[:120]}


async def _github(c: httpx.AsyncClient) -> dict:
    tok = _key("GITHUB_TOKEN")
    if not tok:
        return _missing("GitHub PAT")
    try:
        r = await c.get(
            "https://api.github.com/rate_limit",
            headers={"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json"},
        )
        if r.status_code != 200:
            return {"provider": "GitHub PAT", "status": "error", "note": f"HTTP {r.status_code}"}
        rate = (r.json() or {}).get("resources", {}).get("core", {})
        return {
            "provider":     "GitHub PAT",
            "status":       "ok",
            "rate_remain":  rate.get("remaining"),
            "rate_limit":   rate.get("limit"),
            "note":         "Free. Rate limit resets hourly.",
        }
    except Exception as e:
        return {"provider": "GitHub PAT", "status": "error", "note": str(e)[:120]}


async def _polar(c: httpx.AsyncClient) -> dict:
    tok = _key("POLAR_ACCESS_TOKEN")
    if not tok:
        return _missing("Polar")
    try:
        r = await c.get(
            "https://api.polar.sh/v1/users/me",
            headers={"Authorization": f"Bearer {tok}"},
        )
        if r.status_code == 200:
            return {"provider": "Polar", "status": "ok", "note": "Subscription-based revenue; no key balance. Check polar.sh/dashboard."}
        return {"provider": "Polar", "status": "error", "note": f"HTTP {r.status_code}"}
    except Exception as e:
        return {"provider": "Polar", "status": "error", "note": str(e)[:120]}


async def _aisa(c: httpx.AsyncClient) -> dict:
    key = _key("AISA_API_KEY")
    if not key:
        return _missing("AIsa")
    try:
        r = await c.get("https://api.aisa.one/v1/credits/balance", headers={"Authorization": f"Bearer {key}"})
        if r.status_code != 200:
            return {"provider": "AIsa", "status": "error", "note": f"HTTP {r.status_code}: {r.text[:120]}"}
        data = r.json() or {}
        micros = int(data.get("available_balance_micros_usd") or 0)
        api_key = data.get("api_key") or {}
        if api_key and not api_key.get("unlimited"):
            micros = min(micros, int(api_key.get("remaining_micros_usd") or 0))
        balance = round(micros / 1e6, 2)
        floor = float(_key("AISA_LOW_BALANCE_USD") or 10)
        status = "exhausted" if balance <= 0 else "low" if balance < floor else "ok"
        note = f"${balance:.2f} left." if status == "ok" else f"Balance under ${floor:g}. Top up at aisa.one."
        return {"provider": "AIsa", "status": status, "balance_usd": balance, "note": note}
    except Exception as e:
        return {"provider": "AIsa", "status": "error", "note": str(e)[:120]}


# ─── Aggregator ──────────────────────────────────────────────────────────────


async def check_all() -> dict:
    async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
        results = await asyncio.gather(
            _aisa(c),
            _openrouter(c),
            _tinyfish(c),
            _resend(c),
            _github(c),
            _polar(c),
            return_exceptions=True,
        )
    out = []
    for r in results:
        if isinstance(r, Exception):
            out.append({"provider": "?", "status": "exception", "note": str(r)[:200]})
        else:
            out.append(r)

    # Summary roll-up: which need action?
    needs_topup = [r["provider"] for r in out if r.get("status") in ("low", "exhausted")]
    missing     = [r["provider"] for r in out if r.get("status") == "missing"]
    errors      = [r["provider"] for r in out if r.get("status") == "error"]

    return {
        "checked_at":    None,  # caller stamps timestamp
        "providers":     out,
        "summary": {
            "needs_topup": needs_topup,
            "missing":     missing,
            "errors":      errors,
            "ok_count":    sum(1 for r in out if r.get("status") == "ok"),
            "total":       len(out),
        },
    }
