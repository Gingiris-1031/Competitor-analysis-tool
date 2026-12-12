import asyncio
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from modules.report_v2 import collect as collect_mod
from modules.report_v2 import service
from modules.report_v2.collect import semrush_dbs
from modules.report_v2.chapters import EN_RULES, WRITER_SYSTEM
from modules.report_v2.engine import Engine
from modules.report_v2.evidence import Registry
from modules.report_v2.quick import claim_label
from scripts.report_v2_precompute import specs


def _overview(keywords, traffic):
    return {
        "Organic Keywords": str(keywords),
        "Organic Traffic": str(traffic),
        "Organic Cost": "10",
        "Adwords Keywords": "0",
        "Rank": "1",
    }


class FakeAisaClient:
    def __init__(self, overviews=None):
        self.overviews = overviews or {}
        self.overview_calls = []
        self.keyword_calls = []
        self.competitor_calls = []
        self.channel_calls = []
        self.spent = 0
        self.calls = []

    async def seo_overview(self, dom, db):
        self.overview_calls.append((dom, db))
        return self.overviews.get((dom, db), (None, "empty"))

    async def organic_keywords(self, dom, db):
        self.keyword_calls.append((dom, db))
        return ([{"Keyword": "example", "Position": "1", "Search Volume": "10",
                 "CPC": "1", "Url": f"https://{dom}/"}], None)

    async def organic_competitors(self, dom, db):
        self.competitor_calls.append((dom, db))
        return ([{"Domain": "other.example", "Competitor Relevance": "1",
                 "Common Keywords": "1"}], None)

    async def channels(self, dom, month):
        self.channel_calls.append((dom, month))
        return ([{"channel": "Search", "visits": 10, "share": 1.0}], None)


def _patch_collector(monkeypatch, client, *, stub_site=True):
    async def fake_site(reg, ent):
        return {"social": {}}

    async def fake_pricing(reg, ent):
        return None

    async def fake_mentions(reg, ent, aisa_client):
        return None

    async def fake_social(reg, ent, aisa_client, site):
        return None

    monkeypatch.setattr(collect_mod.aisa, "available", lambda: True)
    monkeypatch.setattr(collect_mod.aisa, "AisaClient", lambda **kwargs: client)
    if stub_site:
        monkeypatch.setattr(collect_mod, "_site", fake_site)
    monkeypatch.setattr(collect_mod, "_pricing", fake_pricing)
    monkeypatch.setattr(collect_mod, "_mentions", fake_mentions)
    monkeypatch.setattr(collect_mod, "_social", fake_social)


def test_entity_keeps_parent_domain_url_and_product_page():
    jira = service._entity("https://www.atlassian.com/software/jira")
    linear = service._entity("https://linear.app/")

    assert jira == {
        "name": "Atlassian",
        "url": "https://www.atlassian.com",
        "page": "https://www.atlassian.com/software/jira",
    }
    assert linear == {"name": "Linear", "url": "https://linear.app"}


def test_product_page_survives_validation_engine_and_precompute_specs():
    spec, err = service.validate({
        "own_url": "https://linear.app",
        "competitor_urls": [{"url": "https://www.atlassian.com/software/jira",
                             "name": "Atlassian (incl. Jira)"}],
    })
    assert err is None
    assert spec["competitors"][0]["page"] == "https://www.atlassian.com/software/jira"

    engine = Engine(spec["brand"], spec["competitors"])
    assert engine.competitors[0]["page"] == "https://www.atlassian.com/software/jira"
    assert engine.competitors[0]["name"] == "Atlassian (incl. Jira)"

    pair_file = Path(__file__).resolve().parents[1] / "scripts/precompute_pairs.json"
    prepared = specs(str(pair_file), ["zh"])
    by_brand = {item["brand"]["name"]: item for item in prepared}

    cursor_comp = by_brand["Cursor"]["competitors"][0]
    assert cursor_comp == {
        "name": "GitHub (incl. Copilot)",
        "url": "https://github.com",
        "page": "https://github.com/features/copilot",
    }
    linear_comp = by_brand["Linear"]["competitors"][0]
    assert linear_comp["name"] == "Atlassian (incl. Jira)"
    assert linear_comp["page"] == "https://www.atlassian.com/software/jira"
    assert by_brand["Vercel"]["competitors"][0] == {
        "name": "Netlify",
        "url": "https://www.netlify.com",
    }


def test_report_uses_brand_database_for_every_entity(monkeypatch):
    client = FakeAisaClient({
        ("brand.com", "us"): (_overview(10, 100), None),
        ("rival.in", "us"): (_overview(3, 30), None),
        ("rival.in", "in"): (_overview(30, 300), None),
    })
    _patch_collector(monkeypatch, client)

    result = asyncio.run(collect_mod.collect(
        {"name": "Brand", "url": "https://brand.com"},
        [{"name": "Rival", "url": "https://rival.in"}],
        use_similarweb=False,
    ))

    rival_calls = [call for call in client.overview_calls
                   if call[0] in {"rival.in", "www.rival.in"}]
    assert rival_calls == [("rival.in", "us"), ("www.rival.in", "us")]
    assert client.overview_calls.count(("brand.com", "us")) == 1
    seo_items = [item for item in result["registry"].items
                 if item["kind"] in {"seo", "keywords", "seo_competitors"}]
    assert seo_items
    assert all(parse_qs(urlparse(item["url"]).query)["db"] == ["us"] for item in seo_items)
    brand_seo = next(item for item in seo_items if item["entity"] == "Brand" and item["kind"] == "seo")
    competitor_seo = next(item for item in seo_items if item["entity"] == "Rival" and item["kind"] == "seo")
    assert f"按 {len(semrush_dbs('brand.com'))} 个国家库比较" in brand_seo["claim"]
    assert "本报告所有竞品都用 US 库对比" in brand_seo["claim"]
    assert "与Brand使用同一个 US 库，数字可直接对比" in competitor_seo["claim"]
    assert asyncio.run(collect_mod.best_semrush_db(client, "rival.in"))[0] == "in"


def test_competitor_empty_in_report_database_has_explicit_gap(monkeypatch):
    client = FakeAisaClient({
        ("brand.com", "us"): (_overview(10, 100), None),
        ("rival.in", "in"): (_overview(30, 300), None),
    })
    _patch_collector(monkeypatch, client)

    result = asyncio.run(collect_mod.collect(
        {"name": "Brand", "url": "https://brand.com"},
        [{"name": "Rival", "url": "https://rival.in"}],
        use_similarweb=False,
    ))

    rival_seo = [item for item in result["registry"].items if item["entity"] == "Rival"
                 and item["kind"] in {"seo", "keywords", "seo_competitors"}]
    assert not rival_seo
    gap = next(gap for gap in result["registry"].gaps if gap["entity"] == "Rival" and gap["kind"] == "seo")
    assert gap["reason"] == (
        "Semrush US 库没有收录 rival.in 的自然搜索词；为了和Brand可比，没有换用其他国家库"
    )
    assert gap["impact"] == "该竞品的 SEO 只能用官网和网页搜索推断，不能写成「没有搜索数据」或「0 流量」"
    assert [call for call in client.overview_calls if call[0] in {"rival.in", "www.rival.in"}] == [
        ("rival.in", "us"), ("www.rival.in", "us")]


def test_brand_without_url_uses_market_database_or_us(monkeypatch):
    for market_db, expected_db in ((None, "us"), ("ca", "ca")):
        client = FakeAisaClient({("rival.com", expected_db): (_overview(5, 50), None)})
        _patch_collector(monkeypatch, client)

        asyncio.run(collect_mod.collect(
            {"name": "Brand"},
            [{"name": "Rival", "url": "https://rival.com"}],
            market_db=market_db,
            use_similarweb=False,
        ))

        assert client.overview_calls == [("rival.com", expected_db), ("www.rival.com", expected_db)]


def test_semrush_host_probe_prefers_www_when_its_exact_host_has_more_data():
    from modules.report_v2.collect import _seo, best_semrush_db

    apex = {**_overview(20, 91), "Domain": "wix.com"}
    www = {**_overview(250434, 1755845), "Domain": "www.wix.com"}
    client = FakeAisaClient({
        ("wix.com", "us"): (apex, None),
        ("www.wix.com", "us"): (www, None),
    })

    db, overview, answered = asyncio.run(best_semrush_db(client, "wix.com", "us"))

    assert db == "us"
    assert overview["Domain"] == "www.wix.com"
    assert {call for call in client.overview_calls if call[1] == "us"} == {
        ("wix.com", "us"), ("www.wix.com", "us")}
    assert answered.count("us") == 1

    client.overview_calls.clear()
    reg = Registry("2026-12-12")
    asyncio.run(_seo(reg, {"name": "Wix", "url": "https://www.wix.com", "role": "competitor"},
                     client, "us", brand_name="Framer"))

    assert client.overview_calls == [("wix.com", "us"), ("www.wix.com", "us")]
    assert client.keyword_calls == [("www.wix.com", "us")]
    assert client.competitor_calls == [("www.wix.com", "us")]
    assert all(item["url"] == "https://www.semrush.com/analytics/overview/?q=www.wix.com&db=us"
               for item in reg.items)


def test_semrush_host_probe_keeps_apex_when_www_is_empty():
    from modules.report_v2.collect import best_semrush_db

    apex = {**_overview(35644, 160541), "Domain": "framer.com"}
    client = FakeAisaClient({
        ("framer.com", "us"): (apex, None),
        ("www.framer.com", "us"): (None, "empty"),
    })

    db, overview, answered = asyncio.run(best_semrush_db(client, "framer.com", "us"))

    assert db == "us"
    assert overview["Domain"] == "framer.com"
    assert answered.count("us") == 1


def test_english_claim_labels_translate_report_scope_and_database_text():
    claim = (
        "【github.com 整站数据，不只是 /features/copilot】 "
        "自然关键词 10 个；本报告所有竞品都用 US 库对比；与Atlassian使用同一个 US 库，数字可直接对比"
    )
    translated = claim_label(claim, "en")

    assert "[github.com whole-site data, not only /features/copilot] " in translated
    assert "all competitors in this report use the US database for comparison" in translated
    assert "uses the same US database as Atlassian, so the figures can be compared directly" in translated
    assert not any("\u4e00" <= char <= "\u9fff" for char in translated)


def test_both_writer_prompts_require_whole_domain_attribution():
    zh_rule = (
        "证据标了「整站数据」的，正文必须写成该域名整站（例如「github.com 整站」），"
        "不能写成单个产品的流量、关键词或优势；域名早于该产品上线的历史不能算到这个产品头上。"
    )
    en_rule = (
        'Evidence marked as whole-site data must be written as the whole domain '
        '(e.g. "github.com as a whole"), never as the single product\'s traffic, '
        'keywords or advantage; domain history from before the product launched is not the product\'s history.'
    )

    assert zh_rule in WRITER_SYSTEM
    assert en_rule in EN_RULES


def test_scoped_entity_fetches_product_page_and_marks_parent_domain_data(monkeypatch):
    from modules import website

    client = FakeAisaClient({
        ("brand.com", "us"): (_overview(10, 100), None),
        ("atlassian.com", "us"): (_overview(5, 50), None),
    })
    _patch_collector(monkeypatch, client, stub_site=False)
    fetched = []

    async def fake_analyze(url):
        fetched.append(url)
        return {
            "current_site": {
                "title": "Jira project management software",
                "slogan": "Plan and track work",
                "meta_description": "Project management for teams",
                "features": {},
                "nav_links": [],
                "social_links": {},
            },
            "deep_timeline": [{"date": "1996-01-01", "title": "Old domain content"}],
            "first_seen": "1996-01-01",
            "current_owner_since": "2000-01-01",
        }

    monkeypatch.setattr(website, "analyze_website", fake_analyze)
    page = "https://www.atlassian.com/software/jira"
    result = asyncio.run(collect_mod.collect(
        {"name": "Brand", "url": "https://brand.com"},
        [{"name": "Atlassian (incl. Jira)", "url": "https://www.atlassian.com", "page": page}],
        use_similarweb=True,
    ))

    assert page in fetched
    assert result["entities"][1]["page"] == page
    jira_items = [item for item in result["registry"].items if item["entity"] == "Atlassian (incl. Jira)"]
    prefix = "【atlassian.com 整站数据，不只是 /software/jira】"
    scoped_items = [item for item in jira_items if item["kind"] in
                    {"seo", "keywords", "seo_competitors", "channels"}]
    assert {"seo", "keywords", "seo_competitors", "channels"} <= {item["kind"] for item in scoped_items}
    assert all(item["claim"].startswith(prefix) for item in scoped_items)
    seo_row = next(item for item in scoped_items if item["kind"] == "seo")
    appendix_claim = claim_label(seo_row["claim"], "en")[:140]
    assert "organic keywords 5" in appendix_claim
    site_item = next(item for item in jira_items if item["kind"] == "site_current")
    assert site_item["url"] == page
    assert not any(item["kind"] == "site_history" for item in jira_items)
    gaps = [gap for gap in result["registry"].gaps if gap["entity"] == "Atlassian (incl. Jira)"]
    assert any(gap["kind"] == "scope" and gap["reason"] ==
               f"{page} 是 atlassian.com 下的产品页，流量、关键词、SEO 数据只能按 atlassian.com 整站取得"
               for gap in gaps)
    assert any(gap["kind"] == "scope" and gap["impact"] ==
               f"正文必须写成「atlassian.com 整站」，不能写成 {page} 这个产品本身的流量、关键词或优势"
               for gap in gaps)
    assert any(gap["kind"] == "site_history" and gap["reason"] ==
               f"{page} 是 atlassian.com 下的一个产品页，域名历史存档属于 "
               "atlassian.com 整站，不是这个产品页的历史"
               for gap in gaps)
    assert any(gap["kind"] == "site_history" and gap["impact"] ==
               f"A3 版本对比只能用当前产品页；不能把 atlassian.com 早年的转型或打法写成 {page} 的"
               for gap in gaps)


def test_scoped_social_evidence_is_marked_as_parent_wide(monkeypatch):
    from modules import website
    from modules.report_v2.collect import _site, _social

    page = "https://github.com/features/copilot"

    async def fake_analyze(url):
        return {
            "current_site": {
                "title": "GitHub Copilot",
                "slogan": "Your AI pair programmer",
                "meta_description": "Build with Copilot",
                "features": {},
                "nav_links": [],
                "social_links": {"twitter": {"url": "https://x.com/github"}},
            },
            "deep_timeline": [],
        }

    class FakeSocialClient:
        async def x_profile(self, handle):
            return ({
                "followers": 1000,
                "following": 100,
                "statusesCount": 500,
                "createdAt": "2010-01-01",
                "description": "GitHub",
            }, None)

        async def x_recent(self, handle):
            return ([{
                "date": "2026-12-10",
                "likes": 3,
                "replies": 1,
                "reposts": 2,
                "views": 100,
                "text": "Product update",
                "url": "https://x.com/github/status/1",
            }], None)

    monkeypatch.setattr(website, "analyze_website", fake_analyze)
    ent = {"name": "GitHub (incl. Copilot)", "url": "https://github.com", "page": page}
    reg = Registry("2026-12-12")
    site = asyncio.run(_site(reg, ent))
    asyncio.run(_social(reg, ent, FakeSocialClient(), site))

    prefix = "【github.com 整站数据，不只是 /features/copilot】"
    social_items = [item for item in reg.items if item["kind"] in {"social_links", "social_x", "posts"}]
    assert {item["kind"] for item in social_items} == {"social_links", "social_x", "posts"}
    assert all(item["claim"].startswith(prefix) for item in social_items)
    assert sum(item["kind"] == "posts" for item in social_items) == 2


def _site_timeline(monkeypatch, snapshots, *, owner_since=None, first_seen="1996-01-01",
                   name="Cursor", url="https://cursor.com"):
    from modules import website
    from modules.report_v2.collect import _site

    async def fake_analyze(url):
        return {
            "current_site": {
                "title": "Cursor",
                "slogan": "An editor for software development",
                "meta_description": "Cursor is an AI code editor",
                "features": {},
                "nav_links": [],
                "social_links": {},
            },
            "deep_timeline": snapshots,
            "first_seen": first_seen,
            "current_owner_since": owner_since,
        }

    monkeypatch.setattr(website, "analyze_website", fake_analyze)
    reg = Registry("2026-12-12")
    asyncio.run(_site(reg, {"name": name, "url": url}))
    return reg


def test_archive_filter_drops_pre_product_snapshots_and_uses_kept_first_seen(monkeypatch):
    snapshots = [
        {"date": "1996-01-01", "title": "Welcome to our homepage", "slogan": "Welcome"},
        {"date": "2004-01-01", "title": "Domain for sale", "slogan": "This domain"},
        {"date": "2023-01-01", "title": "Cursor - The AI Code Editor",
         "slogan": "Meet Cursor", "meta_description": "Cursor is an editor",
         "archive_url": "https://web.archive.org/web/20230101/https://cursor.com/"},
    ]

    reg = _site_timeline(monkeypatch, snapshots)

    timeline = [item for item in reg.items if item["kind"] == "site_history"
                and "存档：" in item["claim"] and "Wayback 最早有效存档" not in item["claim"]]
    first_seen = next(item for item in reg.items if "Wayback 最早有效存档" in item["claim"])
    assert len(timeline) == 1
    assert "2023-01-01" in timeline[0]["claim"]
    assert "2023-01-01" in first_seen["claim"]
    assert first_seen["url"] == "https://web.archive.org/web/*/cursor.com"
    gap = next(gap for gap in reg.gaps if gap["kind"] == "site_history" and "Wayback 存档" in gap["reason"])
    assert gap["reason"] == "2 份 cursor.com Wayback 存档未通过日期、所有权、名称或页面内容筛选，已排除"
    assert gap["impact"] == "不能把已排除的存档写成Cursor的历史"


def test_current_owner_cutoff_excludes_older_matching_snapshots(monkeypatch):
    snapshots = [
        {"date": "1996-01-01", "title": "Cursor's first product"},
        {"date": "2004-01-01", "title": "Cursor was a domain for sale"},
        {"date": "2023-01-01", "title": "Cursor - The AI Code Editor", "slogan": "Meet Cursor"},
    ]

    reg = _site_timeline(monkeypatch, snapshots, owner_since="2023-01-01")

    timeline = [item for item in reg.items if item["kind"] == "site_history"
                and "存档：" in item["claim"] and "Wayback 最早有效存档" not in item["claim"]]
    first_seen = next(item for item in reg.items if "Wayback 最早有效存档" in item["claim"])
    assert len(timeline) == 1 and "2023-01-01" in timeline[0]["claim"]
    assert "2023-01-01" in first_seen["claim"]
    gap = next(gap for gap in reg.gaps if gap["kind"] == "site_history" and "Wayback 存档" in gap["reason"])
    assert gap["reason"].startswith("2 份 cursor.com Wayback 存档")


def test_archive_filter_keeps_owner_snapshots_when_tokens_are_empty(monkeypatch):
    reg = _site_timeline(monkeypatch, [
        {"date": "2020-01-01", "title": "A previous site"},
        {"date": "2023-01-01", "title": "A new developer tool"},
        {"date": "2024-01-01", "title": "A software editor"},
    ], owner_since="2023-01-01", name="v0", url="https://v0.app")

    timeline = [item for item in reg.items if item["kind"] == "site_history"
                and "存档：" in item["claim"] and "Wayback 最早有效存档" not in item["claim"]]
    assert len(timeline) == 2
    assert "2023-01-01" in timeline[0]["claim"]
    assert "2024-01-01" in timeline[1]["claim"]
    assert not any("没有可用的历史存档" in gap["reason"] for gap in reg.gaps)


def test_archive_filter_keeps_snapshots_without_a_product_name_match(monkeypatch):
    reg = _site_timeline(monkeypatch, [
        {"date": "1996-01-01", "title": "Welcome to this site"},
        {"date": "2023-01-01", "title": "A new software development tool"},
    ])

    timeline = [item for item in reg.items if item["kind"] == "site_history"
                and "存档：" in item["claim"] and "Wayback 最早有效存档" not in item["claim"]]
    assert len(timeline) == 2
    assert "1996-01-01" in timeline[0]["claim"]
    assert "2023-01-01" in timeline[1]["claim"]
    assert not any(gap["kind"] == "site_history" and "Wayback 存档" in gap["reason"] for gap in reg.gaps)


def test_archive_filter_excludes_empty_name_matching_placeholder(monkeypatch):
    reg = _site_timeline(monkeypatch, [
        {
            "date": "2002-01-01",
            "title": "Vercel",
            "section_count": 0,
            "meta_description": "",
            "structure_summary": [],
        },
        {
            "date": "2020-01-01",
            "title": "Vercel deployment platform",
            "section_count": 4,
            "meta_description": "Deploy and scale websites",
            "structure_summary": ["hero", "features"],
        },
    ], name="Vercel", url="https://vercel.com")

    timeline = [item for item in reg.items if item["kind"] == "site_history"
                and "存档：" in item["claim"] and "Wayback 最早有效存档" not in item["claim"]]
    first_seen = next(item for item in reg.items if "Wayback 最早有效存档" in item["claim"])
    dropped = next(gap for gap in reg.gaps if "Wayback 存档" in gap["reason"])

    assert len(timeline) == 1
    assert "2020-01-01" in timeline[0]["claim"]
    assert "2020-01-01" in first_seen["claim"]
    assert dropped["reason"].startswith("1 份 vercel.com Wayback 存档")


def test_all_empty_archive_timeline_reports_no_usable_history(monkeypatch):
    reg = _site_timeline(monkeypatch, [
        {"date": "2002-01-01", "title": "Vercel", "section_count": 0, "structure_summary": []},
        {"date": "2005-01-01", "title": "Vercel", "section_count": None, "structure_summary": []},
    ], name="Vercel", url="https://vercel.com")

    assert not any(item["kind"] == "site_history" and "存档：" in item["claim"] for item in reg.items)
    assert any(gap["kind"] == "site_history" and "没有可用的历史存档" in gap["reason"]
               for gap in reg.gaps)


def test_suggest_competitors_reads_overlap_from_the_winning_host(monkeypatch):
    from modules.report_v2 import aisa

    client = FakeAisaClient({
        ("wix.com", "us"): ({**_overview(20, 91), "Domain": "wix.com"}, None),
        ("www.wix.com", "us"): ({**_overview(250434, 1755845), "Domain": "www.wix.com"}, None),
    })

    async def no_summary(url):
        return ""

    async def competitors(dom, db, limit=8):
        client.competitor_calls.append((dom, db))
        return [], None

    client.organic_competitors = competitors
    monkeypatch.setattr(aisa, "AisaClient", lambda **kwargs: client)
    monkeypatch.setattr(service, "_homepage_summary", no_summary)
    monkeypatch.setattr(collect_mod, "SEMRUSH_DBS", ("us",))
    service._suggest_cache.pop("wix.com", None)

    asyncio.run(service.suggest_competitors("https://wix.com"))

    assert client.competitor_calls == [("www.wix.com", "us")]
