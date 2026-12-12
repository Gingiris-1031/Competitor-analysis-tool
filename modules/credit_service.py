"""Charge, refund and report credits for every surface (web, API, MCP).

The data Supabase ``profiles.credits_balance`` is the single account balance.
MCP keys spend that same balance; an optional per-key monthly budget caps a
single key. Credits left on the pre-unification MCP account are spent first
so nobody loses them.

A charge is returned as a plain dict that callers store on the job, so a
failed job can be refunded exactly once.
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timezone

log = logging.getLogger(__name__)

_MISSING_RPC_MARKERS = ("PGRST202", "Could not find the function", "does not exist")


def _failed(error: str, **extra) -> dict:
    return {"ok": False, "error": error, **extra}


def _rpc_missing(exc: Exception) -> bool:
    text = str(exc)
    return any(marker in text for marker in _MISSING_RPC_MARKERS)


async def _mirror(user_id: str, delta: int, reason: str, event_id: str, metadata: dict) -> None:
    """Append to the InsForge ledger; never turn a mirror outage into an error."""
    try:
        from modules.insforge_client import record_account_credit_event
        from modules.supabase_client import get_user_profile
        profile = await get_user_profile(user_id)
        if profile and not await record_account_credit_event(
            profile, delta, reason, source_event_id=event_id, metadata=metadata
        ):
            log.warning("Credit event mirrored without an InsForge ledger row user=%s", user_id)
    except Exception as exc:
        log.warning("Credit ledger mirror failed user=%s: %s", user_id, exc)


async def _charge_profile(user_id: str, amount: int, charge_id: str, reason: str, surface: str) -> dict:
    from modules import supabase_client as sc

    sb = sc.get_supabase()
    if not sc.ensure_data_profile(user_id):
        return _failed("INSUFFICIENT_CREDITS")
    sc.normalize_new_free_tier_credits(user_id)
    try:
        result = sb.rpc("charge_credits", {
            "p_charge_id": charge_id, "p_user_id": user_id, "p_amount": amount,
            "p_reason": reason, "p_surface": surface,
        }).execute()
    except Exception as exc:
        if not _rpc_missing(exc):
            log.error("Credit charge failed user=%s: %s", user_id, exc)
            return _failed("CHARGE_FAILED")
        return await _charge_profile_legacy(user_id, amount)
    if result.data is None:
        return _failed("INSUFFICIENT_CREDITS")
    await _mirror(user_id, -amount, reason, f"charge:{charge_id}",
                  {"surface": surface, "charge_id": charge_id})
    return {"ok": True, "source": "profile", "remaining": int(result.data)}


async def _charge_profile_legacy(user_id: str, amount: int) -> dict:
    """Pre-migration path: one-credit debits, returning any partial debit."""
    from modules import supabase_client as sc

    charged = 0
    for _ in range(amount):
        if not await sc.deduct_credit(user_id):
            break
        charged += 1
    if charged == amount:
        return {"ok": True, "source": "profile_legacy", "remaining": None}
    if charged and await _credit_back_legacy(user_id, charged):
        await _mirror(user_id, charged, "partial_debit_reversal",
                      f"reversal:{uuid.uuid4().hex}", {"surface": "credit_service"})
    return _failed("INSUFFICIENT_CREDITS")


async def _credit_back_legacy(user_id: str, amount: int) -> bool:
    from modules import supabase_client as sc

    sb = sc.get_supabase()
    try:
        row = sb.table("profiles").select("credits_balance, credits_used").eq("id", user_id).single().execute().data
        sb.table("profiles").update({
            "credits_balance": int(row.get("credits_balance") or 0) + amount,
            "credits_used": max(int(row.get("credits_used") or 0) - amount, 0),
        }).eq("id", user_id).execute()
        return True
    except Exception as exc:
        log.error("Legacy credit refund failed user=%s amount=%s: %s", user_id, amount, exc)
        return False



def _track(user_id: str, event: str, props: dict, event_id: str, email: str | None = None) -> None:
    from modules.posthog_track import track_server_event
    track_server_event(user_id, event, props, event_id=event_id, email=email)


async def charge(user: dict, amount: int, *, reason: str, surface: str = "web") -> dict:
    """Reserve ``amount`` credits for one job.

    Returns ``{"ok": True, "charge": {...}}`` or ``{"ok": False, "error": ...}``
    where error is INSUFFICIENT_CREDITS, KEY_BUDGET_EXCEEDED, CHARGE_FAILED or
    SERVICE_DEGRADED.
    """
    from modules import supabase_client as sc

    amount = int(amount)
    if amount < 1:
        raise ValueError("credit amount must be positive")
    user_id = str(user["id"])
    charge_id = uuid.uuid4().hex
    record = {"charge_id": charge_id, "user_id": user_id, "amount": amount,
              "reason": reason, "surface": surface, "key_id": None, "refunded": 0}

    if not sc.get_supabase():
        if sc.supabase_required():
            return _failed("SERVICE_DEGRADED")
        return {"ok": True, "charge": {**record, "source": "dev"}}

    key_id = user.get("mcp_key_id") if user.get("auth_type") == "mcp_api_key" else None
    if key_id:
        from modules.insforge_client import (
            consume_mcp_credit, release_mcp_key_budget, reserve_mcp_key_budget,
        )
        period = datetime.now(timezone.utc).strftime("%Y-%m")
        if not await reserve_mcp_key_budget(key_id, amount):
            return _failed("KEY_BUDGET_EXCEEDED")
        record["key_id"] = key_id
        record["budget_period"] = period
        try:
            legacy_remaining = await consume_mcp_credit(key_id, amount, strict=True)
        except Exception:
            await release_mcp_key_budget(key_id, amount, period)
            return _failed("CHARGE_FAILED")
        if legacy_remaining is not None:
            return {"ok": True, "charge": {**record, "source": "mcp_account"}}

    result = await _charge_profile(user_id, amount, charge_id, reason, surface)
    if not result["ok"]:
        if key_id:
            await release_mcp_key_budget(key_id, amount, record["budget_period"])
        return result
    _track(user_id, "credits_charged", {"amount": amount, "reason": reason, "surface": surface},
           f"charge:{charge_id}", user.get("email"))
    return {"ok": True, "charge": {**record, "source": result["source"]},
            "remaining": result.get("remaining")}


async def refund(record: dict | None, *, reason: str, amount: int | None = None) -> int:
    """Return unrefunded credits of a charge to the account balance.

    Mutates ``record["refunded"]`` so repeated calls on the same job are
    no-ops. Returns the number of credits refunded by this call.
    """
    if not record or record.get("source") == "dev":
        return 0
    left = int(record["amount"]) - int(record.get("refunded") or 0)
    wanted = left if amount is None else min(int(amount), left)
    if wanted <= 0:
        return 0
    record["refunded"] = int(record.get("refunded") or 0) + wanted
    user_id = record["user_id"]
    refunded = 0
    try:
        if record["source"] == "profile":
            from modules.supabase_client import get_supabase
            result = get_supabase().rpc("refund_credit_charge", {
                "p_charge_id": record["charge_id"], "p_amount": wanted,
            }).execute()
            refunded = int(result.data or 0)
        elif record["source"] == "mcp_account":
            from modules.insforge_client import refund_mcp_credit
            if await refund_mcp_credit(record["key_id"], wanted):
                refunded = wanted
        elif await _credit_back_legacy(user_id, wanted):
            refunded = wanted
    except asyncio.CancelledError:
        record["refunded"] -= wanted
        raise
    except Exception as exc:
        log.error("Credit refund failed charge=%s: %s", record.get("charge_id"), exc)
    if refunded < wanted:
        record["refunded"] -= wanted - refunded
        if record["source"] == "profile":
            # A committed RPC may have lost its response, or a sibling may have
            # refunded this charge. Read the durable total; never credit twice.
            try:
                from modules.supabase_client import get_supabase
                row = (get_supabase().table("credit_charges")
                       .select("amount,refunded_amount").eq("id", record["charge_id"])
                       .eq("user_id", user_id).single().execute().data)
                if isinstance(row, dict) and int(row["amount"]) == int(record["amount"]):
                    total = int(row["refunded_amount"])
                    if int(record["refunded"]) <= total <= int(record["amount"]):
                        record["refunded"] = total
            except Exception:
                log.warning("Credit refund confirmation pending charge=%s", record.get("charge_id"))
    if refunded:
        _track(user_id, "credits_refunded", {"amount": refunded, "reason": reason,
                                             "surface": record.get("surface")},
               f"refund:{record['charge_id']}:{record['refunded']}")
        if record.get("key_id"):
            from modules.insforge_client import release_mcp_key_budget
            await release_mcp_key_budget(record["key_id"], refunded, record.get("budget_period"))
        if record["source"] != "mcp_account":
            await _mirror(user_id, refunded, reason,
                          f"refund:{record['charge_id']}:{record['refunded']}",
                          {"surface": record.get("surface"), "charge_id": record["charge_id"]})
    return refunded


async def get_balance(user: dict) -> dict:
    """``credits_balance`` is the largest job this caller can fund now.

    One job is paid from a single balance: MCP keys draw on the legacy MCP
    account first and otherwise on the account balance, so the two are not
    added together.
    """
    from modules.insforge_client import get_mcp_account_balance
    from modules.supabase_client import get_user_profile

    profile = await get_user_profile(str(user["id"])) or {}
    account = max(0, int(profile.get("credits_balance") or 0))
    legacy_mcp = await get_mcp_account_balance(str(user["id"]))
    spendable = max(account, legacy_mcp) if user.get("auth_type") == "mcp_api_key" else account
    return {
        "credits_balance": spendable,
        "account_credits": account,
        "legacy_mcp_credits": legacy_mcp,
        "plan_type": profile.get("plan_type") or "free",
    }


async def list_usage(user: dict, limit: int = 50) -> list[dict]:
    from modules.insforge_client import list_account_credit_events

    rows = await list_account_credit_events(str(user["id"]), limit)
    return [
        {
            "delta": row.get("delta"),
            "reason": row.get("reason"),
            "surface": (row.get("metadata") or {}).get("surface"),
            "charge_id": (row.get("metadata") or {}).get("charge_id"),
            "created_at": row.get("created_at"),
        }
        for row in rows
    ]


async def used_free_preview(user: dict) -> bool:
    """One growth-plan preview per account; a preview whose charge was refunded (for any reason) does not count."""
    from modules.insforge_client import list_account_credit_events
    from modules.report_v2.service import PREVIEW_DEBIT

    user_id = str(user["id"])
    debits = await list_account_credit_events(user_id, 200, reason=PREVIEW_DEBIT)
    ids = [cid for cid in ((r.get("metadata") or {}).get("charge_id") for r in debits) if cid]
    if len(ids) < len(debits):
        return True
    if not ids:
        return False
    refunds = await list_account_credit_events(user_id, 200, charge_ids=ids)
    refunded = {(r.get("metadata") or {}).get("charge_id") for r in refunds if (r.get("delta") or 0) > 0}
    return any(cid not in refunded for cid in ids)
