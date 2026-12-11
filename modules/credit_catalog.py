"""Credit prices for every billable AnyRival task, shared by web, API and MCP.

One account balance pays for all surfaces. Prices are expressed in credits
(list value CREDIT_USD each). ``ANALOOK_CREDIT_PRICING=v2`` switches charges
from the legacy per-report prices to the v2 catalogue; until then the
legacy amounts stay in force so existing balances keep their meaning.
"""
from __future__ import annotations

import os

CREDIT_USD = 0.10

# task -> (v2 credits, legacy credits or None when the task is new in v2,
#          available on the current engine)
_TASKS: dict[str, dict] = {
    "quick_scan": {"credits": 15, "legacy": 1, "available": True,
                   "requires": ["competitor_url"]},
    "run_growth_audit": {"credits": 110, "legacy": 10, "available": True,
                         "requires": ["own_url"]},
    "diagnose_oss_repo": {"credits": 60, "legacy": None, "available": True,
                          "requires": ["github_repo"]},
    "run_growth_plan": {"credits": 250, "legacy": None, "available": False,
                        "requires": ["own_url", "competitor_urls(1-3)"]},
    "seo_snapshot": {"credits": 10, "legacy": None, "available": False,
                     "requires": ["url"]},
    "social_deep_dive": {"credits": 10, "legacy": None, "available": False,
                         "requires": ["account"]},
    "geo_visibility": {"credits": 6, "legacy": None, "available": False,
                       "requires": ["url"]},
    "traffic_sources": {"credits": 25, "legacy": None, "available": False,
                        "requires": ["url"], "per": "domain"},
    "page_screenshots": {"credits": 1, "legacy": None, "available": False,
                         "requires": ["url"], "per": "page"},
}

# MCP analyze_competitor runs the quick scan, so it is quoted at the same price.
_TASKS["analyze_competitor"] = {**_TASKS["quick_scan"], "alias_of": "quick_scan"}

# The current competitor report engine is sold as the v2 quick scan.
LEGACY_REPORT_TASK = "quick_scan"

MAX_GROWTH_PLAN_COMPETITORS = 3
MAX_SCREENSHOT_PAGES = 20

TOPUP_PACKS = (
    {"usd": 15, "credits": 150},
    {"usd": 30, "credits": 330},
    {"usd": 100, "credits": 1150},
    {"usd": 300, "credits": 3600},
)

# Retired packs still credit checkouts that were opened before they were removed.
RETIRED_TOPUP_PACKS = (
    {"usd": 10, "credits": 100},
)

# One report bought on its own. The grant equals the task price, so the job starts or unlocks right after payment.
# ``less``: credits already paid for the free preview of the same plan.
ONE_OFF_PURCHASES = {
    "audit_once": {"usd": 10, "task": "run_growth_audit"},
    "plan_unlock": {"usd": 15, "task": "run_growth_plan", "less": "quick_scan"},
}

SUBSCRIPTIONS = {
    "pro": {"usd_per_month": 29, "credits_per_month": 350},
    "team": {"usd_per_month": 99, "credits_per_month": 1000, "seats": 5},
}

REFUND_POLICY = (
    "Credits are reserved when a job starts. A job that fails is refunded "
    "in full automatically. Reading reports, status, balance and usage is free."
)


def pricing_version() -> str:
    return "v2" if os.environ.get("ANALOOK_CREDIT_PRICING", "").strip().lower() == "v2" else "legacy"


def report_v2_mode() -> str:
    """off (default) | internal (allow-listed accounts) | on (everyone)."""
    mode = os.environ.get("ANALOOK_REPORT_V2", "").strip().lower()
    return mode if mode in ("internal", "on") else "off"


def known_task(task: str) -> bool:
    return task in _TASKS


def task_credits(task: str, *, pages: int = 1) -> int:
    """Credits charged for one run of ``task`` under the active pricing."""
    spec = _TASKS[task]
    if pricing_version() == "legacy" and spec["legacy"] is not None:
        return int(spec["legacy"])
    credits = int(spec["credits"])
    if spec.get("per") == "page":
        credits *= max(1, min(int(pages or 1), MAX_SCREENSHOT_PAGES))
    return credits


def one_off_credits(plan: str) -> int:
    spec = ONE_OFF_PURCHASES[plan]
    return task_credits(spec["task"]) - (task_credits(spec["less"]) if spec.get("less") else 0)


def estimate(task: str, *, competitors: int = 0, pages: int = 1) -> dict:
    """Quote a task before running it. Never charges."""
    if task not in _TASKS:
        return {"error": "UNKNOWN_TASK", "tasks": sorted(_TASKS)}
    spec = _TASKS[task]
    if task == "run_growth_plan" and not 1 <= int(competitors or 0) <= MAX_GROWTH_PLAN_COMPETITORS:
        return {
            "error": "INVALID_ARGUMENT",
            "hint": f"run_growth_plan needs 1-{MAX_GROWTH_PLAN_COMPETITORS} competitors",
        }
    credits = task_credits(task, pages=pages)
    return {
        "task": task,
        "credits": credits,
        "list_price_usd": round(credits * CREDIT_USD, 2),
        "available": bool(spec["available"]) or (task == "run_growth_plan" and report_v2_mode() == "on"),
        "requires": list(spec["requires"]),
        **({"alias_of": spec["alias_of"]} if spec.get("alias_of") else {}),
        "pricing_version": pricing_version(),
        "refund_policy": REFUND_POLICY,
    }


def catalogue() -> dict:
    return {
        "credit_usd": CREDIT_USD,
        "pricing_version": pricing_version(),
        "tasks": {name: estimate(name, competitors=1) for name in _TASKS},
        "topup_packs": list(TOPUP_PACKS),
        "one_off": {k: {"usd": v["usd"], "task": v["task"]} for k, v in ONE_OFF_PURCHASES.items()},
        "subscriptions": SUBSCRIPTIONS,
        "refund_policy": REFUND_POLICY,
    }
