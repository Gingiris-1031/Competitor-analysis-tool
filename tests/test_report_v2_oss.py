import asyncio
from datetime import datetime, timedelta, timezone

from modules.report_v2 import chapters as C, oss, scorer as S, service


def test_parse_repo_accepts_urls_and_short_names():
    assert oss.parse_repo("https://github.com/openagents-org/openagents/tree/main") == ("openagents-org", "openagents")
    assert oss.parse_repo("git@github.com:a/b.git") == ("a", "b")
    assert oss.parse_repo("a/b") == ("a", "b")
    assert oss.parse_repo("lovable.dev") is None
    assert oss.parse_repo("github.com/a/issues") is None


def test_validate_oss_makes_repo_the_competitor_and_user_project_the_brand():
    spec, err = service.validate({"repo": "github.com/a/b", "lang": "en"}, "oss")
    assert err is None and spec["kind"] == "oss" and spec["repo"] == "a/b"
    assert spec["competitors"] == [{"name": "a/b", "url": "https://github.com/a/b", "repo": "a/b"}]
    assert spec["brand"]["url"] == ""
    spec, _ = service.validate({"repo": "a/b", "my_url": "github.com/me/mine"}, "oss")
    assert spec["brand"] == {"name": "me/mine", "url": "https://github.com/me/mine"}
    assert service.validate({"repo": "nope"}, "oss")[1]
    assert service.validate({"repo": "a/b", "my_url": "https://github.com/a/b"}, "oss")[1]
    assert service.KINDS["oss"]["task"] == "diagnose_oss_repo"


def test_oss_chapters_and_rubric_are_complete():
    a, b = C.chapter_set("oss")
    assert [c[0] for c in a] == ["A1", "A2", "A3", "A4", "A5"] and [c[0] for c in b] == ["B3", "B6"]
    rubric = S.rubric_for("oss")
    assert sum(r[2] for r in rubric) == 100
    ids = {c[0] for c in a + b} | {"card", "A0"}
    assert all(set(r[3]) <= ids for r in rubric)


def test_daily_peaks_need_three_times_the_median_and_a_week_apart():
    daily = {f"2025-01-{d:02d}": 5 for d in range(1, 29)}
    daily.update({"2025-01-10": 300, "2025-01-12": 200, "2025-01-25": 90})
    peaks = oss.daily_peaks(daily)
    assert [p["day"] for p in peaks] == ["2025-01-10", "2025-01-25"]
    assert oss.daily_peaks({"2025-01-01": 10, "2025-01-02": 12}) == []


def test_wayback_peaks_use_rate_between_snapshots():
    pts = [("2026-01-01", 1000), ("2026-02-01", 1300), ("2026-03-01", 1600), ("2026-04-01", 1900),
           ("2026-07-01", 2200), ("2026-08-01", 9000), ("2026-09-01", 9300)]
    peaks = oss.wayback_peaks(pts, after="2026-05-31")
    assert len(peaks) == 1 and peaks[0]["lo"] == "2026-07-01" and peaks[0]["hi"] == "2026-08-01"
    assert oss.near_peak("2026-07-20", peaks)[0] == peaks[0]["day"] and oss.in_window("2026-07-20", peaks[0])
    assert oss.wayback_peaks(pts[:3]) == []


def test_parse_stars_from_archived_repo_page():
    html = '<span id="repo-stars-counter-star" aria-label="79381 users starred this repository" title="79,381">79.4k</span>'
    assert oss.parse_stars(html) == 79381
    assert oss.parse_stars("<html></html>") is None


def test_near_peak_and_dates():
    peaks = [{"day": "2025-01-10"}]
    assert oss.near_peak("2025-01-11", peaks) == ("2025-01-10", 1)
    assert oss.near_peak("2025-01-30", peaks) is None
    assert oss.parse_date("Mar 3, 2024") == "2024-03-03"
    assert oss.parse_date("3 days ago", datetime(2025, 1, 10).date()) == "2025-01-07"
    assert oss.channel_of("https://news.ycombinator.com/item?id=1") == "hacker_news"


def test_mix_reports_location_company_and_low_signal_accounts():
    profiles = [{"location": "Berlin, Germany", "company": "@acme", "createdAt": "2025-01-05T00:00:00Z",
                 "followers": {"totalCount": 0}, "repositories": {"totalCount": 0}},
                {"location": "Shanghai, China", "company": "", "createdAt": "2015-01-01T00:00:00Z",
                 "followers": {"totalCount": 9}, "repositories": {"totalCount": 3}}]
    text = oss.mix(profiles, "2025-01-10")
    assert "抽样 2 个" in text and "Germany 1" in text and "acme 1" in text
    assert "新注册 1 人（50%）" in text and "零仓库 1 人（50%）" in text


def test_collect_oss_tags_content_inside_the_48h_window(monkeypatch):
    async def fake_github(owner, repo, deep=True):
        return {"stars": 1200, "forks": 30, "open_issues": 4, "contributors": 7, "created_at": "2024-12-01",
                "pushed_at": "2025-02-01", "language": "Python", "license": "MIT", "description": "d", "topics": [],
                "releases": [{"tag": "v0.1", "date": "2025-01-09", "url": "https://github.com/a/tool/releases/v0.1"}],
                "readme": "# tool\n\nA fast local agent runner for teams\n\n## Quick start\n```bash\npip install tool\n```",
                "points": [("2025-01-01", 100), ("2025-02-01", 1200)], "fork_mix": "",
                "daily": {"2025-01-10": 400, "2025-01-03": 5, "2025-01-04": 6},
                "peaks": [{"day": "2025-01-10", "stars": 400, "basis": "exact", "baseline": 6, "mix": "抽样 50 个 star 用户"}],
                "mix": "抽样 100 个 star 用户"}

    async def fake_hn(owner, repo):
        return [{"title": "Show HN: tool", "url": "https://news.ycombinator.com/item?id=1", "date": "2025-01-09",
                 "points": 320, "comments": 80, "links_repo": True}]

    async def fake_search(self, q, count=6):
        return [{"title": "tool on reddit", "url": "https://www.reddit.com/r/x/1", "snippet": "tool rocks", "age": "2025-03-01"}], None

    monkeypatch.setattr(oss, "_github", fake_github)
    monkeypatch.setattr(oss, "_hn", fake_hn)
    monkeypatch.setattr(oss.aisa.AisaClient, "web_search", fake_search)
    col = asyncio.run(oss.collect_oss({"name": "a/tool", "url": "https://github.com/a/tool", "repo": "a/tool"},
                                      {"name": "你的项目", "url": ""}))
    items = col["registry"].items
    hn = next(i for i in items if "Show HN" in i["claim"])
    assert "48 小时窗口内（-1 天）" in hn["claim"] and hn["confidence"] == "high"
    reddit = next(i for i in items if "reddit" in i["claim"])
    assert reddit["confidence"] == "low" and "不在任何拐点前后 7 天内" in reddit["claim"]
    assert any(i["kind"] == "peaks" and "400" in i["claim"] for i in items)
    assert any(i["kind"] == "releases" and "-1 天" in i["claim"] for i in items)
    assert any(i["kind"] == "readme" and "有快速开始" in i["claim"] for i in items)
    assert [i["id"] for i in items] == [f"E{n}" for n in range(1, len(items) + 1)]
    assert any(g["kind"] == "referrals" for g in col["registry"].gaps)



def test_repo_match_is_whole_word_and_exact_link():
    assert oss._links_repo("see https://github.com/acme/tool", "acme", "tool")
    assert not oss._links_repo("https://github.com/acme/toolkit", "acme", "tool")
    assert oss._about("Show HN: tool, a fast CLI", "acme", "tool")
    assert not oss._about("Show HN: toolkit for agents", "acme", "tool")
    assert not oss._about("pytorch-lightning 2.0 released", "pytorch", "pytorch")
    assert oss._about("Open WebUI adds MCP support", "open-webui", "open-webui")
    assert oss._about("用open-webui搭了个本地助手", "open-webui", "open-webui")
