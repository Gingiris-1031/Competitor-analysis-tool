"""Server-only InsForge REST client for AnyRival's staged migration.

When SUPABASE_DATA_URL and SUPABASE_DATA_SERVICE_KEY are configured, business
REST/RPC requests use the new Supabase project; token verification continues
to use the legacy identity provider. Partial data configuration fails closed.

Without that explicit configuration, InsForge is primary for reports, scorecards, MCP keys/accounts and
shared internal cache. Legacy account profiles and credit events are mirrored
here for reconciliation, while Supabase remains the temporary authority for
browser auth, subscriptions and credit balances. Never expose the project API
key or these table endpoints directly to browsers.

表结构与 Supabase 版一致（id TEXT 主键存分享 hash），已用 CLI 建好：
  npx @insforge/cli db query "CREATE TABLE scorecards (id TEXT PRIMARY KEY, ...)"
运行时用项目 **api_key（admin，server-only）** 作 Bearer，绕过 RLS 读写。

InsForge REST（docs.insforge.dev，已实测 201/200/204 通过）：
  {POST,GET,PATCH,DELETE} {BASE}/api/database/records/{table}
  header: Authorization: Bearer <api_key>；PostgREST 风格 ?col=eq.val
  插入 body 为「行数组」；Prefer: return=representation 回传行
"""
from __future__ import annotations

import logging
import os
import hashlib
import secrets
from datetime import datetime, timezone, timedelta
from typing import Optional

import httpx

log = logging.getLogger("insforge")

TABLE = "scorecards"
REPORTS_TABLE = "reports"
MCP_KEYS_TABLE = "mcp_api_keys"
MCP_ACCOUNTS_TABLE = "mcp_accounts"
ACCOUNT_PROFILES_TABLE = "account_profiles"
ACCOUNT_CREDIT_LEDGER_TABLE = "account_credit_ledger"
INTERNAL_CACHE_TABLE = "internal_cache"
_TIMEOUT = httpx.Timeout(15.0)


def enabled() -> bool:
    """设了 URL + key 才启用 InsForge 后端。"""
    from .supabase_client import separate_data_backend
    if separate_data_backend():
        return bool(os.environ.get('SUPABASE_DATA_URL', '').strip()
                    and os.environ.get('SUPABASE_DATA_SERVICE_KEY', '').strip())
    return bool(os.environ.get("INSFORGE_URL", "").strip()
                and os.environ.get("INSFORGE_API_KEY", "").strip())


def _base() -> str:
    return os.environ.get("INSFORGE_URL", "").strip().rstrip("/")


def _key() -> str:
    return os.environ.get("INSFORGE_API_KEY", "").strip()


def _records_url(table: str = TABLE) -> str:
    from .supabase_client import separate_data_backend
    if separate_data_backend():
        if not enabled():
            raise RuntimeError('Incomplete Supabase data backend configuration')
        return os.environ['SUPABASE_DATA_URL'].strip().rstrip('/') + '/rest/v1/' + table
    return f"{_base()}/api/database/records/{table}"


def _rpc_url(name: str) -> str:
    from .supabase_client import separate_data_backend
    if separate_data_backend():
        if not enabled():
            raise RuntimeError('Incomplete Supabase data backend configuration')
        return os.environ['SUPABASE_DATA_URL'].strip().rstrip('/') + '/rest/v1/rpc/' + name
    return f"{_base()}/api/database/rpc/{name}"


def reports_dual_write_enabled() -> bool:
    """Legacy compatibility switch retained for older deployments."""
    return enabled() and (os.environ.get("INSFORGE_REPORTS_DUAL_WRITE") or "").lower() in {
        "1", "true", "yes", "on"
    }


def auth_rollout_mode() -> str:
    """Return the explicitly configured InsForge Auth rollout mode.

    ``off`` is the fail-safe default. ``canary`` permits only addresses in
    ANALOOK_INSFORGE_AUTH_CANARY_EMAILS, while ``all`` enables the bridge for
    every verified identity.
    """
    mode = (os.environ.get("ANALOOK_INSFORGE_AUTH_ROLLOUT") or "off").strip().lower()
    return mode if mode in {"off", "canary", "all"} else "off"


def identity_linking_allowed(email: str) -> bool:
    mode = auth_rollout_mode()
    if mode == "all":
        return True
    if mode != "canary":
        return False
    normalized = (email or "").strip().lower()
    allowed = {
        item.strip().lower()
        for item in (os.environ.get("ANALOOK_INSFORGE_AUTH_CANARY_EMAILS") or "").split(",")
        if item.strip()
    }
    return bool(normalized and normalized in allowed)


def _headers(write: bool = False) -> dict:
    from .supabase_client import separate_data_backend
    if separate_data_backend():
        if not enabled():
            raise RuntimeError('Incomplete Supabase data backend configuration')
        key = os.environ['SUPABASE_DATA_SERVICE_KEY'].strip()
        h = {'apikey': key}
        if not key.startswith('sb_secret_'):
            h['Authorization'] = 'Bearer ' + key
    else:
        h = {"Authorization": f"Bearer {_key()}"}
    if write:
        h["Content-Type"] = "application/json"
        h["Prefer"] = "return=representation"
    return h


async def verify_user_token(token: str) -> Optional[dict]:
    """Verify an InsForge user access token and return only safe identity fields."""
    if not _base() or not token:
        return None
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            resp = await c.get(
                f"{_base()}/api/auth/sessions/current",
                headers={"Authorization": f"Bearer {token}"},
            )
            if resp.status_code >= 300:
                return None
            user = (resp.json() or {}).get("user") or {}
            # Linking by email is safe only when InsForge itself confirms the
            # address. Keep this server-side guard even though production Auth
            # currently requires email verification.
            email_verified = user.get("email_verified")
            if email_verified is None:
                email_verified = user.get("emailVerified")
            if not user.get("id") or email_verified is not True:
                return None
            return {
                "id": str(user["id"]),
                "email": user.get("email") or "",
                "email_verified": True,
            }
    except Exception as e:
        log.debug("InsForge user token verification failed: %s", e)
        return None


async def link_insforge_identity(user: dict) -> Optional[dict]:
    """Resolve a verified InsForge user to its legacy AnyRival account.

    Identity creation remains entirely in InsForge Auth. This function only
    links an already verified identity to a pre-existing account with the same
    normalized email, via a server-only, conflict-safe database RPC. It never
    trusts a browser-supplied email or accepts an unverified token.
    """
    if not enabled() or not user or user.get("email_verified") is not True:
        return None
    user_id = str(user.get("id") or "").strip()
    email = str(user.get("email") or "").strip().lower()
    if not user_id or not email or not identity_linking_allowed(email):
        return None
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            resp = await c.post(
                _rpc_url("link_insforge_identity"),
                json={"p_insforge_user_id": user_id, "p_email": email},
                headers=_headers(write=True),
            )
            if resp.status_code >= 300:
                # Do not log email or bearer material. A conflict is expected
                # for a suspicious/mismatched identity and must fail closed.
                log.warning("InsForge identity link rejected status=%s", resp.status_code)
                return None
            legacy_user_id = resp.json()
            if not legacy_user_id:
                return None
            return {
                "id": str(legacy_user_id),
                "email": email,
                "insforge_user_id": user_id,
            }
    except Exception as e:
        log.warning("InsForge identity link failed: %s", e)
        return None


async def get_public_report_gallery_rows() -> list[dict]:
    """Read the lightweight public-report projection from InsForge only.

    The SQL function intentionally exposes no report JSON or owner data. It is
    callable only with the server's project-admin key, so a public browser
    never gains direct access to the base reports table during the migration.
    """
    if not enabled():
        return []
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            resp = await c.post(
                _rpc_url("public_report_gallery_rows"), json={},
                headers=_headers(write=True),
            )
            if resp.status_code >= 300:
                log.warning("InsForge public-report projection failed status=%s", resp.status_code)
                return []
            rows = resp.json() or []
            return rows if isinstance(rows, list) else []
    except Exception as e:
        log.warning("InsForge public-report projection failed: %s", e)
        return []


async def get_internal_cache(cache_key: str) -> Optional[dict]:
    """Return a fresh server-only cache value, or ``None`` on a miss/error."""
    if not enabled() or not cache_key:
        return None
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            resp = await c.get(
                _records_url(INTERNAL_CACHE_TABLE),
                params={"cache_key": f"eq.{cache_key}", "limit": 1},
                headers=_headers(),
            )
            if resp.status_code >= 300:
                return None
            rows = resp.json() or []
            row = rows[0] if isinstance(rows, list) and rows else None
            if not row or not row.get("expires_at"):
                return None
            expires_at = datetime.fromisoformat(row["expires_at"].replace("Z", "+00:00"))
            if expires_at <= datetime.now(timezone.utc):
                return None
            value = row.get("value")
            return value if isinstance(value, dict) else None
    except Exception as e:
        log.debug("InsForge internal-cache read failed: %s", e)
        return None


async def set_internal_cache(cache_key: str, value: dict, ttl_seconds: int) -> bool:
    """Best-effort shared cache write. Cache failures never affect requests."""
    if not enabled() or not cache_key or not isinstance(value, dict):
        return False
    expires_at = (datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)).isoformat()
    row = {"cache_key": cache_key, "value": value, "expires_at": expires_at}
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            # Patch first avoids delete/reinsert gaps for readers on another
            # machine. A concurrent first writer may still win; then POST will
            # conflict harmlessly and the request remains a cache miss.
            patch = await c.patch(
                _records_url(INTERNAL_CACHE_TABLE),
                params={"cache_key": f"eq.{cache_key}"}, json=row,
                headers=_headers(write=True),
            )
            if patch.status_code < 300 and patch.json():
                return True
            created = await c.post(
                _records_url(INTERNAL_CACHE_TABLE), json=[row], headers=_headers(write=True),
            )
            return created.status_code < 300
    except Exception as e:
        log.debug("InsForge internal-cache write failed: %s", e)
        return False


async def claim_internal_cache(cache_key: str, value: dict, ttl_seconds: int) -> bool:
    """Insert-only write: True for exactly one caller per key, False if the key exists or storage failed."""
    if not enabled() or not cache_key or not isinstance(value, dict):
        return False
    expires_at = (datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)).isoformat()
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            resp = await c.post(_records_url(INTERNAL_CACHE_TABLE),
                                json=[{"cache_key": cache_key, "value": value, "expires_at": expires_at}],
                                headers=_headers(write=True))
            return resp.status_code < 300
    except Exception as e:
        log.debug("InsForge internal-cache claim failed: %s", e)
        return False


async def list_locked_previews(created_from: str, created_to: str, limit: int = 100) -> list[dict]:
    """Growth-plan previews still waiting to be unlocked, created in [created_from, created_to], oldest first."""
    if not enabled():
        return []
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            resp = await c.get(
                _records_url(REPORTS_TABLE),
                params={"report->report_v2->>status": "eq.locked", "report->report_v2->>preview": "eq.true",
                        "and": f"(created_at.gte.{created_from},created_at.lte.{created_to})",
                        "select": "id,user_id,created_at,report", "order": "created_at.asc", "limit": limit},
                headers=_headers(),
            )
            return (resp.json() or []) if resp.status_code < 300 else []
    except Exception as e:
        log.error("locked preview list exception: %s", e)
        return []


async def save_scorecard(card_hash, user_id, domain, category,
                         inputs, result, competitors=None,
                         is_public=True, unlocked=False) -> bool:
    """upsert 一张评分卡到 InsForge。先删同 id 再插（简化 v1 幂等，无原生 upsert）。"""
    row = {
        "id":          card_hash,
        "user_id":     user_id,
        "domain":      domain,
        "category":    category,
        "inputs":      inputs or {},
        "result":      result or {},
        "competitors": competitors or [],
        "is_public":   bool(is_public),
        "unlocked":    bool(unlocked),
    }
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            await c.delete(_records_url(), params={"id": f"eq.{card_hash}"},
                           headers=_headers())
            resp = await c.post(_records_url(), json=[row], headers=_headers(write=True))
            if resp.status_code >= 300:
                log.error("InsForge 评分卡写入失败 hash=%s status=%s body=%s",
                          card_hash, resp.status_code, resp.text[:300])
                return False
        return True
    except Exception as e:
        log.error("InsForge 评分卡写入异常 hash=%s: %s", card_hash, e)
        return False


async def get_scorecard(card_hash: str) -> Optional[dict]:
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            resp = await c.get(_records_url(),
                               params={"id": f"eq.{card_hash}", "limit": 1},
                               headers=_headers())
            if resp.status_code >= 300:
                log.error("InsForge 评分卡读取失败 hash=%s status=%s", card_hash, resp.status_code)
                return None
            rows = resp.json() or []
            return rows[0] if rows else None
    except Exception as e:
        log.error("InsForge 评分卡读取异常 hash=%s: %s", card_hash, e)
        return None


async def mark_scorecard_unlocked(card_hash: str) -> bool:
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            resp = await c.patch(_records_url(),
                                 params={"id": f"eq.{card_hash}"},
                                 json={"unlocked": True},
                                 headers=_headers(write=True))
            if resp.status_code >= 300:
                log.error("InsForge 评分卡解锁失败 hash=%s status=%s", card_hash, resp.status_code)
                return False
        return True
    except Exception as e:
        log.error("InsForge 评分卡解锁异常 hash=%s: %s", card_hash, e)
        return False


async def mirror_report(
    job_id: str, user_id: str | None, url: str, product_name: str,
    report: dict, markdown: str, is_public: bool, status: str = "completed",
    created_at: str | None = None,
) -> bool:
    """Best-effort reports mirror; never replaces the Supabase primary write."""
    if not reports_dual_write_enabled():
        return False
    return await save_report(job_id, user_id, url, product_name, report, markdown, is_public, status, created_at)


async def save_report(
    job_id: str, user_id: str | None, url: str, product_name: str,
    report: dict, markdown: str, is_public: bool, status: str = "completed",
    created_at: str | None = None,
) -> bool:
    """Persist a report in InsForge. The server is the only database caller."""
    if not enabled():
        return False
    row = {
        "id": job_id, "user_id": user_id, "url": url,
        "product_name": product_name or "", "report": report or {},
        "markdown": markdown or "", "is_public": bool(is_public),
        "status": status if status in {"running", "completed", "failed"} else "completed",
    }
    if created_at:
        row["created_at"] = created_at
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            # Do not use delete-then-insert here. A deploy, SSH disconnect, or
            # request timeout between those calls would make a previously
            # migrated report disappear from InsForge. Read once, PATCH an
            # existing row, and only INSERT when its immutable ID is absent.
            existing = await c.get(
                _records_url(REPORTS_TABLE),
                params={"id": f"eq.{job_id}", "select": "id", "limit": 1},
                headers=_headers(),
            )
            if existing.status_code >= 300:
                log.error("InsForge report lookup failed job=%s status=%s", job_id, existing.status_code)
                return False
            if existing.json() or []:
                resp = await c.patch(
                    _records_url(REPORTS_TABLE), params={"id": f"eq.{job_id}"},
                    # Backfill passes the original source timestamp. Normal
                    # runtime saves omit it and retain the database default.
                    json=row, headers=_headers(write=True),
                )
            else:
                resp = await c.post(_records_url(REPORTS_TABLE), json=[row], headers=_headers(write=True))
            if resp.status_code >= 300:
                log.error("InsForge report save failed job=%s status=%s", job_id, resp.status_code)
                return False
        return True
    except Exception as e:
        log.error("InsForge report save exception job=%s: %s", job_id, e)
        return False


async def snapshot_report_v2(job_id: str, user_id: str, url: str, name: str, report: dict,
                             owner: str) -> Optional[bool]:
    """Write a running v2 job only while `owner` holds it.

    True = written, False = another machine has claimed the job, None = storage unavailable.
    """
    from .supabase_client import separate_data_backend
    if not enabled():
        return None
    if not separate_data_backend():
        return True if await save_report(job_id, user_id, url, name, report, "", False, "running") else None
    row = {"id": job_id, "user_id": user_id, "url": url, "product_name": name or "", "report": report,
           "markdown": "", "is_public": False, "status": "running"}
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            resp = await c.patch(
                _records_url(REPORTS_TABLE),
                params={"id": f"eq.{job_id}", "or": f"(report->>owner.eq.{owner},report->>owner.is.null)"},
                json=row, headers=_headers(write=True),
            )
            if resp.status_code >= 300:
                return None
            if resp.json():
                return True
            resp = await c.post(_records_url(REPORTS_TABLE), json=[row], headers=_headers(write=True))
            if resp.status_code == 409:
                return False
            return True if resp.status_code < 300 else None
    except Exception as e:
        log.error("report_v2 snapshot exception job=%s: %s", job_id, e)
        return None


async def list_running_report_v2() -> list[dict]:
    """Running v2 jobs that carry enough state to be resumed on another machine."""
    from .supabase_client import separate_data_backend
    if not enabled() or not separate_data_backend():
        return []
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            resp = await c.get(
                _records_url(REPORTS_TABLE),
                params={"status": "eq.running", "report->resume": "not.is.null",
                        "select": "id,user_id,report", "limit": 50},
                headers=_headers(),
            )
            return (resp.json() or []) if resp.status_code < 300 else []
    except Exception as e:
        log.error("report_v2 running list exception: %s", e)
        return []


async def claim_report_v2(job_id: str, old_owner: str, report: dict) -> bool:
    """Take over a running v2 job; only one machine can win because the old owner must still match."""
    from .supabase_client import separate_data_backend
    if not enabled() or not separate_data_backend() or not old_owner:
        return False
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            resp = await c.patch(
                _records_url(REPORTS_TABLE),
                params={"id": f"eq.{job_id}", "status": "eq.running", "report->>owner": f"eq.{old_owner}"},
                json={"report": report}, headers=_headers(write=True),
            )
            return resp.status_code < 300 and bool(resp.json())
    except Exception as e:
        log.error("report_v2 claim exception job=%s: %s", job_id, e)
        return False


async def find_report_v2(url: str, since_iso: str, owners: list[str], limit: int = 20) -> list[dict]:
    """Completed v2 reports owned by ``owners`` for one product URL created after ``since_iso``, newest first."""
    if not enabled() or not owners:
        return []
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            resp = await c.get(
                _records_url(REPORTS_TABLE),
                params={"url": f"eq.{url}", "status": "eq.completed", "report->report_v2": "not.is.null",
                        "user_id": f"in.({','.join(owners)})",
                        "created_at": f"gte.{since_iso}", "select": "id,report,created_at",
                        "order": "created_at.desc", "limit": limit},
                headers=_headers(),
            )
            return (resp.json() or []) if resp.status_code < 300 else []
    except Exception as e:
        log.error("report_v2 cache lookup exception url=%s: %s", url, e)
        return []


async def get_report_record(job_id: str) -> Optional[dict]:
    """Return a report plus access metadata. Never expose this REST call to clients."""
    if not enabled():
        return None
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            resp = await c.get(
                _records_url(REPORTS_TABLE),
                params={"id": f"eq.{job_id}", "limit": 1}, headers=_headers(),
            )
            if resp.status_code >= 300:
                log.error("InsForge report read failed job=%s status=%s", job_id, resp.status_code)
                return None
            rows = resp.json() or []
            return rows[0] if rows else None
    except Exception as e:
        log.error("InsForge report read exception job=%s: %s", job_id, e)
        return None


async def update_report_extras(job_id: str, extras: dict) -> bool:
    """Store owner settings (share link, translations) next to a report without touching its content."""
    record = await get_report_record(job_id)
    if not record:
        return False
    report = dict(record.get("report") or {})
    report["extras"] = extras
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            resp = await c.patch(_records_url(REPORTS_TABLE), params={"id": f"eq.{job_id}"},
                                 json={"report": report}, headers=_headers(write=True))
            return resp.status_code < 300
    except Exception as e:
        log.error("InsForge report extras update exception job=%s: %s", job_id, e)
        return False


def get_report_record_sync(job_id: str) -> Optional[dict]:
    """Small sync bridge for existing FastAPI routes that predate InsForge."""
    if not enabled():
        return None
    try:
        with httpx.Client(timeout=httpx.Timeout(4.0)) as c:
            resp = c.get(
                _records_url(REPORTS_TABLE),
                params={"id": f"eq.{job_id}", "limit": 1}, headers=_headers(),
            )
            if resp.status_code >= 300:
                return None
            rows = resp.json() or []
            return rows[0] if rows else None
    except Exception as e:
        log.error("InsForge report sync read exception job=%s: %s", job_id, e)
        return None


_REPORT_LIST_FIELDS = (
    "id,url,product_name,created_at,status,"
    "v2_status:report->report_v2->>status,kind:report->report_v2->>kind,lang:report->report_v2->>lang,"
    "score:report->report_v2->>score,preview:report->report_v2->>preview,"
    "converted:report->report_v2->>converted,charge_id:report->>charge_id"
)


async def list_reports_for_user(user_id: str, limit: int = 50, *, offset: int = 0,
                                all_statuses: bool = False) -> list[dict]:
    """Newest first. ``all_statuses`` adds running and failed jobs plus the v2 type and status (account page).

    Pages are 50 rows; callers ask for 51 to learn whether another page exists.
    """
    if not enabled() or not user_id:
        return []
    params = {
        "user_id": f"eq.{user_id}",
        "status": "in.(completed,running,failed)" if all_statuses else "eq.completed",
        "select": _REPORT_LIST_FIELDS if all_statuses else "id,url,product_name,created_at,status",
        "order": "created_at.desc", "limit": min(max(int(limit), 1), 51), "offset": max(int(offset), 0),
    }
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            resp = await c.get(_records_url(REPORTS_TABLE), params=params, headers=_headers())
            return resp.json() if resp.status_code < 300 else []
    except Exception as e:
        log.error("InsForge report list exception user=%s: %s", user_id, e)
        return []


async def save_account_profile(profile: dict) -> bool:
    """Upsert the private Supabase-account mirror during the staged cutover.

    `legacy_user_id` deliberately remains the key until the user has completed
    an InsForge password reset or OAuth sign-in and can be linked safely.
    """
    if not enabled() or not profile.get("id") or not profile.get("email"):
        return False
    row = {
        "legacy_user_id": str(profile["id"]),
        "email": str(profile["email"]).strip().lower(),
        "plan_type": str(profile.get("plan_type") or "free"),
        "credits_balance": max(0, int(profile.get("credits_balance") or 0)),
        "credits_used": max(0, int(profile.get("credits_used") or 0)),
        "credits_monthly_quota": max(0, int(profile.get("credits_monthly_quota") or 0)),
        "reports_public_default": bool(profile.get("reports_public_default", True)),
        "referral_source": profile.get("referral_source") or None,
        "source_created_at": profile.get("created_at") or None,
        "source_updated_at": profile.get("updated_at") or None,
    }
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            existing = await c.get(
                _records_url(ACCOUNT_PROFILES_TABLE),
                params={"legacy_user_id": f"eq.{row['legacy_user_id']}", "select": "legacy_user_id", "limit": 1},
                headers=_headers(),
            )
            if existing.status_code >= 300:
                log.error("InsForge account profile lookup failed user=%s status=%s", row["legacy_user_id"], existing.status_code)
                return False
            if existing.json() or []:
                resp = await c.patch(
                    _records_url(ACCOUNT_PROFILES_TABLE),
                    params={"legacy_user_id": f"eq.{row['legacy_user_id']}"},
                    json=row, headers=_headers(write=True),
                )
            else:
                resp = await c.post(
                    _records_url(ACCOUNT_PROFILES_TABLE), json=[row], headers=_headers(write=True),
                )
                if resp.status_code == 409:
                    # A concurrent request created the mirror first; update it instead.
                    resp = await c.patch(
                        _records_url(ACCOUNT_PROFILES_TABLE),
                        params={"legacy_user_id": f"eq.{row['legacy_user_id']}"},
                        json=row, headers=_headers(write=True),
                    )
            if resp.status_code >= 300:
                log.error("InsForge account profile save failed user=%s status=%s", row["legacy_user_id"], resp.status_code)
                return False
        return True
    except Exception as e:
        log.error("InsForge account profile save exception user=%s: %s", profile.get("id"), e)
        return False


async def record_account_credit_event(
    profile: dict,
    delta: int,
    reason: str,
    *,
    source_event_id: str | None = None,
    metadata: dict | None = None,
) -> bool:
    """Mirror a credit mutation to the append-only InsForge ledger.

    Supabase remains the temporary balance authority during the auth cutover,
    so this is deliberately called *after* its successful mutation. Metadata
    must be operational only: never include emails, bearer tokens, URLs, or
    report contents.
    """
    result = await insert_account_credit_event(
        profile, delta, reason, source_event_id=source_event_id, metadata=metadata
    )
    return result != "failed"


async def insert_account_credit_event(
    profile: dict,
    delta: int,
    reason: str,
    *,
    source_event_id: str | None = None,
    metadata: dict | None = None,
) -> str:
    """Write one ledger row; returns "inserted", "duplicate" (same source id) or "failed"."""
    if not enabled() or not profile.get("id") or not profile.get("email") or not delta:
        return "failed"
    if not await save_account_profile(profile):
        return "failed"
    row = {
        "legacy_user_id": str(profile["id"]),
        "delta": int(delta),
        "reason": str(reason)[:80],
        "metadata": metadata or {},
    }
    if source_event_id:
        row["source_event_id"] = str(source_event_id)[:200]
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            resp = await c.post(
                _records_url(ACCOUNT_CREDIT_LEDGER_TABLE), json=[row], headers=_headers(write=True)
            )
            # Retried webhook/promo events carry the same source id; an existing
            # ledger row means the desired immutable event is already present.
            if resp.status_code == 409 and source_event_id:
                return "duplicate"
            if resp.status_code >= 300:
                log.error("InsForge credit ledger write failed reason=%s status=%s", reason, resp.status_code)
                return "failed"
        return "inserted"
    except Exception as e:
        log.error("InsForge credit ledger write exception reason=%s: %s", reason, e)
        return "failed"


async def list_credit_events(reasons: tuple[str, ...], limit: int = 5000) -> list[dict] | None:
    """Ledger rows with the given reasons (user and time only); None when the read fails."""
    if not enabled():
        return None
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            resp = await c.get(
                _records_url(ACCOUNT_CREDIT_LEDGER_TABLE),
                params={"reason": f"in.({','.join(reasons)})", "select": "legacy_user_id,created_at",
                        "order": "created_at.asc", "limit": limit},
                headers=_headers(),
            )
            return (resp.json() or []) if resp.status_code < 300 else None
    except Exception as e:
        log.error("credit ledger read exception: %s", e)
        return None


async def delete_account_credit_event(source_event_id: str) -> bool:
    """Remove a claim row whose balance mutation failed, so the payment can be retried."""
    if not enabled() or not source_event_id:
        return False
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            resp = await c.delete(
                _records_url(ACCOUNT_CREDIT_LEDGER_TABLE),
                params={"source_event_id": f"eq.{str(source_event_id)[:200]}"},
                headers=_headers(write=True),
            )
            if resp.status_code >= 300:
                log.error("InsForge credit claim release failed source=%s status=%s", source_event_id, resp.status_code)
                return False
        return True
    except Exception as e:
        log.error("InsForge credit claim release exception source=%s: %s", source_event_id, e)
        return False


def _key_hash(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


async def create_mcp_api_key(owner_id: str, name: str, initial_credits: int = 3) -> Optional[dict]:
    """Create a one-time-display MCP key and its account credit ledger."""
    if not enabled() or not owner_id:
        return None
    raw_key = "anl_mcp_" + secrets.token_urlsafe(32)
    prefix = raw_key[:20]
    key_id = secrets.token_hex(16)
    row = {
        "id": key_id, "owner_id": owner_id, "name": (name or "MCP key")[:80],
        "key_prefix": prefix, "secret_hash": _key_hash(raw_key),
        "scopes": ["analysis:read", "analysis:write"],
    }
    account = {"owner_id": owner_id, "credits_balance": max(0, int(initial_credits))}
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            # An account is created once per owner; ignore a duplicate response.
            account_resp = await c.post(_records_url(MCP_ACCOUNTS_TABLE), json=[account], headers=_headers(write=True))
            if account_resp.status_code >= 300 and account_resp.status_code != 409:
                log.error("InsForge MCP account create failed owner=%s status=%s", owner_id, account_resp.status_code)
                return None
            resp = await c.post(_records_url(MCP_KEYS_TABLE), json=[row], headers=_headers(write=True))
            if resp.status_code >= 300:
                log.error("InsForge MCP key create failed owner=%s status=%s", owner_id, resp.status_code)
                return None
        return {"id": key_id, "key": raw_key, "prefix": prefix, "name": row["name"]}
    except Exception as e:
        log.error("InsForge MCP key create exception owner=%s: %s", owner_id, e)
        return None


async def resolve_mcp_api_key(raw_key: str) -> Optional[dict]:
    """Validate a bearer key without logging it; update last-used best-effort."""
    if not enabled() or not raw_key.startswith("anl_mcp_"):
        return None
    prefix = raw_key[:20]
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            resp = await c.get(
                _records_url(MCP_KEYS_TABLE), params={"key_prefix": f"eq.{prefix}", "limit": 1}, headers=_headers(),
            )
            if resp.status_code >= 300:
                return None
            rows = resp.json() or []
            if not rows:
                return None
            row = rows[0]
            if row.get("revoked_at") or row.get("expires_at"):
                return None
            if not secrets.compare_digest(str(row.get("secret_hash") or ""), _key_hash(raw_key)):
                return None
            await c.patch(
                _records_url(MCP_KEYS_TABLE), params={"id": f"eq.{row['id']}"},
                json={"last_used_at": datetime.now(timezone.utc).isoformat()}, headers=_headers(write=True),
            )
            return row
    except Exception as e:
        log.error("InsForge MCP key resolve exception: %s", e)
        return None


async def list_mcp_api_keys(owner_id: str) -> list[dict]:
    if not enabled() or not owner_id:
        return []
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            resp = await c.get(
                _records_url(MCP_KEYS_TABLE),
                params={
                    "owner_id": f"eq.{owner_id}",
                    "select": "id,name,key_prefix,scopes,expires_at,revoked_at,last_used_at,created_at",
                    "order": "created_at.desc", "limit": 50,
                }, headers=_headers(),
            )
            return resp.json() if resp.status_code < 300 else []
    except Exception as e:
        log.error("InsForge MCP key list exception owner=%s: %s", owner_id, e)
        return []


async def revoke_mcp_api_key(owner_id: str, key_id: str) -> bool:
    if not enabled() or not owner_id or not key_id:
        return False
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            resp = await c.patch(
                _records_url(MCP_KEYS_TABLE),
                params={"id": f"eq.{key_id}", "owner_id": f"eq.{owner_id}", "revoked_at": "is.null"},
                json={"revoked_at": datetime.now(timezone.utc).isoformat()}, headers=_headers(write=True),
            )
            return resp.status_code < 300
    except Exception as e:
        log.error("InsForge MCP key revoke exception owner=%s: %s", owner_id, e)
        return False


async def consume_mcp_credit(key_id: str, amount: int = 1, *, strict: bool = False) -> Optional[int]:
    """Atomically charge an MCP key's owner account via a database RPC.

    Returns the remaining balance, or None when the account cannot cover the
    amount. With ``strict`` an unknown outcome (transport or server error)
    raises instead, so callers never mistake it for insufficient funds.
    """
    if not enabled() or not key_id or amount < 1:
        return None
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            resp = await c.post(
                _rpc_url("consume_mcp_credit"), json={"p_key_id": key_id, "p_amount": amount}, headers=_headers(write=True),
            )
            if resp.status_code >= 300:
                raise RuntimeError(f"consume_mcp_credit status={resp.status_code}")
            remaining = resp.json()
            return int(remaining) if remaining is not None else None
    except Exception as e:
        log.error("InsForge MCP credit consume exception: %s", e)
        if strict:
            raise
        return None


# ── 时间轴（timelines 表，id=归一化域名，每域名一条 canonical 时间轴）────────
async def save_timeline(domain: str, data: dict, is_public: bool = True) -> bool:
    """upsert 一个域名的考古时间轴。先删同 id 再插（简化幂等）。"""
    url = _records_url("timelines")
    row = {"id": domain, "domain": domain, "data": data or {}, "is_public": bool(is_public)}
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            await c.delete(url, params={"id": f"eq.{domain}"}, headers=_headers())
            resp = await c.post(url, json=[row], headers=_headers(write=True))
            if resp.status_code >= 300:
                log.error("InsForge 时间轴写入失败 domain=%s status=%s body=%s",
                          domain, resp.status_code, resp.text[:300])
                return False
        return True
    except Exception as e:
        log.error("InsForge 时间轴写入异常 domain=%s: %s", domain, e)
        return False


async def get_timeline(domain: str) -> Optional[dict]:
    """按域名读时间轴整行（含 data / created_at）。"""
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            resp = await c.get(_records_url("timelines"),
                               params={"id": f"eq.{domain}", "limit": 1},
                               headers=_headers())
            if resp.status_code >= 300:
                log.error("InsForge 时间轴读取失败 domain=%s status=%s", domain, resp.status_code)
                return None
            rows = resp.json() or []
            return rows[0] if rows else None
    except Exception as e:
        log.error("InsForge 时间轴读取异常 domain=%s: %s", domain, e)
        return None


# ── Unified credit balance helpers (MCP key budgets, usage history) ─────────
async def reserve_mcp_key_budget(key_id: str, amount: int) -> bool:
    """Reserve spend against a key's optional monthly budget.

    Budgets are opt-in: until the budget migration is applied the RPC is
    missing and every reservation is allowed.
    """
    if not enabled() or not key_id or amount < 1:
        return True
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            resp = await c.post(
                _rpc_url("reserve_mcp_key_budget"),
                json={"p_key_id": key_id, "p_amount": int(amount)}, headers=_headers(write=True),
            )
            if resp.status_code == 404:
                return True
            if resp.status_code >= 300:
                log.error("InsForge MCP budget reserve failed status=%s", resp.status_code)
                return False
            return bool(resp.json())
    except Exception as e:
        log.error("InsForge MCP budget reserve exception: %s", e)
        return False


async def release_mcp_key_budget(key_id: str, amount: int, period: Optional[str] = None) -> None:
    if not enabled() or not key_id or amount < 1:
        return
    body = {"p_key_id": key_id, "p_amount": int(amount)}
    if period:
        body["p_period"] = period
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            await c.post(_rpc_url("release_mcp_key_budget"), json=body, headers=_headers(write=True))
    except Exception as e:
        log.warning("InsForge MCP budget release exception: %s", e)


async def refund_mcp_credit(key_id: str, amount: int) -> bool:
    """Return credits to the legacy MCP account a key's charge was taken from."""
    if not enabled() or not key_id or amount < 1:
        return False
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            resp = await c.post(
                _rpc_url("refund_mcp_credit"),
                json={"p_key_id": key_id, "p_amount": int(amount)}, headers=_headers(write=True),
            )
            return resp.status_code < 300 and resp.json() is not None
    except Exception as e:
        log.error("InsForge MCP credit refund exception: %s", e)
        return False


async def set_mcp_key_budget(owner_id: str, key_id: str, monthly_budget_credits: Optional[int]) -> bool:
    if not enabled() or not owner_id or not key_id:
        return False
    budget = None if monthly_budget_credits is None else max(0, int(monthly_budget_credits))
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            resp = await c.patch(
                _records_url(MCP_KEYS_TABLE),
                params={"id": f"eq.{key_id}", "owner_id": f"eq.{owner_id}", "revoked_at": "is.null"},
                json={"monthly_budget_credits": budget},
                headers={**_headers(write=True), "Prefer": "return=representation"},
            )
            return resp.status_code < 300 and bool(resp.json())
    except Exception as e:
        log.error("InsForge MCP budget update exception owner=%s: %s", owner_id, e)
        return False


async def get_mcp_account_balance(owner_id: str) -> int:
    """Credits still held on the pre-unification MCP account (0 if none)."""
    if not enabled() or not owner_id:
        return 0
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            resp = await c.get(
                _records_url(MCP_ACCOUNTS_TABLE),
                params={"owner_id": f"eq.{owner_id}", "select": "credits_balance", "limit": 1},
                headers=_headers(),
            )
            rows = resp.json() if resp.status_code < 300 else []
            return max(0, int((rows[0] if rows else {}).get("credits_balance") or 0))
    except Exception as e:
        log.warning("InsForge MCP account balance exception owner=%s: %s", owner_id, e)
        return 0


async def list_account_credit_events(user_id: str, limit: int = 50, *, reason: str | None = None,
                                     charge_ids: list[str] | None = None) -> list[dict]:
    if not enabled() or not user_id:
        return []
    params = {
        "legacy_user_id": f"eq.{user_id}",
        "select": "delta,reason,metadata,created_at",
        "order": "created_at.desc",
        "limit": min(max(int(limit), 1), 200),
    }
    if reason:
        params["reason"] = f"eq.{reason}"
    if charge_ids is not None:
        params["metadata->>charge_id"] = "in.(" + ",".join(charge_ids) + ")"
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            resp = await c.get(
                _records_url(ACCOUNT_CREDIT_LEDGER_TABLE),
                params=params,
                headers=_headers(),
            )
            return resp.json() if resp.status_code < 300 else []
    except Exception as e:
        log.error("InsForge credit ledger list exception user=%s: %s", user_id, e)
        return []
