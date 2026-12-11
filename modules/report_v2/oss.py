"""Evidence for open-source growth attribution: star curve, breakouts, stargazer mix and dated launch content.

GitHub closed stargazer lists to non-admins in July 2026, so star history comes from GH Archive events (daily,
until GHA_UNTIL) plus Wayback Machine snapshots of the repo page (about monthly) for the period after."""
import asyncio
import os
import re
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from statistics import median
from urllib.parse import urlparse

import httpx

from . import aisa
from .evidence import Registry

GH = "https://api.github.com"
REPO_RE = re.compile(r"^(?:https?://)?(?:www\.)?github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?(?:[/?#].*)?$", re.I)
SHORT_RE = re.compile(r"^([A-Za-z0-9_-][A-Za-z0-9_.-]*)/([A-Za-z0-9_.-]+?)(?:\.git)?$")
CH = "https://play.clickhouse.com/"
GHA_UNTIL = "2026-05-31"   # GH Archive WatchEvents collapse after May 2026
WAYBACK_MONTHS = 18
STARS_RE = re.compile(r'aria-label="([\d,]+) users? starred this repository"|id="repo-stars-counter-star"[^>]*?title="([\d,]+)"')
WINDOW_H = 48              # attribution window around a breakout day (Gingiris framework: ±48h)
WINDOW_DAYS = 1           # dates only: ±1 calendar day keeps every match within 48h of the breakout day
NEAR_DAYS = 7
MAX_PEAKS = 3
SAMPLE_USERS = 100
SRC_GH = "GitHub API（一手实抓）"
SRC_GHA = "GH Archive 公开事件流（ClickHouse 公共库）"
SRC_WB = "Wayback Machine 仓库页面存档"

CHANNELS = {
    "hacker_news": ("news.ycombinator.com",), "reddit": ("reddit.com",), "product_hunt": ("producthunt.com",),
    "x": ("x.com", "twitter.com"), "youtube": ("youtube.com", "youtu.be"), "linkedin": ("linkedin.com",),
    "dev_media": ("medium.com", "dev.to", "daily.dev", "hashnode.dev", "qiita.com", "zenn.dev", "juejin.cn", "zhihu.com"),
    "github": ("github.com",),
}
SEARCHES = (
    ("community", 'site:reddit.com OR site:news.ycombinator.com "{q}"'),
    ("launch", 'site:producthunt.com OR site:x.com "{q}"'),
    ("video", 'site:youtube.com "{q}"'),
    ("dev_media", '"{q}" site:dev.to OR site:medium.com OR site:juejin.cn OR site:zhihu.com'),
    ("trending", '"{q}" "GitHub Trending" OR "trending on GitHub"'),
)
_MONTHS = {m: n for n, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def parse_repo(raw: str) -> tuple[str, str] | None:
    raw = (raw or "").strip().replace("git@github.com:", "github.com/")
    m = REPO_RE.match(raw) or (SHORT_RE.match(raw) if "." not in raw.split("/")[0] else None)
    if not m or m.group(2).lower() in {"issues", "pulls", "releases", "tree", "blob"}:
        return None
    return m.group(1), m.group(2)


def channel_of(url: str) -> str:
    host = (urlparse(url or "").hostname or "").lower().removeprefix("www.")
    for ch, domains in CHANNELS.items():
        if any(host == d or host.endswith("." + d) for d in domains):
            return ch
    return "web"


def parse_date(text: str, today: date | None = None) -> str:
    """ISO date from ISO strings, 'Mar 3, 2024' or '3 days ago'; '' when unknown."""
    text = str(text or "")
    m = re.search(r"(20\d\d)[-/.](\d{1,2})[-/.](\d{1,2})", text)
    if m:
        try:
            return date(int(m[1]), int(m[2]), int(m[3])).isoformat()
        except ValueError:
            return ""
    m = re.search(r"\b([A-Za-z]{3})[a-z]*\.? (\d{1,2}), (20\d\d)", text)
    if m and m[1].lower() in _MONTHS:
        try:
            return date(int(m[3]), _MONTHS[m[1].lower()], int(m[2])).isoformat()
        except ValueError:
            return ""
    m = re.search(r"(\d+)\s+(day|week|month|year)s?\s+ago", text)
    if m:
        days = int(m[1]) * {"day": 1, "week": 7, "month": 30, "year": 365}[m[2]]
        return ((today or datetime.now(timezone.utc).date()) - timedelta(days=days)).isoformat()
    return ""


def daily_peaks(daily: dict[str, int], limit: int = MAX_PEAKS) -> list[dict]:
    """Breakout days: at least 3x the median active day and 20+ stars, a week apart, largest first."""
    if not daily:
        return []
    base = median(daily.values())
    out: list[dict] = []
    for day, n in sorted(daily.items(), key=lambda kv: -kv[1]):
        if n < max(3 * base, 20) or len(out) >= limit:
            break
        if all(abs((date.fromisoformat(day) - date.fromisoformat(p["day"])).days) > NEAR_DAYS for p in out):
            out.append({"day": day, "stars": n, "basis": "exact", "baseline": base})
    return out


def wayback_peaks(points: list[tuple[str, int]], after: str = "", limit: int = MAX_PEAKS) -> list[dict]:
    """Archived star counts: stars/day between snapshots; intervals ending after `after` that run 3x the median rate."""
    rates = []
    for (d0, n0), (d1, n1) in zip(points, points[1:]):
        days = (date.fromisoformat(d1) - date.fromisoformat(d0)).days
        if days > 0:
            rates.append({"lo": d0, "hi": d1, "stars": round(max(n1 - n0, 0) / days), "basis": "wayback",
                          "day": (date.fromisoformat(d0) + timedelta(days=days // 2)).isoformat()})
    if len(rates) < 3:
        return []
    base = median(r["stars"] for r in rates)
    return [{**r, "baseline": base} for r in sorted(rates, key=lambda r: -r["stars"])
            if r["hi"] > after and r["stars"] >= max(3 * base, 20)][:limit]


def _window(p: dict) -> tuple[date, date]:
    d = date.fromisoformat(p["day"])
    return (date.fromisoformat(p["lo"]) if p.get("lo") else d - timedelta(days=WINDOW_DAYS),
            date.fromisoformat(p["hi"]) if p.get("hi") else d + timedelta(days=WINDOW_DAYS))


def in_window(day: str, p: dict) -> bool:
    lo, hi = _window(p)
    return bool(day) and lo <= date.fromisoformat(day) <= hi


def near_peak(day: str, peak_list: list[dict]) -> tuple[str, int] | None:
    """(peak day, signed days from it) for the closest breakout whose window is within NEAR_DAYS."""
    if not day:
        return None
    d = date.fromisoformat(day)

    def gap(p):
        lo, hi = _window(p)
        return max((lo - d).days, (d - hi).days, 0)

    best = min(peak_list, key=gap, default=None)
    return (best["day"], (d - date.fromisoformat(best["day"])).days) if best and gap(best) <= NEAR_DAYS else None


def pick_releases(releases: list[dict], peak_list: list[dict], limit: int = 12) -> list[dict]:
    """Releases next to a breakout first, then the first and latest ones, oldest first."""
    near = [r for r in releases if near_peak(r["date"], peak_list)]
    by_date = sorted(releases, key=lambda r: r["date"])
    keep = near + by_date[:2] + by_date[::-1]
    out, seen = [], set()
    for r in keep:
        if r["url"] not in seen and len(out) < limit:
            seen.add(r["url"])
            out.append(r)
    return sorted(out, key=lambda r: r["date"])


def _headers(accept: str = "application/vnd.github+json") -> dict:
    h = {"Accept": accept, "X-GitHub-Api-Version": "2022-11-28"}
    if os.environ.get("GITHUB_TOKEN", "").strip():
        h["Authorization"] = "Bearer " + os.environ["GITHUB_TOKEN"].strip()
    return h


async def _get(client: httpx.AsyncClient, path: str, accept: str = "application/vnd.github+json", **params):
    try:
        resp = await client.get(GH + path, headers=_headers(accept), params=params or None)
    except httpx.HTTPError:
        return None
    if resp.status_code != 200:
        return None
    return resp.text if "raw" in accept else resp.json()


async def _ch(client: httpx.AsyncClient, sql: str, **params) -> list[list[str]]:
    try:
        resp = await client.post(CH, params={"user": "play", **{f"param_{k}": v for k, v in params.items()}},
                                 content=sql + " FORMAT TSV", timeout=40)
    except httpx.HTTPError:
        return []
    return [ln.split("\t") for ln in resp.text.splitlines() if ln] if resp.status_code == 200 else []


async def _gha_daily(client, full: str) -> dict[str, int]:
    rows = await _ch(client, "SELECT toDate(created_at) d, count() FROM github_events WHERE repo_name = {repo:String} "
                     "AND event_type = 'WatchEvent' AND toDate(created_at) <= {until:Date} GROUP BY d ORDER BY d",
                     repo=full, until=GHA_UNTIL)
    return {r[0]: int(r[1]) for r in rows if len(r) == 2 and r[1].isdigit()}


async def _gha_actors(client, full: str, lo: str, hi: str) -> list[str]:
    """A stable pseudo-random sample of accounts that starred the repo between lo and hi."""
    rows = await _ch(client, "SELECT actor_login FROM github_events WHERE repo_name = {repo:String} "
                     "AND event_type = 'WatchEvent' AND toDate(created_at) BETWEEN {lo:Date} AND {hi:Date} "
                     "ORDER BY cityHash64(actor_login) LIMIT {n:UInt32}", repo=full, lo=lo, hi=hi, n=str(SAMPLE_USERS))
    return [r[0] for r in rows if r and r[0]]


def parse_stars(html: str) -> int | None:
    m = STARS_RE.search(html or "")
    return int((m[1] or m[2]).replace(",", "")) if m else None


async def _wayback_points(client, full: str, since: str) -> list[tuple[str, int]]:
    """Star count from the first archived copy of the repo page in each month since `since`."""
    try:
        resp = await client.get("https://web.archive.org/cdx/search/cdx", timeout=30, params={
            "url": f"github.com/{full}", "output": "json", "filter": "statuscode:200", "collapse": "timestamp:6",
            "fl": "timestamp", "from": since.replace("-", "")})
        stamps = [r[0] for r in resp.json()[1:]] if resp.status_code == 200 else []
    except (httpx.HTTPError, ValueError):
        return []
    sem = asyncio.Semaphore(4)

    async def one(ts):
        async with sem:
            try:
                r = await client.get(f"https://web.archive.org/web/{ts}id_/https://github.com/{full}", timeout=40)
            except httpx.HTTPError:
                return None
        n = parse_stars(r.text) if r.status_code == 200 else None
        return (f"{ts[:4]}-{ts[4:6]}-{ts[6:8]}", n) if n else None

    return sorted(p for p in await asyncio.gather(*[one(t) for t in stamps[-WAYBACK_MONTHS:]]) if p)


async def _profiles(client, logins: list[str]) -> list[dict]:
    """Public profiles for up to 100 accounts in one GraphQL call (needs GITHUB_TOKEN)."""
    logins = [x for x in logins if re.fullmatch(r"[A-Za-z0-9-]{1,39}", x or "")][:100]
    if not logins or not os.environ.get("GITHUB_TOKEN", "").strip():
        return []
    fields = "location company createdAt followers{totalCount} repositories{totalCount}"
    query = "{" + " ".join(f'u{n}:user(login:"{x}"){{{fields}}}' for n, x in enumerate(logins)) + "}"
    try:
        resp = await client.post(GH + "/graphql", headers=_headers(), json={"query": query})
        return [v for v in ((resp.json().get("data") or {}).values()) if v] if resp.status_code == 200 else []
    except (httpx.HTTPError, ValueError, AttributeError):
        return []


def mix(profiles: list[dict], starred_day: str | None = None, who: str = " star 用户") -> str:
    """Location / company TOP3 and low-signal account shares, as one evidence sentence."""
    if not profiles:
        return ""
    n = len(profiles)

    def place(p):
        loc = (p.get("location") or "").strip()
        return loc.split(",")[-1].strip().title() if loc else ""

    locs = Counter(x for x in map(place, profiles) if x)
    comps = Counter((p.get("company") or "").strip().lstrip("@").lower() for p in profiles if (p.get("company") or "").strip())
    ref = date.fromisoformat(starred_day) if starred_day else datetime.now(timezone.utc).date()
    fresh = sum(1 for p in profiles if p.get("createdAt") and (ref - date.fromisoformat(p["createdAt"][:10])).days <= 30)
    empty = sum(1 for p in profiles if not (p.get("followers") or {}).get("totalCount") and not (p.get("repositories") or {}).get("totalCount"))
    top = lambda c: "、".join(f"{k} {v}" for k, v in c.most_common(3)) or "无"
    return (f"抽样 {n} 个{who}：填写所在地 {sum(locs.values())} 人，TOP3 {top(locs)}；填写公司 {sum(comps.values())} 人，"
            f"TOP3 {top(comps)}；该时点前 30 天内新注册 {fresh} 人（{round(100 * fresh / n)}%）；"
            f"零粉丝且零仓库 {empty} 人（{round(100 * empty / n)}%）")


async def _github(owner: str, repo: str, *, deep: bool = True) -> dict:
    async with httpx.AsyncClient(timeout=15, follow_redirects=True) as client:
        info = await _get(client, f"/repos/{owner}/{repo}")
        if not isinstance(info, dict) or "stargazers_count" not in info or info.get("private"):
            return {}
        out = {"stars": info["stargazers_count"], "forks": info.get("forks_count", 0), "open_issues": info.get("open_issues_count", 0),
               "created_at": (info.get("created_at") or "")[:10], "pushed_at": (info.get("pushed_at") or "")[:10],
               "language": info.get("language") or "", "license": (info.get("license") or {}).get("spdx_id") or "",
               "description": info.get("description") or "", "topics": info.get("topics") or [], "homepage": info.get("homepage") or ""}
        if not deep:
            return out
        full, today = info.get("full_name") or f"{owner}/{repo}", datetime.now(timezone.utc).date()
        out["full_name"] = full
        since = (today - timedelta(days=31 * WAYBACK_MONTHS)).isoformat()
        releases, readme, contrib, forks, daily, points = await asyncio.gather(
            _get(client, f"/repos/{owner}/{repo}/releases", per_page=30),
            _get(client, f"/repos/{owner}/{repo}/readme", "application/vnd.github.raw"),
            client.get(f"{GH}/repos/{owner}/{repo}/contributors", headers=_headers(), params={"per_page": 1, "anon": "true"}),
            _get(client, f"/repos/{owner}/{repo}/forks", sort="newest", per_page=100),
            _gha_daily(client, full), _wayback_points(client, full, since))
        out["releases"] = [{"tag": r.get("tag_name", ""), "date": (r.get("published_at") or "")[:10], "url": r.get("html_url", "")}
                           for r in releases or [] if r.get("published_at")]
        out["readme"] = readme if isinstance(readme, str) else ""
        m = re.search(r'page=(\d+)>; rel="last"', contrib.headers.get("link", "")) if contrib.status_code == 200 else None
        out["contributors"] = int(m[1]) if m else (len(contrib.json()) if contrib.status_code == 200 else 0)
        out["daily"] = daily
        out["points"] = points + ([(today.isoformat(), out["stars"])] if not points or points[-1][0] < today.isoformat() else [])
        span = [(d, n) for d, n in out["points"] if d <= GHA_UNTIL]
        if daily and len(span) > 1 and span[-1][1] > span[0][1]:
            got = sum(n for d, n in daily.items() if span[0][0] < d <= span[-1][0])
            out["gha_coverage"] = (got / (span[-1][1] - span[0][1]), span[0][0], span[-1][0])
        exact, recent = daily_peaks(daily), wayback_peaks(out["points"], after=GHA_UNTIL if daily else "")
        out["peaks"] = (exact[:2] + recent[:1]) if exact and recent else (exact or recent)[:MAX_PEAKS]
        for pk in out["peaks"]:
            if pk["basis"] == "exact":
                lo, hi = _window(pk)
                pk["mix"] = mix(await _profiles(client, await _gha_actors(client, full, lo.isoformat(), hi.isoformat())), pk["day"])
        out["mix"] = mix(await _profiles(client, await _gha_actors(client, full, "2008-01-01", GHA_UNTIL))) if daily else ""
        fork_owners = [(f.get("owner") or {}).get("login", "") for f in forks or []]
        out["fork_mix"] = mix(await _profiles(client, fork_owners), who=" Fork 用户")
    return out


async def _hn(owner: str, repo: str) -> list[dict]:
    """Hacker News stories linking the repo (by URL) or naming it (by title), with points and dates."""
    out, seen = [], set()
    async with httpx.AsyncClient(timeout=10) as client:
        for params in ({"query": f"github.com/{owner}/{repo}", "restrictSearchableAttributes": "url"}, {"query": repo}):
            try:
                resp = await client.get("https://hn.algolia.com/api/v1/search",
                                        params={**params, "tags": "story", "hitsPerPage": 20})
                hits = (resp.json().get("hits") or []) if resp.status_code == 200 else []
            except (httpx.HTTPError, ValueError):
                hits = []
            for h in hits:
                text = f"{h.get('title')} {h.get('url')}".lower()
                if h.get("objectID") in seen or not _about(text, owner, repo):
                    continue
                seen.add(h.get("objectID"))
                out.append({"title": h.get("title") or "", "url": f"https://news.ycombinator.com/item?id={h.get('objectID')}",
                            "date": (h.get("created_at") or "")[:10], "points": h.get("points") or 0,
                            "comments": h.get("num_comments") or 0, "links_repo": _links_repo(text, owner, repo)})
    return sorted(out, key=lambda h: -h["points"])[:10]


def _links_repo(text: str, owner: str, repo: str) -> bool:
    return bool(re.search(rf"github\.com/{re.escape(owner)}/{re.escape(repo)}(?![\w.-])", text, re.I))


def _about(text: str, owner: str, repo: str) -> bool:
    """Links the repo, or names it as a whole word (`tool` does not match `toolkit` or `tool-lite`)."""
    name = (r"\." if repo.startswith(".") else "") + r"[\s_.-]?".join(
        re.escape(part) for part in re.split(r"[_.-]+", repo) if part)
    return _links_repo(text, owner, repo) or bool(re.search(rf"(?<![A-Za-z0-9_-]){name}(?![A-Za-z0-9_-])", text, re.I))


def _readme_facts(md: str) -> str:
    if not md:
        return ""
    head = re.sub(r"<[^>]+>|!\[[^\]]*\]\([^)]*\)|\[!\[[^\]]*\]\([^)]*\)\]\([^)]*\)", " ", md[:4000])
    first = next((ln.strip("# ").strip() for ln in head.splitlines() if len(ln.strip("# ").strip()) > 15), "")
    visuals = len(re.findall(r"\.(?:gif|mp4|webm|png|jpe?g)\b|youtube\.com|youtu\.be", md[:8000], re.I))
    badges = len(re.findall(r"shields\.io|badge", md[:4000], re.I))
    quick = bool(re.search(r"quick ?start|getting started|installation|快速开始|安装", md, re.I))
    blocks = md.count("```") // 2
    langs = re.findall(r"README[._-]([a-z]{2}(?:[-_][A-Za-z]{2})?)\.md", md)
    return (f"README 首句：「{first[:160]}」；全文约 {len(md):,} 字符；图片/GIF/视频引用 {visuals} 处；徽章 {badges} 个；"
            f"{'有' if quick else '没有'}快速开始/安装章节；代码块 {blocks} 个；多语言 README 链接：{'、'.join(sorted(set(langs))) or '无'}")


async def collect_oss(target: dict, mine: dict, *, data_budget_usd: float = 1.0) -> dict:
    """``target`` is the analysed repo (``repo`` = "owner/name"); ``mine`` is the user's project (url may be empty)."""
    audit_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    today = date.fromisoformat(audit_date)
    reg = Registry(audit_date)
    client = aisa.AisaClient(budget_usd=data_budget_usd)
    owner, repo = target["repo"].split("/", 1)
    name, url = target["name"], target["url"]

    gh, hn = await asyncio.gather(_github(owner, repo), _hn(owner, repo))
    peak_list = gh.get("peaks") or []
    if not gh:
        raise RuntimeError(f"GitHub did not return public repository {owner}/{repo} (missing, private or rate-limited)")
    if gh:
        reg.add(name, "repo_facts", f"Stars {gh['stars']:,}；Forks {gh['forks']:,}；贡献者 {gh['contributors']:,}；"
                f"Open issues {gh['open_issues']:,}；创建于 {gh['created_at']}；最近推送 {gh['pushed_at']}；"
                f"主语言 {gh['language'] or '未标注'}；协议 {gh['license'] or '未标注'}；简介：{gh['description'] or '无'}；"
                f"话题：{'、'.join(gh['topics']) or '无'}", url, source=SRC_GH)
        if gh["daily"]:
            monthly = Counter()
            for d, n in gh["daily"].items():
                monthly[d[:7]] += n
            rows = "；".join(f"{m} +{n:,}" for m, n in sorted(monthly.items())[-24:])
            reg.add(name, "star_history", f"按月新增 Star（GH Archive 逐条 star 事件，覆盖到 {GHA_UNTIL[:7]}；"
                    f"事件流可能漏记少量 Star，仓库改名前的事件可能缺失）：{rows}", "https://www.gharchive.org/", source=SRC_GHA)
            if gh.get("gha_coverage"):
                cov, lo, hi = gh["gha_coverage"]
                reg.add(name, "star_history", f"GH Archive 覆盖率：{lo} 至 {hi} 记到的 star 事件约为同期 Wayback 存档 Star 增量的 {cov:.0%}",
                        "https://www.gharchive.org/", source=SRC_GHA, confidence="medium")
                if cov < 0.6:
                    reg.gap(name, "star_history", f"GH Archive 只记到同期约 {cov:.0%} 的 Star", "逐日数字偏低，拐点只看相对高低，绝对值以存档点为准")
        if len(gh["points"]) > 1:
            pts = "；".join(f"{d} {n:,}" for d, n in gh["points"])
            reg.add(name, "star_history", f"Star 累计数（Wayback Machine 每月一份仓库页面存档，最后一个点是今天的 GitHub API 实时值）：{pts}",
                    f"https://web.archive.org/web/*/github.com/{gh.get('full_name') or f'{owner}/{repo}'}", source=SRC_WB, confidence="medium")
        if not gh["daily"] and len(gh["points"]) < 4:
            reg.gap(name, "star_history", "GH Archive 没有该仓库的 star 事件，Wayback 存档也不足 3 个月", "拐点无法定位")
        reg.gap(name, "star_history", f"GitHub 自 2026 年 7 月起只向仓库管理员开放 stargazer 列表，GH Archive 的 star 事件在 "
                f"{GHA_UNTIL[:7]} 之后也基本中断；之后的增长只能用存档点估算", "近期拐点精度为周到月，置信度最高为中")
        for p in peak_list:
            ratio = p["stars"] / max(p["baseline"], 1)
            if p["basis"] == "exact":
                reg.add(name, "peaks", f"拐点 {p['day']}：当天新增 {p['stars']:,} 个 Star，是活跃日中位数 {p['baseline']:g} 的 "
                        f"{ratio:.1f} 倍（GH Archive 逐条事件）；归因窗口为前后 48 小时", url, date=p["day"], source=SRC_GHA,
                        confidence="high" if (gh.get("gha_coverage") or (1,))[0] >= 0.6 else "medium")
            else:
                reg.add(name, "peaks", f"拐点 {p['day']}（区间 {p['lo']} 至 {p['hi']}）：平均约 {p['stars']:,} Star/天，是存档区间中位速度 "
                        f"{p['baseline']:g} 的 {ratio:.1f} 倍（Wayback 存档点估算）；归因窗口为整个区间", url,
                        date=p["day"], source=SRC_WB, confidence="medium")
            if p.get("mix"):
                reg.add(name, "stargazers", f"拐点 {p['day']} 前后 48 小时内 star 的用户（GH Archive 事件 + GitHub 公开资料）— {p['mix']}",
                        url, date=p["day"], source=SRC_GHA, confidence="medium")
        if not peak_list and len(gh["points"]) > 3:
            reg.gap(name, "peaks", "已有数据段的 Star 曲线平稳，没有超过中位速度 3 倍的拐点", "按渠道整体贡献写，不做拐点归因")
        elif not peak_list and gh["daily"]:
            reg.gap(name, "peaks", f"{GHA_UNTIL[:7]} 前没有超过中位速度 3 倍的拐点，之后的存档点不足，无法判断近期是否有拐点", "近期增长不做拐点归因")
        if gh.get("mix"):
            reg.add(name, "stargazers", f"{GHA_UNTIL[:7]} 前全部 star 用户随机抽样 — {gh['mix']}", url, source=SRC_GHA, confidence="medium")
        if gh.get("fork_mix"):
            reg.add(name, "stargazers", f"最近 100 个 Fork 用户（近似受众，不等于 star 用户）— {gh['fork_mix']}", f"{url}/forks",
                    source=SRC_GH, confidence="low")
        if not os.environ.get("GITHUB_TOKEN", "").strip():
            reg.gap(name, "stargazers", "未配置 GITHUB_TOKEN，拿不到用户公开资料", "地区/公司分布和刷星识别缺失")
        for r in pick_releases(gh["releases"], peak_list):
            near = near_peak(r["date"], peak_list)
            tag = f"｜距拐点 {near[0]} {near[1]:+d} 天" if near else ""
            reg.add(name, "releases", f"发布版本 {r['tag']}{tag}", r["url"], date=r["date"], source=SRC_GH)
        if not gh["releases"]:
            reg.gap(name, "releases", "仓库没有 GitHub Release 记录", "版本节点只能从帖子推断")
        facts = _readme_facts(gh["readme"])
        if facts:
            reg.add(name, "readme", facts, f"{url}#readme", source=SRC_GH)
        else:
            reg.gap(name, "readme", "没有拿到 README", "README 转化诊断缺失")

    def add_content(ch: str, title: str, link: str, day: str, extra: str, confidence: str, source: str):
        near = near_peak(day, peak_list)
        hit = next((p for p in peak_list if in_window(day, p)), None)
        if hit:
            tag = (f"｜在拐点 {hit['day']} 的 48 小时窗口内（{near[1]:+d} 天）" if hit["basis"] == "exact"
                   else f"｜在拐点区间 {hit['lo']} 至 {hit['hi']} 内（存档点区间，只算弱相关）")
        elif near:
            tag = f"｜距拐点 {near[0]} {near[1]:+d} 天，在窗口外"
        else:
            tag = "｜不在任何拐点前后 7 天内" if day and peak_list else ""
        inside = bool(hit) and hit["basis"] == "exact"
        reg.add(name, "content", f"[{ch}] {title}｜发布 {day or '日期未知'}{extra}{tag}", link, date=day, source=source,
                confidence=confidence if inside or not peak_list else "low")

    for h in hn:
        add_content("hacker_news", h["title"], h["url"], h["date"],
                    f"｜{h['points']} points、{h['comments']} 条评论{'｜帖子直接链接仓库' if h['links_repo'] else ''}",
                    "high" if h["links_repo"] else "medium", "Hacker News Algolia API（一手实抓）")
    if not hn:
        reg.gap(name, "content", "Hacker News 未检索到链接或提到该仓库的帖子", "HN 渠道贡献无法判断")

    query = repo if len(repo) > 3 else f"{owner}/{repo}"
    searches = list(SEARCHES) + [(f"peak_{p['day']}", f'"{query}" ' + date.fromisoformat(p["day"]).strftime("%B %Y"))
                                 for p in peak_list]
    results = await asyncio.gather(*[client.web_search(q.format(q=query), 6) for _, q in searches])
    seen, found = {h["url"] for h in hn}, 0
    for rows, _ in results:
        for r in rows:
            link = (r.get("url") or "").split("#")[0]
            if not link or link in seen or not _about(f"{r.get('title')} {r.get('snippet')} {link}", owner, repo):
                continue
            if channel_of(link) == "github" and f"github.com/{owner}/{repo}".lower() not in link.lower():
                continue
            seen.add(link)
            found += 1
            day = parse_date(r.get("age"), today) or parse_date(r.get("snippet"), today)
            add_content(channel_of(link), (r.get("title") or "")[:140], link, day,
                        f"｜摘要：{(r.get('snippet') or '')[:160]}", "medium", "Brave 搜索结果（第三方页面摘要）")
    if not found:
        reg.gap(name, "content", "搜索未返回与该仓库相关的社区/发布/视频/技术媒体内容", "渠道归因置信度最高为低")
    reg.gap(name, "trending", "GitHub Trending 历史上榜记录未采集（Trendshift 无公开接口）", "Trending 放大效应只能从帖子和 Star 速度推断")
    reg.gap(name, "referrals", "没有仓库方的 GitHub Traffic（referrer）数据，渠道贡献按发布时间与拐点的相关性推断",
            "归因结论最高为中置信度，不等于真实来源统计")

    if mine.get("url"):
        own = parse_repo(mine["url"])
        if own:
            facts = await _github(*own, deep=False)
            if facts:
                reg.add(mine["name"], "my_project", f"Stars {facts['stars']:,}；Forks {facts['forks']:,}；创建于 "
                        f"{facts['created_at']}；最近推送 {facts['pushed_at']}；简介：{facts['description'] or '无'}",
                        mine["url"], source=SRC_GH)
            else:
                reg.gap(mine["name"], "my_project", "GitHub 接口未返回你的仓库", "复制方案的基线置信度为低")
        else:
            from .collect import _site
            await _site(reg, mine)
    else:
        reg.add(mine["name"], "my_project", "客户未提供自己的项目：我方的技术栈、许可证、语言版本、功能和上手步骤都未知，草稿用方括号占位符，不能借用对标项目的属性", source="客户提供（未经核实）",
                confidence="medium")

    reg.items.sort(key=lambda i: (i["entity"] != name, i["kind"], i["date"]))
    for n, item in enumerate(reg.items, 1):
        item["id"] = f"E{n}"
    return {"audit_date": audit_date, "entities": [target, mine], "registry": reg,
            "data_cost_usd": round(client.spent, 3), "provider_calls": client.calls}
