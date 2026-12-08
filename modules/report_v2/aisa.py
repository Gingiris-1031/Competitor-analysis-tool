"""AIsa data APIs (Similarweb, Semrush, X, Brave) with a per-report spend cap."""
import asyncio
import csv
import hashlib
import io
import json
import os
import time

import httpx
from traceroot import observe

BASE = "https://api.aisa.one/apis/v1"
# Upstream 5xx (e.g. a provider briefly unavailable) is not charged, so it is retried.
RETRIES = 2
RETRY_BACKOFF_S = 2.0
PRICES = {
    "/similarweb/website-traffic-snapshot": 0.30,
    "/similarweb/website/marketing-channel-sources-legacy": 0.525,
    "/semrush/domain-overview": 0.001,
    "/semrush/domain-organic-keywords": 0.02,
    "/semrush/domain-organic-competitors": 0.08,
    "/twitter/user/info": 0.0002,
    "/twitter/user/last_tweets": 0.006,
    "/brave/web/search": 0.005,
    "/scholar/search/web": 0.01,
}


CACHE_PREFIXES = ("/similarweb/", "/semrush/")
CACHE_TTL_S = 30 * 86400


def _cache_file(path: str, params: dict) -> str | None:
    if not path.startswith(CACHE_PREFIXES):
        return None
    root = os.getenv("ANALOOK_V2_CACHE_DIR", os.path.join("cache", "aisa"))
    digest = hashlib.sha256(json.dumps([path, sorted(params.items())], default=str).encode()).hexdigest()
    return os.path.join(root, digest + ".json")


def _cache_read(file: str | None):
    if not file or not os.path.exists(file) or time.time() - os.path.getmtime(file) > CACHE_TTL_S:
        return None
    try:
        with open(file, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _cache_write(file: str | None, data) -> None:
    if not file:
        return
    try:
        os.makedirs(os.path.dirname(file), exist_ok=True)
        tmp = file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, file)
    except OSError:
        pass


def _key() -> str:
    return os.getenv("AISA_API_KEY", "").strip()


def available() -> bool:
    return bool(_key())


def _parse_csv(text: str) -> list[dict]:
    rows = list(csv.DictReader(io.StringIO(text.strip()), delimiter=";"))
    return [r for r in rows if any(v for v in r.values())]


class AisaClient:
    """One client per report; refuses calls once the estimated spend would pass the budget."""

    def __init__(self, budget_usd: float = 4.0, timeout: float = 40.0):
        self.budget = budget_usd
        self.timeout = timeout
        self.spent = 0.0
        self.calls: list[dict] = []
        self._lock = asyncio.Lock()

    @observe(name="aisa.get", type="tool")
    async def get(self, path: str, params: dict, method: str = "GET"):
        price = PRICES.get(path, 0.05)
        cache_file = _cache_file(path, params)
        cached = _cache_read(cache_file)
        if cached is not None:
            self.calls.append({"path": path, "estimated_usd": 0.0, "status": "cache"})
            return cached, None
        async with self._lock:
            if not _key():
                return None, "aisa_key_missing"
            if self.spent + price > self.budget:
                return None, "report_data_budget_reached"
            self.spent += price
        record = {"path": path, "estimated_usd": price, "status": "pending"}
        self.calls.append(record)
        headers = {"Authorization": "Bearer " + _key(), "X-AISA-Max-Price-USD": str(round(price * 1.5, 4))}
        resp = None
        for attempt in range(RETRIES + 1):
            if attempt:
                await asyncio.sleep(RETRY_BACKOFF_S * attempt)
            try:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    send = client.get if method == "GET" else client.post
                    resp = await send(BASE + path, params=params, headers=headers)
            except (httpx.ConnectError, httpx.ConnectTimeout):
                resp = None
                continue
            except httpx.HTTPError:
                # The lookup may have run and been charged; sending it again could double-bill.
                resp = None
                break
            if resp.status_code < 500:
                break
        if resp is None:
            record["status"] = "transport_error"
            return None, "transport_error"
        record["status"] = str(resp.status_code)
        if resp.status_code != 200:
            return None, f"http_{resp.status_code}"
        if "json" in resp.headers.get("content-type", ""):
            data = resp.json()
            if isinstance(data, dict) and data.get("status") == "error":
                return None, str(data.get("msg") or "upstream_error")[:60]
        else:
            data = _parse_csv(resp.text)
        _cache_write(cache_file, data)
        return data, None

    async def traffic_snapshot(self, domain: str):
        data, err = await self.get("/similarweb/website-traffic-snapshot", {"domain": domain})
        if err or not isinstance(data, dict):
            return None, err or "empty"
        m = (data.get("data") or {}).get("metrics") or {}
        return {"month": (data.get("data") or {}).get("month"), "visits": m.get("visits"),
                "bounce_rate": m.get("bounce_rate"), "pages_per_visit": m.get("pages_per_visit"),
                "avg_visit_seconds": m.get("average_visit_duration")}, None

    async def channels(self, domain: str, month: str):
        data, err = await self.get("/similarweb/website/marketing-channel-sources-legacy",
                                   {"domain": domain, "start_date": month, "end_date": month,
                                    "granularity": "monthly", "country": "ww"})
        if err or not isinstance(data, dict):
            return None, err or "empty"
        rows = [r for r in data.get("data") or [] if isinstance(r.get("visits"), (int, float))]
        total = sum(r["visits"] for r in rows) or 0
        if not total:
            return None, "no_channel_visits"
        return [{"channel": r["source_type"], "visits": round(r["visits"]),
                 "share": round(r["visits"] / total, 4)} for r in sorted(rows, key=lambda r: -r["visits"])], None

    async def seo_overview(self, domain: str, database: str = "us"):
        rows, err = await self.get("/semrush/domain-overview", {"domain": domain, "database": database})
        return (rows[0] if rows else None), (err or (None if rows else "empty"))

    async def organic_keywords(self, domain: str, database: str = "us", limit: int = 25):
        rows, err = await self.get("/semrush/domain-organic-keywords", {"domain": domain, "database": database})
        return (rows or [])[:limit], err

    async def organic_competitors(self, domain: str, database: str = "us", limit: int = 8):
        rows, err = await self.get("/semrush/domain-organic-competitors", {"domain": domain, "database": database})
        return (rows or [])[:limit], err

    async def x_profile(self, handle: str):
        data, err = await self.get("/twitter/user/info", {"userName": handle})
        if err or not isinstance(data, dict) or not data.get("data"):
            return None, err or "not_found"
        d = data["data"]
        return {k: d.get(k) for k in ("userName", "name", "description", "followers", "following",
                                      "statusesCount", "createdAt", "isBlueVerified", "url")}, None

    async def x_recent(self, handle: str, limit: int = 20):
        data, err = await self.get("/twitter/user/last_tweets", {"userName": handle})
        if err or not isinstance(data, dict):
            return [], err or "empty"
        tweets = ((data.get("data") or {}).get("tweets")) or []
        out = []
        for t in tweets[:limit]:
            out.append({"id": t.get("id"), "url": t.get("url") or t.get("twitterUrl"), "date": t.get("createdAt"),
                        "text": (t.get("text") or "")[:280], "likes": t.get("likeCount"),
                        "replies": t.get("replyCount"), "reposts": t.get("retweetCount"),
                        "views": t.get("viewCount")})
        return out, None

    async def web_search(self, query: str, count: int = 6):
        data, err = await self.get("/brave/web/search", {"q": query, "count": count})
        if not err and isinstance(data, dict):
            results = ((data.get("web") or {}).get("results")) or []
            return [{"title": r.get("title"), "url": r.get("url"), "snippet": (r.get("description") or "")[:300],
                     "age": r.get("age") or r.get("page_age")} for r in results[:count]], None
        # Brave is sometimes unavailable upstream; AIsa's own web search keeps the mentions evidence alive.
        alt, alt_err = await self.get("/scholar/search/web", {"query": query, "max_num_results": count}, method="POST")
        if alt_err or not isinstance(alt, dict):
            return [], err or alt_err or "empty"
        return [{"title": r.get("title"), "url": r.get("link") or r.get("url"), "snippet": (r.get("snippet") or "")[:300],
                 "age": r.get("date")} for r in (alt.get("results") or [])[:count]], None
