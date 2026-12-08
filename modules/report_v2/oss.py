"""Evidence for open-source growth attribution: daily star curve, breakout days, stargazer mix and dated launch content."""
import asyncio
import os
import random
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
GH_PAGE_CAP = 400          # GitHub returns timestamps for the first 40,000 stargazers only
FULL_PAGES = 150           # up to 15,000 stars: read every page, exact daily counts
SAMPLE_PAGES = 80          # larger repos: sample pages, each gives an exact local star velocity
WINDOW_H = 48              # attribution window around a breakout day (Gingiris framework: ±48h)
WINDOW_DAYS = 1           # dates only: ±1 calendar day keeps every match within 48h of the breakout day
NEAR_DAYS = 7
MAX_PEAKS = 3
SAMPLE_USERS = 100
SRC_GH = "GitHub API（一手实抓）"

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


def velocity_peaks(pages: list[dict], limit: int = MAX_PEAKS) -> list[dict]:
    """Sampled repos: each page is 100 consecutive stars, so its time span gives an exact local stars/day."""
    rates = []
    for p in pages:
        ts = p["times"]
        if len(ts) < 20:
            continue
        span = max((ts[-1] - ts[0]).total_seconds() / 86400, 1 / 24)
        rates.append({"day": (ts[0] + (ts[-1] - ts[0]) / 2).date().isoformat(), "stars": round((len(ts) - 1) / span),
                      "page": p["page"], "basis": "velocity"})
    if not rates:
        return []
    base = median(r["stars"] for r in rates)
    out: list[dict] = []
    for r in sorted(rates, key=lambda r: -r["stars"]):
        if r["stars"] < max(3 * base, 20) or len(out) >= limit:
            break
        if all(abs((date.fromisoformat(r["day"]) - date.fromisoformat(p["day"])).days) > NEAR_DAYS for p in out):
            out.append({**r, "baseline": base})
    return out


def near_peak(day: str, peak_list: list[dict]) -> tuple[str, int] | None:
    """(peak day, signed distance in days) for the closest breakout within NEAR_DAYS."""
    if not day:
        return None
    d = date.fromisoformat(day)
    best = min(((p["day"], (d - date.fromisoformat(p["day"])).days) for p in peak_list),
               key=lambda x: abs(x[1]), default=None)
    return best if best and abs(best[1]) <= NEAR_DAYS else None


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


async def _stargazer_pages(client, owner, repo, stars):
    total = min((stars + 99) // 100, GH_PAGE_CAP)
    if total <= FULL_PAGES:
        wanted, complete = list(range(1, total + 1)), True
    else:
        step = total / SAMPLE_PAGES
        wanted, complete = sorted({max(1, round(1 + i * step)) for i in range(SAMPLE_PAGES)} | {total}), False
    sem = asyncio.Semaphore(10)

    async def one(page):
        async with sem:
            rows = await _get(client, f"/repos/{owner}/{repo}/stargazers", "application/vnd.github.star+json",
                              per_page=100, page=page)
        if not isinstance(rows, list):
            return None
        rows = [r for r in rows if r.get("starred_at")]
        return {"page": page, "times": [datetime.fromisoformat(r["starred_at"].replace("Z", "+00:00")) for r in rows],
                "users": [(r["starred_at"][:10], (r.get("user") or {}).get("node_id")) for r in rows]}

    pages = [p for p in await asyncio.gather(*[one(p) for p in wanted]) if p]
    return pages, complete and len(pages) == len(wanted), total < (stars + 99) // 100


async def _profiles(client, node_ids: list[str]) -> list[dict]:
    """Stargazer profiles in one GraphQL call (needs GITHUB_TOKEN)."""
    if not node_ids or not os.environ.get("GITHUB_TOKEN", "").strip():
        return []
    query = ("query($ids:[ID!]!){nodes(ids:$ids){... on User{location company createdAt "
             "followers{totalCount} repositories{totalCount}}}}")
    try:
        resp = await client.post(GH + "/graphql", headers=_headers(), json={"query": query, "variables": {"ids": node_ids[:100]}})
        return [n for n in (resp.json().get("data") or {}).get("nodes") or [] if n] if resp.status_code == 200 else []
    except (httpx.HTTPError, ValueError):
        return []


def mix(profiles: list[dict], starred_day: str | None = None) -> str:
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
    return (f"抽样 {n} 个 star 用户：填写所在地 {sum(locs.values())} 人，TOP3 {top(locs)}；填写公司 {sum(comps.values())} 人，"
            f"TOP3 {top(comps)}；star 前 30 天内新注册 {fresh} 人（{round(100 * fresh / n)}%）；"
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
        releases, readme, contrib, (pages, complete, capped) = await asyncio.gather(
            _get(client, f"/repos/{owner}/{repo}/releases", per_page=30),
            _get(client, f"/repos/{owner}/{repo}/readme", "application/vnd.github.raw"),
            client.get(f"{GH}/repos/{owner}/{repo}/contributors", headers=_headers(), params={"per_page": 1, "anon": "true"}),
            _stargazer_pages(client, owner, repo, out["stars"]))
        out["releases"] = [{"tag": r.get("tag_name", ""), "date": (r.get("published_at") or "")[:10], "url": r.get("html_url", "")}
                           for r in releases or [] if r.get("published_at")]
        out["readme"] = readme if isinstance(readme, str) else ""
        m = re.search(r'page=(\d+)>; rel="last"', contrib.headers.get("link", "")) if contrib.status_code == 200 else None
        out["contributors"] = int(m[1]) if m else (len(contrib.json()) if contrib.status_code == 200 else 0)
        out["pages"], out["complete"], out["capped"] = pages, complete, capped
        if complete:
            out["daily"] = dict(Counter(t.date().isoformat() for p in pages for t in p["times"]))
            out["peaks"] = daily_peaks(out["daily"])
        else:
            out["daily"], out["peaks"] = {}, velocity_peaks(pages)
        users = [u for p in pages for u in p["users"] if u[1]]
        for pk in out["peaks"]:
            d = date.fromisoformat(pk["day"])
            near = [nid for day, nid in users if abs((date.fromisoformat(day) - d).days) <= WINDOW_DAYS]
            pk["mix"] = mix(await _profiles(client, random.Random(pk["day"]).sample(near, min(SAMPLE_USERS, len(near)))), pk["day"])
        overall = random.Random(owner + repo).sample(users, min(SAMPLE_USERS, len(users)))
        out["mix"] = mix(await _profiles(client, [nid for _, nid in overall]))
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
    name = r"[\s_.-]?".join(re.escape(part) for part in re.split(r"[_.-]+", repo) if part)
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
            reg.add(name, "star_history", f"按月新增 Star（逐条 stargazer 时间戳统计，完整）：{rows}", f"{url}/stargazers", source=SRC_GH)
        elif gh["pages"]:
            pts = "；".join(f"{p['times'][0].date()} 第 {(p['page'] - 1) * 100 + 1:,} 个" for p in gh["pages"][:: max(1, len(gh['pages']) // 20)])
            cap = "；GitHub 只返回前 40,000 个 Star 的时间，之后的增长未覆盖" if gh["capped"] else ""
            reg.add(name, "star_history", f"Star 累计进度（抽样 {len(gh['pages'])} 页 stargazers，每页 100 个连续 Star）：{pts}{cap}",
                    f"{url}/stargazers", source=SRC_GH, confidence="medium")
        else:
            reg.gap(name, "star_history", "未拿到 stargazers 时间戳（限流或无 GITHUB_TOKEN）", "拐点无法定位")
        if gh.get("capped"):
            reg.gap(name, "star_history", "Star 超过 40,000，GitHub 不返回之后的时间戳", "近期拐点可能缺失")
        for p in peak_list:
            how = (f"当天新增 {p['stars']:,} 个 Star，是活跃日中位数 {p['baseline']:g} 的 {p['stars'] / max(p['baseline'], 1):.1f} 倍（逐条时间戳统计）"
                   if p["basis"] == "exact" else
                   f"当时速度约 {p['stars']:,} Star/天，是抽样中位速度 {p['baseline']:g} 的 {p['stars'] / max(p['baseline'], 1):.1f} 倍（第 {p['page']} 页 100 个连续 Star 的实测速度）")
            reg.add(name, "peaks", f"拐点 {p['day']}：{how}；归因窗口为前后 48 小时", f"{url}/stargazers",
                    date=p["day"], source=SRC_GH, confidence="high" if p["basis"] == "exact" else "medium")
            if p.get("mix"):
                reg.add(name, "stargazers", f"拐点 {p['day']} 前后 48 小时内 star 的用户 — {p['mix']}", f"{url}/stargazers",
                        date=p["day"], source=SRC_GH, confidence="medium")
        if not peak_list and gh["pages"]:
            reg.gap(name, "peaks", "Star 曲线平稳，没有单日超过中位数 3 倍的拐点", "按渠道整体贡献写，不做拐点归因")
        if gh.get("mix"):
            reg.add(name, "stargazers", f"全部 star 用户随机抽样 — {gh['mix']}", f"{url}/stargazers", source=SRC_GH, confidence="medium")
        elif gh["pages"]:
            reg.gap(name, "stargazers", "未配置 GITHUB_TOKEN，拿不到 star 用户资料", "地区/公司分布和刷星识别缺失")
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
        if near:
            tag = (f"｜在拐点 {near[0]} 的 48 小时窗口内（{near[1]:+d} 天）" if abs(near[1]) <= WINDOW_DAYS
                   else f"｜距拐点 {near[0]} {near[1]:+d} 天，在窗口外")
        else:
            tag = "｜不在任何拐点前后 7 天内" if day and peak_list else ""
        in_window = bool(near) and abs(near[1]) <= WINDOW_DAYS
        reg.add(name, "content", f"[{ch}] {title}｜发布 {day or '日期未知'}{extra}{tag}", link, date=day, source=source,
                confidence=confidence if in_window or not peak_list else "low")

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
        reg.add(mine["name"], "my_project", "客户未提供自己的项目，复制方案按同类开源项目写", source="客户提供（未经核实）",
                confidence="medium")

    reg.items.sort(key=lambda i: (i["entity"] != name, i["kind"], i["date"]))
    for n, item in enumerate(reg.items, 1):
        item["id"] = f"E{n}"
    return {"audit_date": audit_date, "entities": [target, mine], "registry": reg,
            "data_cost_usd": round(client.spent, 3), "provider_calls": client.calls}
