import asyncio
import os
import time
import re
import unittest
from unittest import mock

from modules.report_v2 import aisa, redlines as R, service
from modules.report_v2.engine import render_card
from modules.report_v2.evidence import Registry, blocked_reason

CARD = {
    "verdict": "Creem 靠按笔抽成赢下独立开发者", "verdict_confidence": "中", "verdict_evidence": ["E1"],
    "pivots": {"text": "未见明确转折", "confidence": "低", "evidence": []},
    "best_channel": {"text": "自然搜索", "confidence": "中", "evidence": ["E1"]},
    "borrow": [{"text": f"借鉴{i}", "confidence": "中", "evidence": []} for i in range(3)],
    "avoid": [{"text": f"坑{i}", "confidence": "中", "evidence": []} for i in range(3)],
    "actions": [{"action": f"动作{i}", "why": "因为", "budget": "$300", "owner": "增长", "metric": "注册 30",
                 "stop_rule": "两周无注册停", "confidence": "中", "evidence": [], "chapter": "B3"} for i in range(3)],
}


class AisaClientTests(unittest.TestCase):
    def test_semrush_csv_uses_semicolons(self):
        rows = aisa._parse_csv("Keyword;Position;Search Volume\nlovable;1;135000\n\n")
        self.assertEqual(rows, [{"Keyword": "lovable", "Position": "1", "Search Volume": "135000"}])

    def test_missing_key_never_calls_provider(self):
        with mock.patch.dict(os.environ, {"AISA_API_KEY": ""}):
            data, err = asyncio.run(aisa.AisaClient().get("/semrush/domain-overview", {}))
        self.assertIsNone(data)
        self.assertEqual(err, "aisa_key_missing")

    def test_budget_is_reserved_before_dispatch(self):
        client = aisa.AisaClient(budget_usd=0.25)
        with mock.patch.dict(os.environ, {"AISA_API_KEY": "k"}):
            data, err = asyncio.run(client.get("/similarweb/website-traffic-snapshot", {}))
        self.assertEqual(err, "report_data_budget_reached")
        self.assertEqual(client.spent, 0)
        self.assertEqual(client.calls, [])


class EvidenceTests(unittest.TestCase):
    def test_challenge_and_error_pages_are_rejected(self):
        self.assertTrue(blocked_reason("Just a moment...", "Checking your browser"))
        self.assertTrue(blocked_reason("We hit a snag"))
        self.assertIsNone(blocked_reason("Creem — payments for AI startups"))

    def test_registry_ids_and_gaps(self):
        reg = Registry("2026-12-07")
        first = reg.add("Creem", "seo", "自然关键词 1,200", url="https://x", source="Semrush")
        reg.gap("Creem", "channels", "未采集全渠道占比")
        self.assertEqual(first, "E1")
        self.assertEqual(reg.ids(), {"E1"})
        text = reg.render(("seo", "channels"))
        self.assertIn("E1", text)
        self.assertIn("不代表不存在", text)


class RedlineTests(unittest.TestCase):
    def check(self, chapters, card=CARD, ids=frozenset({"E1"})):
        return {i["type"] for i in R.check(chapters, card, set(ids), "zh", "2026-12-07")}

    def test_clean_chapter_passes(self):
        text = "## A4\nCreem 自然流量约 1.2 万（置信度：中｜E1）。\n判断依据为搜索信号（置信度：中）。\n**所以我们该：** 做 SEO。"
        self.assertEqual(self.check({"A4": text}), set())

    def test_unsourced_number_unknown_id_and_blocked_text(self):
        text = "Waffo 月访问 5 万。\nCreem 很强（置信度：高｜E9）。\nOne more step 页面（置信度：低）。\n**所以我们该：** 做。"
        found = self.check({"A4": text})
        self.assertTrue({"unsourced_number", "unknown_citation", "blocked_page_text"} <= found)

    def test_b_chapters_allow_budget_assumptions(self):
        text = "| Reddit | 预算 $200 | 目标 20 个注册 |\n**所以我们该：** 投放。"
        self.assertEqual(self.check({"B3": text}), set())

    def test_future_dates_and_english_leak(self):
        leak = "This is a long English paragraph that was never translated into Chinese for the reader at all."
        found = self.check({"A1": f"分析日期：2026-06（置信度：中）。\n{leak}\n置信度：中\n**所以我们该：** 改。"})
        self.assertTrue({"future_date", "english_leak"} <= found)

    def test_incomplete_card_is_a_redline(self):
        card = dict(CARD, actions=CARD["actions"][:2])
        issues = R.check({}, card, set(), "zh", "2026-12-07")
        self.assertTrue(any(i["type"] == "card_incomplete" for i in R.redlines(issues)))

    def test_render_card_has_action_table(self):
        md = render_card(CARD)
        self.assertIn("| 动作 | 为什么 | 预算 | 负责人 | 指标 | 停止条件 |", md)
        self.assertEqual(md.count("| 动作"), 4)


if __name__ == "__main__":
    unittest.main()


class TransactionFeePricingTests(unittest.TestCase):
    def test_fee_page_with_calculator_months_is_not_a_subscription(self):
        from bs4 import BeautifulSoup
        from modules.pricing import _extract_pricing
        html = ("<h1>One plan. No hidden fees.</h1><p>per transaction</p><p>3.9%+$0.5</p>"
                "<p>No setup fees, no monthly charges, no surprises.</p>"
                "<div>Example: Pancake Monthly · 1 month $30</div><div>Your net revenue $9,510.00 /month</div>"
                "<p>Stripe 5.6% + $0.30 / transaction</p><p>3.9% + $0.50 per transaction</p>")
        soup = BeautifulSoup(html, "html.parser")
        result = _extract_pricing(soup, soup.get_text("\n", strip=True), "https://example.com/pricing", "Waffo")
        self.assertEqual(result["model"], "transaction-fee")
        self.assertEqual(result["transaction_fee"]["percent"], 3.9)
        self.assertEqual(result["transaction_fee"]["fixed_usd"], 0.5)


class PriceCardTests(unittest.TestCase):
    def test_yearly_total_is_not_read_as_the_monthly_price(self):
        from bs4 import BeautifulSoup
        from modules.pricing import _extract_pricing
        html = ("<section><div><h3>Business</h3><span>$39.99</span><span>/month</span><p>Save 20%</p>"
                "<p>Billed $479.88 Annually</p><ul><li>10,000 credits</li></ul></div>"
                "<div><h3>Pro</h3><span>$25.49</span><span>/month</span><p>Billed $299.88 Annually</p>"
                "<ul><li>5,000 credits</li></ul></div></section>")
        soup = BeautifulSoup(html, "html.parser")
        tiers = _extract_pricing(soup, soup.get_text("\n", strip=True), "https://x.test/pricing", "T")["tiers"]
        self.assertEqual([(t["name"], t["price_monthly"], t["price_annual_monthly"]) for t in tiers],
                         [("Business", 39.99, 39.99), ("Pro", 25.49, 25.49)])
        self.assertTrue(all(t.get("annual_only") for t in tiers))

    def test_monthly_and_annual_tabs_fold_into_one_tier(self):
        from bs4 import BeautifulSoup
        from modules.pricing import _extract_pricing
        html = ("<section><div><h3>Basic</h3><span>$9.99</span><span>/month</span><ul><li>1,000 credits</li></ul></div>"
                "<div><h3>Pro</h3><span>$29.99</span><span>/month</span><ul><li>5,000 credits</li></ul></div></section>"
                "<section><div><h3>Basic</h3><span>$8.99</span><span>/month</span><p>Billed $107.88 Annually</p>"
                "<ul><li>1,000 credits</li></ul></div>"
                "<div><h3>Pro</h3><span>$25.49</span><span>/month</span><p>Billed $299.88 Annually</p>"
                "<ul><li>5,000 credits</li></ul></div></section>")
        soup = BeautifulSoup(html, "html.parser")
        tiers = _extract_pricing(soup, soup.get_text("\n", strip=True), "https://x.test/pricing", "T")["tiers"]
        self.assertEqual([(t["name"], t["price_monthly"], t["price_annual_monthly"], t.get("annual_only")) for t in tiers],
                         [("Basic", 9.99, 8.99, None), ("Pro", 29.99, 25.49, None)])

    def test_monthly_and_annual_rate_in_one_card(self):
        from bs4 import BeautifulSoup
        from modules.pricing import _extract_pricing
        html = "<div><h3>Basic</h3><p>$9.99/month</p><p>$8.99/month billed yearly</p><ul><li>1,000 credits</li></ul></div>"
        soup = BeautifulSoup(html, "html.parser")
        tier = _extract_pricing(soup, soup.get_text("\n", strip=True), "https://x.test/pricing", "T")["tiers"][0]
        self.assertEqual((tier["price_monthly"], tier["price_annual_monthly"]), (9.99, 8.99))


    def test_annual_only_rate_is_not_called_monthly(self):
        from bs4 import BeautifulSoup
        from modules.pricing import _extract_pricing
        html = "<div><h3>Basic</h3><p>$10/month billed annually</p><ul><li>1 seat</li></ul></div>"
        soup = BeautifulSoup(html, "html.parser")
        tier = _extract_pricing(soup, soup.get_text("\n", strip=True), "https://x.test/pricing", "T")["tiers"][0]
        self.assertEqual((tier["price_annual_monthly"], tier.get("annual_only")), (10.0, True))

    def test_billed_annually_label_goes_to_the_nearest_amount(self):
        from modules.pricing import _card_prices
        self.assertEqual(_card_prices("Pro $39.99/month billed annually ($479.88)"), [(39.99, "annual_rate"), (479.88, "year")])
        self.assertEqual(_card_prices("$12/month Billed annually $10/month"), [(12.0, "month"), (10.0, "annual_rate")])
        self.assertEqual(_card_prices("Business $39.99 /month Billed $479.88 Annually"), [(39.99, "annual_rate"), (479.88, "year")])
        self.assertEqual(_card_prices("$15/month or $150/year"), [(15.0, "month"), (150.0, "year")])
        self.assertEqual(_card_prices("$20/month billed monthly or $240/year billed annually"),
                         [(20.0, "month"), (240.0, "year")])
        self.assertEqual(_card_prices("$20/month or $235/year, billed annually"), [(20.0, "month"), (235.0, "year")])
        self.assertEqual(_card_prices("$10/month, billed at $120 annually"), [(10.0, "annual_rate"), (120.0, "year")])
        self.assertEqual(_card_prices("$120 annually $15/month"), [(120.0, "year"), (15.0, "month")])

    def test_text_fallback_keeps_annual_only_plans(self):
        from modules.pricing import _regex_extract_tiers
        tier = _regex_extract_tiers("Basic\n$10/month billed annually")[0]
        self.assertEqual((tier["price_annual_monthly"], tier.get("annual_only")), (10.0, True))

    def test_semrush_database_follows_the_country_with_the_most_data(self):
        import asyncio
        from modules.report_v2.collect import _seo, best_semrush_db, semrush_dbs
        from modules.report_v2.evidence import Registry

        self.assertEqual(semrush_dbs("shop.in")[:2], ["in", "us"])
        self.assertEqual(semrush_dbs("shop.co.uk")[0], "uk")
        self.assertEqual(semrush_dbs("tool.ai")[0], "us")

        class Client:
            calls = []
            overview_calls = []
            async def seo_overview(self, dom, db):
                self.overview_calls.append((dom, db))
                data = {"in": {"Organic Keywords": "22", "Organic Traffic": "24"},
                        "us": {"Organic Keywords": "1", "Organic Traffic": "0"}}
                return ({**data[db], "Domain": dom}, None) if db in data else (None, "empty")
            async def organic_keywords(self, dom, db):
                self.calls.append(db)
                return [{"Keyword": "boxes", "Position": "3"}], None
            async def organic_competitors(self, dom, db):
                return [], None

        db, overview, _ = asyncio.run(best_semrush_db(Client(), "shop.in"))
        self.assertEqual(db, "in")
        self.assertEqual(overview["Organic Keywords"], "22")
        Client.calls.clear()
        Client.overview_calls.clear()

        reg = Registry("2026-12-10")
        asyncio.run(_seo(reg, {"name": "AP", "url": "https://www.shop.in", "role": "competitor"},
                         Client(), "us", brand_name="Brand"))
        self.assertEqual(Client.calls, ["us"])
        self.assertEqual(Client.overview_calls, [("shop.in", "us"), ("www.shop.in", "us")])
        self.assertTrue(all("US 库" in i["source"] for i in reg.items))
        self.assertIn("与Brand使用同一个 US 库，数字可直接对比", reg.items[0]["claim"])
        self.assertFalse(reg.gaps)

    def test_semrush_gap_never_reads_as_zero_traffic(self):
        import asyncio
        from modules.report_v2.collect import _seo
        from modules.report_v2.evidence import Registry
        from modules.report_v2.quick import _GAP_AS_FACT

        class Empty:
            async def seo_overview(self, dom, db):
                return None, "empty"

        reg = Registry("2026-12-10")
        asyncio.run(_seo(reg, {"name": "B", "url": "https://b.com", "role": "competitor"},
                         Empty(), "us", brand_name="Brand"))
        self.assertFalse(reg.items)
        self.assertIn("Semrush US 库没有收录 b.com 的自然搜索词", reg.gaps[0]["reason"])
        self.assertIn("没有换用其他国家库", reg.gaps[0]["reason"])
        self.assertEqual("该竞品的 SEO 只能用官网和网页搜索推断，不能写成「没有搜索数据」或「0 流量」",
                         reg.gaps[0]["impact"])
        class Failing:
            async def seo_overview(self, dom, db):
                return None, "report_data_budget_reached"

        reg = Registry("2026-12-10")
        asyncio.run(_seo(reg, {"name": "B", "url": "https://b.com", "role": "competitor"},
                         Failing(), "us", brand_name="Brand"))
        self.assertIn("没有完成", reg.gaps[0]["reason"])
        self.assertNotIn("没有收录", reg.gaps[0]["reason"])
        self.assertTrue(_GAP_AS_FACT.search("B has no search data in Semrush"))
        self.assertTrue(_GAP_AS_FACT.search("B 没有搜索数据"))

    def test_text_fallback_keeps_same_named_plans_with_different_prices(self):
        from modules.pricing import _regex_extract_tiers
        tiers = _regex_extract_tiers("Pro\nPersonal\n$10/month\nPro\nCommercial\n$20/month")
        self.assertEqual([(t["name"], t["price_monthly"]) for t in tiers], [("Pro", 10.0), ("Pro", 20.0)])

    def test_same_named_variants_fold_duplicates_and_keep_each_annual_rate(self):
        from modules.pricing import _add_tier
        tiers = []
        for tier in ({"name": "Pro", "price_monthly": 10.0}, {"name": "Pro", "price_monthly": 20.0},
                     {"name": "Pro", "price_monthly": 20.0},
                     {"name": "Pro", "price_monthly": None, "price_annual_monthly": 8.0, "annual_only": True},
                     {"name": "Pro", "price_monthly": None, "price_annual_monthly": 16.0, "annual_only": True},
                     {"name": "Pro", "price_monthly": None, "price_annual_monthly": 16.0, "annual_only": True}):
            _add_tier(tiers, dict(tier))
        self.assertEqual([(t["price_monthly"], t.get("price_annual_monthly")) for t in tiers], [(10.0, 8.0), (20.0, 16.0)])

    def test_text_fallback_does_not_borrow_a_neighbouring_plan_price(self):
        from modules.pricing import _regex_extract_tiers
        tiers = _regex_extract_tiers("Basic\n$9.99/month\nPro\nBilled $299.88 Annually\nBusiness\n$49.99/month")
        self.assertEqual([(t["name"], t["price_monthly"]) for t in tiers], [("Basic", 9.99), ("Business", 49.99)])

    def test_sane_tiers_filter_implausible_free_enterprise_and_duplicate_prices(self):
        from modules.pricing import _sane_tiers

        framer = [
            {"name": "Free", "price_monthly": 0},
            {"name": "Basic", "price_monthly": 10},
            {"name": "Pro", "price_monthly": 30},
            {"name": "Enterprise", "price_monthly": 20},
            {"name": "Free", "price_monthly": 20},
        ]
        wix = [
            {"name": "Scale your business", "price_monthly": 159},
            {"name": "Business", "price_monthly": 39},
            {"name": "Free domain for 1 year", "price_monthly": 29},
            {"name": "Basic", "price_monthly": 17},
            {"name": "Business Elite", "price_monthly": 159},
        ]
        variants = [{"name": "Pro", "price_monthly": 10}, {"name": "Pro", "price_monthly": 20}]

        self.assertEqual([(t["name"], t["price_monthly"]) for t in _sane_tiers(framer)],
                         [("Free", 0), ("Basic", 10), ("Pro", 30)])
        self.assertEqual([(t["name"], t["price_monthly"]) for t in _sane_tiers(wix)],
                         [("Business", 39), ("Basic", 17), ("Business Elite", 159)])
        self.assertEqual(_sane_tiers(variants), variants)
        freelancer = [{"name": "Freelancer", "price_monthly": 15}, {"name": "Agency", "price_monthly": 49}]
        self.assertEqual(_sane_tiers(freelancer), freelancer)

    def test_extract_pricing_marks_empty_sane_card_and_regex_results_not_found(self):
        from bs4 import BeautifulSoup
        from modules import pricing

        invalid = [{"name": "Free domain for 1 year", "price_monthly": 29}]
        soup = BeautifulSoup("<p>Pricing plans</p>", "html.parser")
        for cards, regex_tiers in ((invalid, []), ([], invalid)):
            with self.subTest(cards=bool(cards)), \
                 mock.patch.object(pricing, "_find_price_cards", return_value=cards), \
                 mock.patch.object(pricing, "_regex_extract_tiers", return_value=regex_tiers):
                result = pricing._extract_pricing(soup, "Pricing plans", "https://x.test/pricing", "X")
            self.assertFalse(result["found"])
            self.assertEqual(result["tiers"], [])

    def test_extract_pricing_falls_back_to_text_when_every_card_is_rejected(self):
        from bs4 import BeautifulSoup
        from modules import pricing

        cards = [{"name": "Free domain for 1 year", "price_monthly": 29, "features": []}]
        text = [{"name": "Pro", "price_monthly": 30, "price_annual_monthly": None, "features": []}]
        soup = BeautifulSoup("<p>Pricing plans</p>", "html.parser")
        with mock.patch.object(pricing, "_find_price_cards", return_value=cards), \
             mock.patch.object(pricing, "_regex_extract_tiers", return_value=text):
            result = pricing._extract_pricing(soup, "Pricing plans", "https://x.test/pricing", "X")
        self.assertTrue(result["found"])
        self.assertEqual([t["name"] for t in result["tiers"]], ["Pro"])


class CurrentSiteFetchTests(unittest.TestCase):
    def _run(self, rendered, raw):
        from modules import website
        resp = mock.Mock(status_code=200, text=raw)
        client = mock.AsyncMock()
        client.__aenter__.return_value.get = mock.AsyncMock(return_value=resp)
        with mock.patch("modules.tinyfish.is_available", return_value=True), \
             mock.patch("modules.tinyfish.fetch_html", mock.AsyncMock(return_value={"text": rendered})), \
             mock.patch("modules.website.httpx.AsyncClient", return_value=client):
            return asyncio.run(website._analyze_current_site("https://a.test"))

    def test_title_comes_from_the_raw_page_when_rendered_html_drops_head(self):
        cur = self._run("<body><h1>Packaging you can trust</h1></body>",
                        "<html><head><title>Authentic Packaging</title><meta name='description' content='Jars'></head></html>")
        self.assertEqual((cur["title"], cur["meta_description"]), ("Authentic Packaging", "Jars"))

    def test_bot_check_title_is_not_copied_over_a_good_capture(self):
        cur = self._run("<body><h1>Packaging you can trust</h1></body>",
                        "<html><head><title>Just a moment...</title></head><body>Checking your browser</body></html>")
        self.assertNotIn("moment", cur.get("title", ""))
        self.assertEqual(cur["slogan"], "Packaging you can trust")


class CollectWordingTests(unittest.TestCase):
    def test_unread_site_fields_are_left_out(self):
        from modules.report_v2 import collect
        reg = Registry("2026-12-10")
        site = {"current_site": {"title": "N/A", "slogan": "Packaging you can trust", "meta_description": "",
                                 "section_count": 8}, "first_seen": "2026-12-10"}
        with mock.patch("modules.website.analyze_website", mock.AsyncMock(return_value=site)):
            asyncio.run(collect._site(reg, {"name": "A", "url": "https://a.test"}))
        claim = reg.items[0]["claim"]
        self.assertNotIn("标题", claim)
        self.assertNotIn("描述", claim)
        self.assertIn("首屏主张：Packaging you can trust", claim)
        self.assertFalse(any(i["kind"] == "site_history" and "Wayback" in i["claim"] for i in reg.items))

    def test_pricing_page_absence_is_not_recorded_as_a_negative_fact(self):
        from modules.report_v2 import chapters, collect
        from modules import pricing

        data = {
            "found": True,
            "model": "subscription",
            "free_plan": False,
            "free_trial": False,
            "tiers": [{"name": "Basic", "price_monthly": "$17"}],
            "source_url": "https://wix.com/pricing",
        }
        reg = Registry("2026-12-10")
        with mock.patch.object(pricing, "analyze_pricing", mock.AsyncMock(return_value=data)):
            asyncio.run(collect._pricing(reg, {"name": "Wix", "url": "https://wix.com"}))

        claim = reg.items[0]["claim"]
        self.assertIn("免费版：定价页未列出", claim)
        self.assertIn("试用：未检测到", claim)
        self.assertNotIn("免费版：无", claim)
        self.assertNotIn("试用：定价页未提及", claim)
        a1 = next(chapter[4] for chapter in chapters.A_CHAPTERS if chapter[0] == "A1")
        self.assertIn("定价页未列出免费档", a1)
        self.assertIn("未检测到试用信息", a1)

    def test_english_evidence_has_no_chinese_labels(self):
        from modules.report_v2.quick import claim_label
        out = claim_label("收费模式：subscription｜免费版：无｜试用：有｜Basic: 月付 9.99，年付折合 8.99", "en")
        self.assertEqual(out, "Pricing model: subscription | Free plan: no | Trial: yes | Basic: monthly 9.99, billed annually per month 8.99")
        self.assertEqual(claim_label("免费版：定价页未列出", "en"), "Free plan: unlisted")
        self.assertEqual(claim_label("试用：未检测到", "en"), "Trial: not detected")
        out = claim_label("2007-03-29 存档：标题：notion.com｜结构：导航栏: Home / Pricing, 💰 定价页面, 🏢 企业 Logo 墙, 📝 用户案例/评价", "en")
        self.assertEqual(out, "2007-03-29 snapshot: Title: notion.com | Structure: Nav: Home / Pricing, 💰 Pricing page, 🏢 Customer logo wall, 📝 Case studies / testimonials")
        out = claim_label("客户未提供自己的项目：我方的技术栈、许可证、语言版本、功能和上手步骤都未知，草稿用方括号占位符，不能借用对标项目的属性", "en")
        self.assertIsNone(re.search(r"[\u4e00-\u9fff]", out))
        from modules.report_v2.service import validate
        spec, _ = validate({"repo": "github.com/a/b", "lang": "en"}, "oss")
        self.assertEqual(spec["brand"]["name"], "Your project")
        out = claim_label("自然关键词 6732 个；自然流量估算 2504/月；流量价值 $1738；付费关键词 0 个；Semrush 排名 559249", "en")
        self.assertIsNone(re.search(r"[\u4e00-\u9fff]", out))


class GroundingTests(unittest.TestCase):
    def test_table_numbers_found_in_evidence_and_cited_future_dates_pass(self):
        from modules.report_v2 import redlines as R
        text = ("## A5. SEO\n| arr meaning | 6,600 | 6 | 信息 |\n"
                "停止收款窗口约至 2027-03-31（置信度：中｜E3）。\n**所以我们该：** 做对比页（置信度：中｜E3）")
        issues = R.check({"A5": text}, {}, {"E3"}, "zh", "2026-12-07", evidence_text="arr meaning｜6｜6600")
        self.assertFalse([i for i in issues if i["type"] in ("unsourced_number", "future_date")])

    def test_uncited_future_date_and_over_length_are_flagged(self):
        from modules.report_v2 import redlines as R
        text = "## A5. SEO\n预计 2027-05 上线（置信度：低）。" + "很长" * 50 + "\n**所以我们该：** 做（置信度：低）"
        types = {i["type"] for i in R.check({"A5": text}, {}, set(), "zh", "2026-12-07", limits={"A5": 20})}
        self.assertIn("future_date", types)
        self.assertIn("over_length", types)


def test_aisa_cache_serves_repeat_domain_free(tmp_path, monkeypatch):
    from modules.report_v2 import aisa

    monkeypatch.setenv("ANALOOK_V2_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("AISA_API_KEY", "k")
    path, params = "/semrush/domain-overview", {"domain": "x.com", "database": "us"}
    aisa._cache_write(aisa._cache_file(path, params), [{"Organic Keywords": "5"}])
    client = aisa.AisaClient(budget_usd=0.0)
    data, err = asyncio.run(client.get(path, params))
    assert err is None and data == [{"Organic Keywords": "5"}]
    assert client.spent == 0 and client.calls[0]["status"] == "cache"
    assert aisa._cache_file("/twitter/user/info", {"userName": "x"}) is None


def test_growth_plan_validation_and_gate(monkeypatch):
    from modules.report_v2 import service

    spec, err = service.validate({"own_url": "waffo.ai", "competitor_urls": "creem.io, https://waffo.ai"})
    assert err is None and spec["brand"]["url"] == "https://waffo.ai"
    assert [c["url"] for c in spec["competitors"]] == ["https://creem.io"]
    assert service.validate({"own_url": "waffo.ai", "competitor_urls": []})[1]
    assert service.validate({"own_url": "ftp://x", "competitor_urls": ["a.com"]})[1]
    assert service.validate({"own_url": "a.com", "competitor_urls": ["b.com", "c.com", "d.com", "e.com"]})[1]

    monkeypatch.delenv("ANALOOK_REPORT_V2", raising=False)
    assert not service.enabled_for({"id": "1", "email": "a@b.c"})
    monkeypatch.setenv("ANALOOK_REPORT_V2", "internal")
    monkeypatch.setenv("ANALOOK_INTERNAL_EMAILS", "iris.wei@gingiris.com")
    assert service.enabled_for({"id": "1", "email": "Iris.Wei@gingiris.com"})
    assert not service.enabled_for({"id": "2", "email": "x@y.z"})
    monkeypatch.setenv("ANALOOK_REPORT_V2", "on")
    assert service.enabled_for({"id": "2", "email": ""})


def test_growth_plan_refunds_below_bar_and_failure(monkeypatch):
    from modules import credit_service
    from modules.report_v2 import service

    refunds = []

    async def fake_refund(record, *, reason, amount=None):
        refunds.append(reason)
        record["refunded"] = record["amount"]
        return 250

    monkeypatch.setattr(credit_service, "refund", fake_refund)

    class FakeEngine:
        outcome = "not_sellable"

        def __init__(self, *a, progress=None, **k):
            self.card = {"verdict": "v", "actions": [1, 2, 3]}
            self.progress = progress

        async def run(self):
            self.progress("collected", 3)
            if FakeEngine.outcome == "boom":
                raise RuntimeError("x")
            return {"status": FakeEngine.outcome, "score": 70, "markdown": "m", "card": self.card}

    monkeypatch.setattr(service, "Engine", FakeEngine)
    spec, _ = service.validate({"own_url": "a.com", "competitor_urls": ["b.com"]})
    saved = {}

    async def go():
        ids = []
        for outcome in ("not_sellable", "boom", "sellable"):
            FakeEngine.outcome = outcome
            ids.append(service.start({"id": "u"}, spec, {"charge_id": "c", "amount": 250, "refunded": 0}, lambda j, job: saved.update({j: job["status"]})))
            await asyncio.sleep(0.01)
        return ids

    below, failed, ok = asyncio.run(go())
    assert saved == {below: "below_bar", failed: "failed", ok: "completed"}
    assert refunds == ["run_growth_plan_below_bar_refund", "run_growth_plan_failed_refund"]
    view = service.public_view(below, service.jobs[below])
    assert view["refunded"] and view["sellable"] is False and "credit_charge" not in view


def test_quality_summary_keeps_round_redlines():
    res = {"rounds": [{"round": 0, "score": 81, "judge_flagged": 2, "items": [], "issues": [],
                       "redlines": [{"type": "fabricated_number", "chapter": "A3", "detail": "x" * 500}]}]}
    assert service.quality_summary(res) == [{"round": 0, "score": 81, "judge_flagged": 2,
                                            "redlines": [{"type": "fabricated_number", "chapter": "A3"}]}]
    assert service.quality_summary(res, details=True)[0]["redlines"][0]["detail"] == "x" * 200
    assert service.quality_summary(None) == []


def test_report_length_cap_is_a_redline_on_the_longest_chapter():
    from modules.report_v2.engine import Engine

    eng = Engine.__new__(Engine)
    eng.chapters = {"A1": "字" * 7000, "A2": "字" * 6000, "B1": "字" * 3000}
    issues = eng._length_issues()
    assert [(i["type"], i["chapter"]) for i in issues] == [("report_over_length", "A1")]
    assert R.redlines(issues) == issues


def test_fit_keeps_original_when_edit_does_not_shrink():
    from modules.report_v2.engine import Engine

    class FakeLLM:
        def __init__(self, out):
            self.out = out

        async def chat(self, *a, **k):
            return self.out

    eng = Engine.__new__(Engine)
    eng.sem = asyncio.Semaphore(1)
    eng.llm = FakeLLM("短")
    assert asyncio.run(eng._fit("很长的一章" * 10, 10)) == "短"
    eng.llm = FakeLLM("更长" * 100)
    assert asyncio.run(eng._fit("原文", 10)) == "原文"


def test_enforce_length_compresses_every_chapter_past_its_share():
    from modules.report_v2.engine import Engine, A_MAX_CHARS

    class HalvingLLM:
        async def chat(self, sys, text, **k):
            return text[: len(text) // 2]

    eng = Engine.__new__(Engine)
    eng.sem = asyncio.Semaphore(4)
    eng.llm = HalvingLLM()
    eng.chapters = {"A1": "字" * 4000, "A3": "字" * 4000, "A5": "字" * 4000, "A7": "字" * 900, "B1": "字" * 1000}
    asyncio.run(eng._enforce_length())
    assert sum(len(v) for k, v in eng.chapters.items() if k.startswith("A")) <= A_MAX_CHARS
    assert len(eng.chapters["A7"]) == 900 and len(eng.chapters["B1"]) == 1000


def test_english_translation_keeps_evidence_ids_and_maps_confidence():
    from modules.report_v2 import translate as T

    class FakeLLM:
        async def chat(self, sys, text, **k):
            if "JSON" in sys:
                return '{"verdict": "Win on search", "verdict_confidence": "高", "actions": [{"action": "Ship a page", "confidence": "中"}]}'
            return text.replace("Creem 有 634 个自然关键词（置信度：高｜E3）", "Creem has 634 organic keywords (Confidence: High | E3)")

    md = "## A1. 产品\nCreem 有 634 个自然关键词（置信度：高｜E3）"
    card = {"verdict": "靠搜索赢", "verdict_confidence": "高", "actions": [{"action": "做一页", "confidence": "中"}]}
    out = asyncio.run(T.to_english(FakeLLM(), md, card))
    assert "E3" in out["markdown"] and "Confidence: High" in out["markdown"]
    assert out["card"]["verdict_confidence"] == "high" and out["card"]["actions"][0]["confidence"] == "medium"


def test_english_translation_rejects_dropped_evidence():
    from modules.report_v2 import translate as T
    assert not T.faithful("结论（置信度：高｜E3,E7）", "Conclusion (Confidence: High | E3)")
    assert T.faithful("结论（置信度：高｜E3,E7）", "Conclusion (Confidence: High | E3, E7)")


def test_growth_plan_accepts_english():
    from modules.report_v2.service import validate
    spec, err = validate({"own_url": "https://waffo.ai", "competitor_urls": "creem.io", "lang": "en"})
    assert err is None and spec["lang"] == "en"
    assert validate({"own_url": "https://waffo.ai", "competitor_urls": "creem.io", "lang": "fr"})[1]


def test_patch_applies_exact_edits_and_keeps_decision_line():
    from modules.report_v2.engine import Engine

    class FakeLLM:
        async def chat_json(self, *a, **k):
            return {"edits": [{"old": "月访问 50 万", "new": "月访问 50 万（E3）"}, {"old": "不存在的句子", "new": "x"},
                              {"old": "**所以我们该：** 改首屏。", "new": ""}]}

    class Reg:
        def render(self, *a):
            return "E3 月访问 50 万"

    eng = Engine.__new__(Engine)
    eng.sem, eng.llm, eng.reg, eng.progress = asyncio.Semaphore(1), FakeLLM(), Reg(), lambda *a: None
    eng.chapters = {"A4": "对手月访问 50 万。\n**所以我们该：** 改首屏。"}
    asyncio.run(eng._patch("A4", ["[unsourced_number] 对手月访问 50 万。"]))
    assert eng.chapters["A4"] == "对手月访问 50 万（E3）。\n**所以我们该：** 改首屏。"


def test_verify_keeps_only_confirmed_judge_redlines():
    from modules.report_v2 import scorer

    class FakeLLM:
        async def chat_json(self, *a, **k):
            return {"confirmed": [{"n": 1, "evidence": "Creem 月访问 50 万"}, {"n": 0, "evidence": "证据表里没有的话"}]}

    flagged = [{"type": "entity_mixup", "chapter": "A6", "quote": "a"}, {"type": "conclusion_contradicts_data", "chapter": "B1", "quote": "b"}]
    assert asyncio.run(scorer.verify(FakeLLM(), flagged, {"A6": "a", "B1": "b"}, "E3 Creem 月访问 50 万")) == [flagged[1]]


def test_english_quoted_verbatim_from_evidence_is_not_a_leak():
    line = "| 首屏 CTA | Global Revenue, Simplified for Developers（E39） | Build with AI. Sell with Creem and ship faster today（E10） |"
    text = f"{line}\n置信度：中，置信度：中\n**所以我们该：** 改。"
    issues = R.check({"A3": text}, {}, {"E10", "E39"}, "zh", "2026-12-07",
                     evidence_text="Global Revenue, Simplified for Developers. Build with AI. Sell with Creem and ship faster today")
    assert "english_leak" not in {i["type"] for i in issues}


def test_strip_units_drops_unsourced_table_row_and_sentence():
    from modules.report_v2.engine import Engine

    eng = Engine.__new__(Engine)
    eng.chapters = {"A5": "| 词 | 量 |\n|---|---|\n| arr meaning | 6,600 |\n对手粉丝 12,000 人。我们落后。\n**所以我们该：** 写博客。"}
    eng._strip_units([{"type": "unsourced_number", "chapter": "A5", "detail": "| arr meaning | 6,600 |"},
                      {"type": "unsourced_number", "chapter": "A5", "detail": "对手粉丝 12,000 人。"}])
    assert eng.chapters["A5"] == "| 词 | 量 |\n|---|---|\n我们落后。\n**所以我们该：** 写博客。"


def test_conclusion_card_needs_no_decision_line():
    from modules.report_v2.engine import render_card

    card = {"verdict": "v", "verdict_confidence": "中", "pivots": {"text": "p", "confidence": "中"},
            "best_channel": {"text": "c", "confidence": "低"}, "borrow": [{"text": "b", "confidence": "中"}] * 3,
            "avoid": [{"text": "a", "confidence": "中"}] * 3,
            "actions": [{"action": "x", "budget": "$0", "owner": "o", "metric": "m", "stop_rule": "s", "confidence": "中"}] * 3}
    issues = R.check({"card": render_card(card)}, card, set(), "zh", "2026-12-07")
    assert "missing_decision" not in {i["type"] for i in issues}


def test_trim_to_fit_drops_ranked_units_and_keeps_structure():
    from modules.report_v2.engine import trim_to_fit, _units

    text = ("## A4. 流量\n背景铺垫很长很长。关键判断（置信度：高｜E3）。\n\n| 渠道 | 数 |\n|---|---|\n| 搜索 | 5（E3） |\n| 社媒 | 2（E4） |\n"
            "\n**所以我们该：** 做对比页。")
    units = _units(text)
    bg = next(n for n, u in enumerate(units) if "背景" in u[1])
    out = trim_to_fit(text, len(text) - 5, [bg])
    assert "背景" not in out and "关键判断" in out and "所以我们该" in out and "| 搜索 |" in out
    tiny = trim_to_fit(text, 10, [])
    assert tiny.startswith("## A4. 流量") and "所以我们该：** 做对比页。" in tiny and "|---|" not in tiny


def test_fit_always_reaches_budget_even_when_llm_will_not_cut():
    from modules.report_v2.engine import Engine

    class StubbornLLM:
        async def chat(self, sys, text, **k):
            return text

        async def chat_json(self, *a, **k):
            raise ValueError("bad json")

    eng = Engine.__new__(Engine)
    eng.sem, eng.llm = asyncio.Semaphore(1), StubbornLLM()
    text = "## A1. 产品\n" + "这是一句可以删掉的话。" * 50 + "\n**所以我们该：** 改首屏。"
    out = asyncio.run(eng._fit(text, 200))
    assert len(out) <= 200 and out.endswith("**所以我们该：** 改首屏。")


def test_word_count_counts_cjk_and_latin_words_not_markup():
    assert R.word_count("| Creem 有 634 个关键词（E3） |\n|---|\nhttps://x.com/a") == len("有个关键词") + 3


def test_list_items_trim_as_whole_lines():
    from modules.report_v2.engine import _units

    assert [u[1] for u in _units("**1. 第一句。第二句。**") if u[2]] == ["**1. 第一句。第二句。**"]


def test_best_round_keeps_clean_high_score_over_later_failures():
    from modules.report_v2.engine import best_round

    r = lambda s, red=(): {"score": s, "redlines": list(red)}
    assert best_round([r(70, ["x"]), r(77), r(0)]) == 1
    assert best_round([r(70, ["x"]), r(80, ["y"])]) == 1
    assert best_round([r(76), r(76)]) == 1


def test_score_averages_judge_passes_and_pools_redlines():
    from modules.report_v2 import scorer

    class FakeLLM:
        calls = 0

        async def chat_json(self, *a, **k):
            FakeLLM.calls += 1
            v = 8 if FakeLLM.calls == 1 else 6
            full = [{"id": rid, "score": 10} for rid in ("R3", "R5", "R6", "R9", "R10")] + [{"id": "R1", "score": 15}]
            return {"items": [{"id": "R2", "score": v}] + full,
                    "redlines": [{"type": "entity_mixup", "quote": str(v)}]}

    out = asyncio.run(scorer.score(FakeLLM(), "md", "ev"))
    assert out["items"][1]["score"] == 7 and len(out["redlines"]) == 2 and out["passes"] == 2


def test_score_skips_second_pass_far_from_gate():
    from modules.report_v2 import scorer

    class FakeLLM:
        calls = 0

        async def chat_json(self, *a, **k):
            FakeLLM.calls += 1
            return {"items": [{"id": "R2", "score": 5}], "redlines": []}

    out = asyncio.run(scorer.score(FakeLLM(), "md", "ev"))
    assert out["passes"] == 1 and out["total"] == 5


def test_score_runs_border_passes_concurrently_and_cancels_on_failure():
    from modules.report_v2 import scorer

    class FakeLLM:
        active = peak = 0

        async def chat_json(self, *a, **k):
            FakeLLM.active += 1
            FakeLLM.peak = max(FakeLLM.peak, FakeLLM.active)
            await asyncio.sleep(0.01)
            FakeLLM.active -= 1
            if getattr(FakeLLM, "fail", False):
                raise RuntimeError("judge down")
            full = [{"id": rid, "score": 10} for rid in ("R3", "R5", "R6", "R9", "R10")] + [{"id": "R1", "score": 15}]
            return {"items": [{"id": "R2", "score": 6}] + full, "redlines": []}

    out = asyncio.run(scorer.score(FakeLLM(), "md", "ev"))
    assert out["passes"] == 2 and FakeLLM.peak == 2
    FakeLLM.fail = True

    async def go():
        try:
            await scorer.score(FakeLLM(), "md", "ev")
        except RuntimeError:
            await asyncio.sleep(0.02)
            return [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]

    assert asyncio.run(go()) == []


def test_strip_units_removes_judge_flagged_sentence_still_present_after_patch():
    from modules.report_v2.engine import Engine

    eng = Engine.__new__(Engine)
    eng.chapters = {"A3": "Logo 墙已撤除，说明它没用（E10）。官网改了首屏（E6）。\n**所以我们该：** 改首屏。"}
    eng._strip_units([{"type": "conclusion_contradicts_data", "chapter": "A0/A3", "quote": "Logo 墙已撤除，说明它没用（E10）。"}])
    assert eng.chapters["A3"] == "官网改了首屏（E6）。\n**所以我们该：** 改首屏。"


def test_cached_prefix_is_prepended_when_provider_has_no_cache(monkeypatch):
    from modules.report_v2 import llm as L

    monkeypatch.setattr(L, "_config", lambda role: ("https://openrouter.ai/api/v1", "k", "anthropic/claude-sonnet-4"))
    seen = {}

    class Resp:
        status_code = 200

        def json(self):
            return {"choices": [{"message": {"content": "ok"}}], "usage": {}}

    class Client:
        def __init__(self, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json, headers):
            seen.update(json)
            return Resp()

    monkeypatch.setattr(L.httpx, "AsyncClient", Client)
    assert asyncio.run(L.LLM().chat("SYS", "U", cached="EVID")) == "ok"
    assert seen["messages"][0]["content"] == "EVID\n\nSYS"


class CompetitorSuggestionFetchTests(unittest.TestCase):
    def test_private_hosts_are_not_fetched(self):
        from modules.report_v2 import service
        for host in ("localhost", "127.0.0.1", "169.254.169.254", "10.0.0.1", "[::1]"):
            with mock.patch("httpx.AsyncClient.stream") as stream:
                self.assertEqual(asyncio.run(service._homepage_summary(f"http://{host}/")), "")
                stream.assert_not_called()

    def test_public_host_check_rejects_internal_addresses(self):
        from modules.report_v2 import service
        for host in ("localhost", "127.0.0.1", "10.0.0.1", "169.254.169.254", "fdaa::1", ""):
            self.assertFalse(asyncio.run(service._public_host(host)), host)


class ProgressViewTests(unittest.TestCase):
    def test_progress_moves_forward_through_stages(self):
        import time
        from modules.report_v2.service import _progress_view
        job = {"status": "running", "stage": "collect", "drafted": [], "round": 0,
               "started_at": time.time() - 120, "spec": {"lang": "zh"}}
        seen = []
        for stage, drafted, rnd in (("collect", [], 0), ("research", ["A1", "A2"], 0), ("plan", ["B1"], 0),
                                    ("review", [], 1), ("review", [], 3), ("translate", [], 3)):
            job.update(stage=stage, drafted=drafted, round=rnd)
            seen.append(_progress_view(job)["progress"])
        self.assertEqual(seen, sorted(seen))
        self.assertLess(seen[-1], 100)
        self.assertEqual(_progress_view(job)["expected_s"], 900)
        self.assertGreaterEqual(_progress_view(job)["elapsed_s"], 119)
        job["status"] = "completed"
        self.assertEqual(_progress_view(job), {"progress": 100})


class CrossMachinePollTests(unittest.TestCase):
    def test_stale_running_snapshot_reads_as_failed(self):
        import time
        import app as app_module
        view = {"status": "running", "stage": "plan", "progress": 50}
        fresh = app_module._report_v2_from_record(
            {"user_id": "u1", "report": {"report_v2": view, "snapshot_at": time.time()}})
        self.assertEqual(fresh["view"]["status"], "running")
        stale = app_module._report_v2_from_record(
            {"user_id": "u1", "report": {"report_v2": view, "snapshot_at": time.time() - 600}})
        self.assertEqual(stale["view"]["status"], "failed")
        self.assertEqual(stale["view"]["error"], "ServerRestart")
        done = app_module._report_v2_from_record(
            {"user_id": "u1", "report": {"report_v2": {"status": "completed"}}})
        self.assertEqual(done["view"]["status"], "completed")

    def test_poll_for_unknown_job_replays_to_sibling_machine(self):
        import os
        from unittest import mock
        from fastapi.testclient import TestClient
        import app as app_module
        with mock.patch.object(app_module, "_extract_user", mock.AsyncMock(return_value={"id": "u1"})), \
             mock.patch.dict(os.environ, {"FLY_MACHINE_ID": "m1"}):
            client = TestClient(app_module.app)
            r = client.get("/api/v2/growth-plan/gp-missing")
            self.assertEqual(r.headers.get("fly-replay"), "elsewhere=true")
            r = client.get("/api/v2/growth-plan/gp-missing", headers={"fly-replay-src": "instance=m2"})
            self.assertEqual(r.status_code, 404)

    def test_heartbeat_snapshots_running_job_then_stops(self):
        import asyncio
        from modules.report_v2 import service
        calls = []

        async def hook(job_id, job):
            calls.append(job["status"])

        async def go():
            job = {"status": "running"}
            with unittest.mock.patch.object(service, "snapshot_hook", hook), \
                 unittest.mock.patch.object(service, "SNAPSHOT_EVERY_S", 0.01):
                hb = asyncio.create_task(service._heartbeat("gp-x", job))
                await asyncio.sleep(0.05)
                job["status"] = "completed"
                await service._stop(hb)
        asyncio.run(go())
        self.assertTrue(calls)
        self.assertEqual(set(calls), {"running"})


class ResumeAfterRestartTests(unittest.TestCase):
    SPEC = {"brand": {"name": "A", "url": "https://a.com"}, "competitors": [{"name": "B", "url": "https://b.com"}],
            "lang": "zh"}

    def _row(self, age, resumes=0, released=False):
        import time
        return {"id": "gp-r", "user_id": "u1", "report": {
            "report_v2": {"status": "running"}, "snapshot_at": time.time() - age, "owner": "old-1",
            "released": released, "resume": {"spec": self.SPEC, "user_id": "u1", "surface": "web",
                                             "credit_charge": {"id": "c1"}, "resumes": resumes}}}

    def test_stale_resumable_snapshot_keeps_running(self):
        import app as app_module
        self.assertTrue(app_module._report_v2_from_record(self._row(90))["view"]["resuming"])
        self.assertEqual(app_module._report_v2_from_record(self._row(90, resumes=2))["view"]["status"], "failed")
        self.assertEqual(app_module._report_v2_from_record(self._row(1200))["view"]["status"], "failed")

    def _sweep(self, rows, claim=True):
        import asyncio
        from unittest import mock
        import app as app_module
        from modules import insforge_client
        from modules.report_v2 import service
        with mock.patch.object(insforge_client, "list_running_report_v2", mock.AsyncMock(return_value=rows)), \
             mock.patch.object(insforge_client, "claim_report_v2", mock.AsyncMock(return_value=claim)) as cl, \
             mock.patch.object(service, "resume") as res, \
             mock.patch.object(service, "abandon", mock.AsyncMock()) as ab:
            n = asyncio.run(app_module._resume_orphaned_report_v2())
        return n, cl, res, ab

    def test_sweeper_resumes_only_stale_or_released_jobs(self):
        n, cl, res, _ = self._sweep([self._row(10)])
        self.assertEqual((n, cl.await_count, res.call_count), (0, 0, 0))
        n, cl, res, _ = self._sweep([self._row(90)])
        self.assertEqual(n, 1)
        self.assertEqual(cl.await_args.args[1], "old-1")
        self.assertEqual(res.call_args.args[0], "gp-r")
        n, _, res, _ = self._sweep([self._row(1, released=True)])
        self.assertEqual(n, 1)

    def test_sweeper_skips_lost_claims_and_abandons_repeat_failures(self):
        n, _, res, _ = self._sweep([self._row(90)], claim=False)
        self.assertEqual((n, res.call_count), (0, 0))
        n, _, res, ab = self._sweep([self._row(90, resumes=2)])
        self.assertEqual((n, res.call_count, ab.await_count), (0, 0, 1))

    def test_resumed_job_keeps_charge_and_counts_resumes(self):
        from modules.report_v2 import service
        job = service._job_from(self._row(90)["report"]["resume"], "new-1")
        self.assertEqual((job["owner"], job["resumes"], job["credit_charge"]), ("new-1", 1, {"id": "c1"}))
        self.assertEqual(service.resume_state(job)["resumes"], 1)

    def test_heartbeat_stops_local_copy_when_taken_over(self):
        import asyncio
        from unittest import mock
        from modules.report_v2 import service

        async def go():
            task = asyncio.create_task(asyncio.sleep(10))
            job = {"status": "running", "task": task}
            service.jobs["gp-t"] = job
            with mock.patch.object(service, "snapshot_hook", mock.AsyncMock(return_value=False)):
                await service._heartbeat("gp-t", job)
            await asyncio.sleep(0)
            return task.cancelled(), "gp-t" in service.jobs
        self.assertEqual(asyncio.run(go()), (True, False))

    def test_shutdown_hands_off_instead_of_refunding(self):
        import asyncio
        from unittest import mock
        from modules.report_v2 import service
        job = {"status": "running", "credit_charge": {"id": "c1"}, "refunded": False}
        with mock.patch.dict(service.jobs, {"gp-s": job}, clear=True), \
             mock.patch.object(service, "snapshot_hook", mock.AsyncMock(return_value=True)), \
             mock.patch.object(service, "_refund", mock.AsyncMock()) as refund:
            asyncio.run(service.refund_unfinished())
        self.assertEqual((job["status"], job["released"], refund.await_count), ("running", True, 0))
        job = {"status": "running", "credit_charge": {"id": "c1"}, "refunded": False}
        with mock.patch.dict(service.jobs, {"gp-s": job}, clear=True), \
             mock.patch.object(service, "snapshot_hook", None), \
             mock.patch.object(service, "_refund", mock.AsyncMock()) as refund:
            asyncio.run(service.refund_unfinished())
        self.assertEqual((job["status"], refund.await_count), ("failed", 1))


class ProgressStageTests(unittest.TestCase):
    def test_review_stage_starts_when_last_plan_chapter_is_drafted(self):
        from modules.report_v2 import service
        from modules.report_v2.chapters import A_CHAPTERS, B_CHAPTERS
        captured = {}

        class FakeEngine:
            def __init__(self, *a, progress=None, **k):
                captured["progress"] = progress
                self.card = {}

            async def run(self):
                p = captured["progress"]
                p("collected", 1)
                for c in A_CHAPTERS:
                    p("chapter", c[0])
                for c in B_CHAPTERS[:-1]:
                    p("chapter", c[0])
                captured["before"] = service.jobs["gp-t"]["stage"]
                p("chapter", B_CHAPTERS[-1][0])
                captured["after"] = service.jobs["gp-t"]["stage"]
                raise RuntimeError("stop")

        service.jobs["gp-t"] = {"status": "running", "stage": "collect", "spec": {"lang": "zh", "brand": {}, "competitors": []},
                                "user_id": "u", "credit_charge": None, "refunded": False, "drafted": [], "round": 0}
        with mock.patch.object(service, "Engine", FakeEngine), mock.patch.object(service, "snapshot_hook", None):
            asyncio.run(service._run("gp-t", lambda *a: None))
        service.jobs.pop("gp-t", None)
        self.assertEqual(captured["before"], "plan")
        self.assertEqual(captured["after"], "review")


class QuickTakeTests(unittest.TestCase):
    ITEMS = [
        {"id": "E1", "entity": "Creem", "source": "Similarweb", "date": "2026-11", "url": "https://x.test/1",
         "claim": "月访问 358,010，直接流量 59.3%"},
        {"id": "E2", "entity": "Paddle", "source": "Similarweb", "date": "2026-11", "url": "https://x.test/2",
         "claim": "月访问 769,679"},
    ]

    def test_drops_points_that_turn_a_gap_into_a_site_fact(self):
        from modules.report_v2.quick import validate
        q = validate({"headline": "Fix the site", "points": [
            {"text": "Its current website returns a fetch error [E1]", "evidence": ["E1"]},
            {"text": "The site has no title tag and no meta description [E1]", "evidence": ["E1"]},
            {"text": "Paddle 月访问 769,679 [E2]", "evidence": ["E2"]}]}, self.ITEMS, "en")
        self.assertEqual([p["text"] for p in q["points"]], ["Paddle 月访问 769,679 [E2]"])

    def test_english_take_drops_copied_chinese_labels_but_keeps_quoted_names(self):
        from modules.report_v2.quick import validate
        items = [{"id": "E1", "entity": "Topvox", "source": "定价页实抓", "date": "2026-12", "url": "https://x.test",
                  "claim": "收费模式：subscription｜Basic: 月付 9.99"},
                 {"id": "E2", "entity": "知乎", "source": "官网实抓", "date": "2026-12", "url": "https://y.test",
                  "claim": "标题：知乎 - 有问题，就会有答案"}]
        q = validate({"headline": "", "points": [
            {"text": "Topvox charges 月付 9.99 [E1]", "evidence": ["E1"]},
            {"text": "知乎 leads with the hero '有问题，就会有答案' [E2]", "evidence": ["E2"],
             "so_what": "Copy this 打法"}]}, items, "en")
        self.assertEqual([p["text"] for p in q["points"]], ["知乎 leads with the hero '有问题，就会有答案' [E2]"])
        self.assertEqual(q["points"][0]["so_what"], "")

    def test_english_evidence_rendered_for_the_model_has_no_chinese_labels(self):
        reg = Registry("2026-12-10")
        reg.add("Topvox", "pricing", "收费模式：subscription｜免费版：无｜Basic: 月付 9.99", source="定价页实抓")
        reg.gap("Topvox", "site_history", "没有可用的历史存档", "A1")
        item, header, gap = reg.render(lang="en").split("\n")[-3:]
        self.assertIsNone(re.search(r"[\u4e00-\u9fff]", item + header), item + header)
        self.assertIn("没有可用的历史存档", gap)
        self.assertIn("收费模式", reg.render())

    def test_keeps_sourced_points_and_attaches_evidence(self):
        from modules.report_v2.quick import validate
        q = validate({"headline": "Paddle 更大", "points": [
            {"text": "Paddle 月访问 769,679 [E2]，Creem 358,010 [E1]", "evidence": ["E1", "E2"], "confidence": "high"}]},
            self.ITEMS)
        self.assertEqual(len(q["points"]), 1)
        self.assertEqual(q["points"][0]["confidence"], "low")
        self.assertEqual(q["points"][0]["evidence"][1]["url"], "https://x.test/2")

    def test_keeps_number_free_so_what_and_labels_sources_in_english(self):
        from modules.report_v2.quick import validate
        items = [dict(self.ITEMS[0], source="Semrush（经 AIsa，US 库，第三方估算）")]
        q = validate({"points": [
            {"text": "Creem 358,010 [E1]", "so_what": "Lead with search content first", "evidence": ["E1"]}]}, items, "en")
        self.assertEqual(q["headline"], "Lead with search content first")
        self.assertEqual(q["points"][0]["evidence"][0]["source"], "Semrush (via AIsa, US database, third-party estimate)")
        q = validate({"points": [{"text": "Creem 358,010 [E1]", "so_what": "Grow 3x in 30 days", "evidence": ["E1"]}]}, items)
        self.assertEqual(q["points"][0]["so_what"], "")
        self.assertEqual(q["points"][0]["evidence"][0]["source"], "Semrush（经 AIsa，US 库，第三方估算）")

    def test_fallback_headline_is_not_repeated_as_so_what(self):
        from modules.report_v2.quick import validate
        q = validate({"headline": "Grow 3x", "points": [
            {"text": "Creem 358,010 [E1]", "so_what": "Lead with search content", "evidence": ["E1"]}]}, self.ITEMS, "en")
        self.assertEqual(q["headline"], "Lead with search content")
        self.assertEqual(q["points"][0]["so_what"], "")
        q = validate({"headline": "Lead with search content.", "points": [
            {"text": "Creem 358,010 [E1]", "so_what": "Lead with search content", "evidence": ["E1"]}]}, self.ITEMS, "en")
        self.assertEqual(q["points"][0]["so_what"], "")

    def test_drops_unknown_ids_unsourced_numbers_and_ratios(self):
        from modules.report_v2.quick import validate
        bad = [
            {"text": "Creem 增长 40% [E1]", "evidence": ["E1"]},
            {"text": "Paddle 流量是 Creem 的 3.1 倍 [E1][E2]", "evidence": ["E1", "E2"]},
            {"text": "Paddle commands 3x Creem's traffic", "evidence": ["E1", "E2"]},
            {"text": "Creem 直接流量高", "evidence": ["E9"]},
            {"text": "Creem 直接流量高 E9", "evidence": ["E1"]},
        ]
        self.assertIsNone(validate({"points": bad}, self.ITEMS))
        ok = validate({"points": [{"text": "Paddle 流量约是 Creem 的 2.1 倍（769,679 vs 358,010）[E1][E2]",
                                   "evidence": ["E1", "E2"]}]}, self.ITEMS)
        self.assertEqual(len(ok["points"]), 1)
        self.assertIsNone(validate({"points": [{"text": "Creem 直接流量 59.3% [E1]，Paddle 约是它的 2.1 倍", "evidence": ["E1", "E2"]}]},
                                   self.ITEMS))
        q = validate({"headline": "Paddle 大 5 倍", "points": [{"text": "Creem 直接流量 59.3% [E1]", "evidence": ["E1"]}]},
                     self.ITEMS)
        self.assertEqual(q["headline"], "")


def test_kinds_validate_competitor_ranges_and_prefix_job_ids():
    from modules.report_v2 import service

    assert service.validate({"own_url": "a.com"}, "plan")[1]
    for kind in ("audit", "scan"):
        spec, err = service.validate({"own_url": "a.com"}, kind)
        assert err is None and spec["kind"] == kind and spec["competitors"] == []
    assert service.validate({"own_url": "a.com", "competitor_urls": ["b.com", "c.com", "d.com", "e.com"]}, "audit")[1]
    assert {k: v["task"] for k, v in service.KINDS.items()} == {
        "plan": "run_growth_plan", "audit": "run_growth_audit", "scan": "quick_scan", "oss": "diagnose_oss_repo"}


def test_audit_uses_its_chapters_and_a_100_point_rubric():
    from modules.report_v2 import scorer as S
    from modules.report_v2.chapters import chapter_set
    from modules.report_v2.engine import Engine

    a, b = chapter_set("audit")
    assert [c[0] for c in a] == ["A1", "A3", "A4", "A5", "A6", "A8"] and [c[0] for c in b] == ["B1", "B3", "B5", "B8"]
    assert sum(r[2] for r in S.AUDIT_RUBRIC) == 100 == sum(r[2] for r in S.RUBRIC)
    covered = {"card", "A0"} | {c[0] for c in a + b}
    assert all(set(r[3]) & covered for r in S.AUDIT_RUBRIC)
    eng = Engine({"name": "Waffo", "url": "https://waffo.ai"}, [], kind="audit")
    eng.audit_date, eng.card = "2026-12-08", {}
    eng.chapters = {"A1": "## A1", "B4": "## B4", "B1": "## B1"}
    eng.reg = type("R", (), {"items": []})()
    md = eng.markdown()
    assert "增长诊断与 30 天方案" in md and "对标：本次未选" in md and "## B4" not in md and "## B1" in md


def test_audit_picks_benchmarks_and_refunds_with_its_own_task(monkeypatch):
    from modules import credit_service
    from modules.report_v2 import service

    refunds, seen = [], {}

    async def fake_refund(record, *, reason, amount=None):
        refunds.append(reason)
        return 110

    async def fake_suggest(url, limit=3):
        return ["rival.com", "waffo.ai"][:limit]

    class FakeEngine:
        def __init__(self, brand, competitors, *, kind, progress=None, **k):
            seen.update(competitors=[c["url"] for c in competitors], kind=kind)
            self.card, self.progress = {}, progress

        async def run(self):
            return {"status": "not_sellable", "score": 70, "markdown": "m", "card": {}}

    monkeypatch.setattr(credit_service, "refund", fake_refund)
    monkeypatch.setattr(service, "suggest_competitors", fake_suggest)
    monkeypatch.setattr(service, "Engine", FakeEngine)
    spec, _ = service.validate({"own_url": "waffo.ai"}, "audit")
    saved = {}

    async def go():
        job_id = service.start({"id": "u"}, spec, {"id": "c"}, lambda j, job: saved.update({j: job["status"]}))
        await service.jobs[job_id]["task"]
        return job_id

    job_id = asyncio.run(go())
    assert job_id.startswith("ga-") and saved[job_id] == "below_bar"
    assert seen == {"competitors": ["https://rival.com"], "kind": "audit"}
    assert refunds == ["run_growth_audit_below_bar_refund"]
    assert service.public_view(job_id, service.jobs[job_id])["task"] == "run_growth_audit"


def test_scan_returns_sourced_findings_or_refunds(monkeypatch):
    from modules import credit_service
    from modules.report_v2 import collect as collect_mod, quick, service
    from modules.report_v2.evidence import Registry

    refunds = []

    async def fake_refund(record, *, reason, amount=None):
        refunds.append(reason)
        return 15

    async def fake_collect(brand, competitors, **k):
        assert k["use_similarweb"] is False and k["data_budget_usd"] == service.SCAN_DATA_BUDGET_USD
        reg = Registry("2026-12-08")
        reg.add(brand["name"], "seo", "自然关键词 1,200 个", source="Semrush", url="https://x.test")
        reg.items[0]["id"] = "E1"
        return {"registry": reg, "audit_date": "2026-12-08", "data_cost_usd": 0.1}

    outcome = {}

    async def fake_take(llm, reg, brand, comps, lang):
        return outcome.get("quick")

    monkeypatch.setattr(credit_service, "refund", fake_refund)
    monkeypatch.setattr(collect_mod, "collect", fake_collect)
    monkeypatch.setattr(quick, "take", fake_take)
    monkeypatch.setattr(service, "snapshot_hook", None)
    spec, _ = service.validate({"own_url": "waffo.ai", "lang": "en"}, "scan")

    async def go():
        job_id = service.start({"id": "u"}, spec, {"id": "c"}, lambda *a: None)
        await service.jobs[job_id]["task"]
        return job_id

    outcome["quick"] = {"headline": "", "points": [{"text": "1,200 keywords (E1)", "confidence": "low", "evidence": [
        {"id": "E1", "entity": "Waffo", "source": "Semrush", "date": "2026-12-08", "url": "https://x.test"}]}]}
    ok = asyncio.run(go())
    view = service.public_view(ok, service.jobs[ok])
    assert ok.startswith("qs-") and view["status"] == "completed" and view["task"] == "quick_scan"
    assert "1,200 keywords (E1) (Confidence: Low | E1)" in view["markdown"] and "| E1 | Waffo |" in view["markdown"]
    outcome["quick"] = None
    bad = asyncio.run(go())
    assert service.jobs[bad]["status"] == "failed" and refunds == ["quick_scan_failed_refund"]


def test_finished_audit_emails_the_v2_report_link(monkeypatch):
    from modules import growth_audit_email
    from modules.report_v2 import service

    sent = []

    async def fake_send(**kw):
        sent.append(kw)
        return True

    async def fake_suggest(url, limit=3):
        return ["rival.com"]

    class FakeEngine:
        def __init__(self, *a, progress=None, **k):
            self.card, self.progress = {}, progress

        async def run(self):
            return {"status": "sellable", "score": 82, "markdown": "m", "card": {}}

    monkeypatch.setattr(growth_audit_email, "send_growth_audit_ready_email", fake_send)
    monkeypatch.setattr(service, "suggest_competitors", fake_suggest)
    monkeypatch.setattr(service, "Engine", FakeEngine)
    spec, _ = service.validate({"own_url": "waffo.ai", "lang": "zh"}, "audit")

    async def go():
        job_id = service.start({"id": "u", "email": "a@b.co"}, spec, None, lambda *a: None)
        await service.jobs[job_id]["task"]
        return job_id

    job_id = asyncio.run(go())
    assert service.jobs[job_id]["status"] == "completed" and service.jobs[job_id]["email_notified"] is True
    assert sent == [{"to_email": "a@b.co", "product_name": spec["brand"]["name"], "job_id": job_id, "lang": "zh",
                     "report_url": f"https://www.anyrival.com/zh/growth-plan.html?job={job_id}"}]
    assert "user_email" not in service.public_view(job_id, service.jobs[job_id])


def test_cached_report_matches_only_the_same_spec():
    spec = {"kind": "plan", "lang": "en", "brand": {"name": "A", "url": "https://a.com"},
            "competitors": [{"name": "B", "url": "https://b.com"}, {"name": "C", "url": "https://c.com/"}]}
    view = {"kind": "plan", "lang": "en", "sellable": True, "markdown": "# r",
            "product": {"name": "a", "url": "https://A.com/"},
            "competitors": [{"url": "https://c.com"}, {"url": "https://b.com"}]}
    assert service.same_report(view, spec)
    assert not service.same_report({**view, "product": {"name": "Other", "url": "https://a.com"}}, spec)
    audit = {**spec, "kind": "audit", "competitors": []}
    assert service.same_report({**view, "kind": "audit"}, audit)
    assert not service.same_report({**view, "lang": "zh"}, spec)
    assert not service.same_report({**view, "sellable": False}, spec)
    assert not service.same_report({**view, "competitors": [{"url": "https://b.com"}]}, spec)
    assert not service.same_report({**view, "kind": "audit"}, spec)


def test_start_cached_hands_over_a_completed_copy():
    spec = {"kind": "plan", "lang": "zh", "brand": {"name": "A", "url": "https://a.com"},
            "competitors": [{"name": "B", "url": "https://b.com"}]}
    cached = {"score": 80, "markdown": "# r", "evidence": [], "gaps": [], "timing": {"total_s": 600},
              "card": {"verdict": "v"}, "cached_from": "gp-old", "cached_at": "2026-12-01T00:00:00Z"}
    saved = {}
    job_id = service.start_cached({"id": "u2"}, spec, {"id": "c"}, cached, lambda j, job: saved.update({j: job}))
    view = service.public_view(job_id, saved[job_id])
    assert view["status"] == "completed" and view["sellable"] and view["markdown"] == "# r"
    assert view["cached_from"] == "gp-old" and saved[job_id]["user_id"] == "u2"
    assert service.quality_summary(saved[job_id]["result"]) == []
    service.jobs.pop(job_id, None)


def test_find_cached_serves_only_trusted_owners_and_counts_age_from_the_original():
    spec = {"kind": "plan", "lang": "zh", "brand": {"name": "A", "url": "https://a.com"},
            "competitors": [{"name": "B", "url": "https://b.com"}]}
    view = {"kind": "plan", "lang": "zh", "sellable": True, "markdown": "# r",
            "product": {"name": "A", "url": "https://a.com"}, "competitors": [{"url": "https://b.com"}]}
    now = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime())
    seen = {}

    async def lookup(url, since, owners):
        seen["owners"] = owners
        return [{"id": "gp-copy", "created_at": now,
                 "report": {"report_v2": {**view, "cached_from": "gp-old", "cached_at": "2020-01-01T00:00:00Z"}}},
                {"id": "gp-fresh", "created_at": now, "report": {"report_v2": view}}]

    with mock.patch.dict(os.environ, {"ANALOOK_REPORT_V2_CACHE_OWNERS": "pre"}), \
            mock.patch.object(service, "CACHE_NOT_BEFORE", "2020-01-01T00:00:00"), \
            mock.patch("modules.insforge_client.find_report_v2", side_effect=lookup):
        hit = asyncio.run(service.find_cached(spec, "u1"))
    assert seen["owners"] == ["pre", "u1"]
    assert hit["cached_from"] == "gp-fresh"
    with mock.patch.dict(os.environ, {"ANALOOK_REPORT_V2_CACHE_OWNERS": ""}):
        assert asyncio.run(service.find_cached(spec)) is None


def test_find_cached_never_serves_reports_from_before_country_databases():
    spec = {"kind": "plan", "lang": "zh", "brand": {"name": "A", "url": "https://a.com"}, "competitors": []}
    seen = {}

    async def lookup(url, since, owners):
        seen["since"] = since
        return []

    with mock.patch.dict(os.environ, {"ANALOOK_REPORT_V2_CACHE_OWNERS": "pre"}), \
            mock.patch("modules.insforge_client.find_report_v2", side_effect=lookup):
        asyncio.run(service.find_cached(spec))
    assert seen["since"] >= service.CACHE_NOT_BEFORE


def test_find_cached_skips_scans_and_survives_lookup_errors():
    spec = {"kind": "scan", "lang": "zh", "brand": {"url": "https://a.com"}, "competitors": []}
    assert asyncio.run(service.find_cached(spec)) is None
    with mock.patch("modules.insforge_client.find_report_v2", side_effect=RuntimeError("down")):
        assert asyncio.run(service.find_cached({**spec, "kind": "plan"})) is None


def test_aisa_get_retries_upstream_5xx_once_charged():
    class Resp:
        def __init__(self, code):
            self.status_code, self.headers, self.text = code, {"content-type": "application/json"}, ""

        def json(self):
            return {"ok": 1}

    codes = iter([503, 500, 200])

    class Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, *a, **k):
            return Resp(next(codes))

    c = aisa.AisaClient(budget_usd=1)
    with mock.patch.object(aisa.httpx, "AsyncClient", Client), mock.patch.object(aisa, "RETRY_BACKOFF_S", 0), \
            mock.patch.object(aisa, "_cache_read", return_value=None), mock.patch.object(aisa, "_cache_write"), \
            mock.patch.object(aisa, "_key", return_value="k"):
        data, err = asyncio.run(c.get("/x", {}))
    assert data == {"ok": 1} and err is None and len(c.calls) == 1


def test_web_search_falls_back_when_brave_is_down():
    async def fake_get(path, params, method="GET"):
        if path == "/brave/web/search":
            return None, "http_503"
        assert method == "POST"
        return {"results": [{"title": "T", "link": "https://r.example/1", "snippet": "s", "date": "2026-11-01"}]}, None

    c = aisa.AisaClient(budget_usd=1)
    with mock.patch.object(c, "get", side_effect=fake_get):
        rows, err = asyncio.run(c.web_search("q", 3))
    assert err is None and rows == [{"title": "T", "url": "https://r.example/1", "snippet": "s", "age": "2026-11-01"}]



def test_aisa_get_does_not_resend_after_a_read_timeout():
    sent = []

    class Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, *a, **k):
            sent.append(1)
            raise aisa.httpx.ReadTimeout("slow")

    c = aisa.AisaClient(budget_usd=1)
    with mock.patch.object(aisa.httpx, "AsyncClient", Client), mock.patch.object(aisa, "RETRY_BACKOFF_S", 0), \
            mock.patch.object(aisa, "_cache_read", return_value=None), mock.patch.object(aisa, "_key", return_value="k"):
        data, err = asyncio.run(c.get("/x", {}))
    assert data is None and err == "transport_error" and len(sent) == 1


def test_uncited_competitor_cost_is_still_flagged():
    from modules.report_v2 import redlines as R
    text = "## A0. 决策摘要\n\nCreem 每月内容成本 $1,500，主要投在 X。"
    issues = R.check({"A0": text}, {}, set(), "zh", "2026-12-08")
    assert [i for i in issues if i["type"] == "unsourced_number"]


def test_quick_ratio_must_follow_the_order_of_the_numbers():
    from modules.report_v2.quick import _numbers_sourced
    cited = [{"claim": "Paddle 月访问 769,679"}, {"claim": "Creem 月访问 358,010"}]
    assert _numbers_sourced("Paddle 约是 Creem 的 2.1 倍（769,679 vs 358,010）", cited)
    assert not _numbers_sourced("Creem 约是 Paddle 的 2.1 倍（358,010 vs 769,679）", cited)
    assert _numbers_sourced("Creem 约是 Paddle 的 0.47 倍（358,010 vs 769,679）", cited)


def _stripper(chapters):
    from modules.report_v2.engine import Engine

    eng = Engine.__new__(Engine)
    eng.chapters, eng.card, eng.lang, eng.audit_date = chapters, {}, "zh", "2026-12-08"
    eng.reg = mock.Mock(ids=lambda: set(), render=lambda: "")
    eng.brand = {"name": "AnyRival"}
    eng._limits = lambda: {}
    return eng


def test_last_judge_redline_is_dropped_when_the_report_clears_the_bar():
    eng = _stripper({"A2": "E5 显示两家共享大量自然搜索词（E5）。Bolt 是直接竞品（E11）。\n**所以我们该：** 做对比页。"})
    final = {"score": 78.0, "redlines": [{"type": "conclusion_contradicts_data", "chapter": "A2",
                                          "quote": "E5 显示两家共享大量自然搜索词（E5）。"}]}
    with mock.patch.object(R, "check", return_value=[]):
        eng._clear_last_redlines(final)
    assert final["redlines"] == [] and final["stripped"]
    assert "共享" not in eng.chapters["A2"]


def test_last_redline_stays_when_below_bar_or_not_strippable():
    eng = _stripper({"A2": "E5 显示两家共享大量自然搜索词（E5）。\n**所以我们该：** 做对比页。"})
    low = {"score": 69.5, "redlines": [{"type": "conclusion_contradicts_data", "chapter": "A2", "quote": "E5 显示两家共享大量自然搜索词（E5）。"}]}
    card = {"score": 80.0, "redlines": [{"type": "card_incomplete", "chapter": "card", "detail": "缺停止条件"}]}
    for final in (low, card):
        before = list(final["redlines"])
        with mock.patch.object(R, "check", return_value=[]):
            eng._clear_last_redlines(final)
        assert final["redlines"] == before
    assert "共享" in eng.chapters["A2"]


def test_sentence_about_one_rival_citing_only_another_rivals_evidence_is_entity_mixup():
    ev = "[E1] AnyRival · seo · x · 2026-12-11\n    a\n[E2] Crayon · seo · x · 2026-12-11\n    b\n[E3] Similarweb · web_alternatives · x · 2026-12-11\n    c"
    bad = R.entity_mixups("B3", "争取进入 Crayon 替代方案列表（E3）。", ev, "AnyRival")
    assert [i["type"] for i in bad] == ["entity_mixup"] and "Similarweb" in bad[0]["detail"]
    for ok in ("Crayon 的自然流量更高（E2）。", "借鉴 Similarweb 的做法进入 Crayon 替代方案列表（E3）。",
               "AnyRival 可以照搬这个列表打法（E3）。", "我们也进 Crayon 替代方案列表（E3）。", "Crayon 定价更贵（E1）。"):
        assert not R.entity_mixups("B3", ok, ev, "AnyRival"), ok
    types = {i["type"] for i in R.check({"B3": "争取进入 Crayon 替代方案列表（E3）。\n**所以我们该：** 做。"}, {}, {"E1", "E2", "E3"},
                                        "zh", "2026-12-07", evidence_text=ev, brand="AnyRival")}
    assert "entity_mixup" in types


def test_oss_stage_thresholds_are_not_unsourced_numbers():
    types = {i["type"] for i in R.check({"A1": "| Accumulation (1 K → 5 K) | Not reached | — |\n**So we should:** ship."}, {}, set(),
                                        "en", "2026-12-11")}
    assert "unsourced_number" not in types
    for text in ("Stage: 0 → 1K, next 1K → 5K.", "| Cold-start | 0 → 1K | Active |", "冷启动（0→1K），积累期（1K→5K）。"):
        assert not [i for i in R.check({"A1": text + "\n**So we should:** ship."}, {}, set(), "en", "2026-12-11")
                    if i["type"] == "unsourced_number"], text
    for row in ("| Organic traffic | 100K → 200K visits |", "Monthly visits rose: 1K → 5K.", "| Long-tail traffic | 1K → 5K monthly visits |", "| Cold start (0 → 1 K) | 12,000 monthly visits |"):
        found = [i for i in R.check({"A1": row + "\n**So we should:** ship."}, {}, set(), "en", "2026-12-11")
                 if i["type"] == "unsourced_number"]
        assert found and found[0]["detail"] == row, row


def test_placeholder_rule_is_only_given_to_oss_reports():
    from modules.report_v2 import chapters as C
    args = dict(brand="A", competitors="B", lang="zh", audit_date="2026-12-11")
    assert "[你的技术栈]" in C.writer_system("B3", "t", 900, kind="oss", **args)
    plan = C.writer_system("B3", "t", 900, **args)
    assert "[你的" not in plan and "规则 17" in plan


def test_card_redline_is_cleared_by_rewriting_the_card_when_the_rejudge_passes():
    from modules.report_v2 import engine as E

    def make(flag_again):
        eng = _stripper({"A2": "正文（E1）。\n**所以我们该：** 做。"})
        eng.card = {"verdict": "旧的错误判断，引用别家证据"}
        eng.reg = mock.Mock(ids=lambda: set(), render=lambda: "")
        eng.llm, eng.rubric = None, None
        eng._card_md = lambda: eng.card["verdict"]
        eng.markdown = lambda: eng.card["verdict"]

        async def rewrite(fixes):
            eng.card = {"verdict": "新的判断只引用同主体证据"}
        eng._card = rewrite
        again = [{"type": "entity_mixup", "quote": "新的判断只引用同主体证据"}] if flag_again else []
        return eng, again

    card_flag = {"type": "entity_mixup", "chapter": "结论卡", "quote": "旧的错误判断，引用别家证据"}

    def run(eng, again, redlines):
        final = {"score": 76.0, "redlines": redlines}
        score = mock.AsyncMock(return_value={"total": 74.0, "redlines": again})
        with mock.patch.object(R, "check", return_value=[]), mock.patch.object(E.S, "score", score), \
             mock.patch.object(E.S, "verify", mock.AsyncMock(return_value=again)):
            asyncio.run(eng._clear_card_redlines(final))
        return final, score

    for flag_again in (False, True):
        eng, again = make(flag_again)
        final, _ = run(eng, again, [card_flag])
        if flag_again:
            assert final["redlines"] and eng.card["verdict"].startswith("旧")
        else:
            assert final["redlines"] == [] and eng.card["verdict"].startswith("新") and final["stripped"]

    eng, _ = make(False)
    async def keep_quote(fixes):
        eng.card = {"verdict": "旧的错误判断，引用别家证据，改了一点"}
    eng._card = keep_quote
    final, score = run(eng, [], [card_flag])
    assert final["redlines"] == [card_flag] and not score.called and eng.card["verdict"] == "旧的错误判断，引用别家证据"

    eng, _ = make(False)
    chapter_flag = {"type": "entity_mixup", "chapter": "A2", "quote": "旧的错误判断，引用别家证据"}
    final, score = run(eng, [], [chapter_flag])
    assert final["redlines"] == [chapter_flag] and not score.called

    eng, _ = make(False)
    new_chapter = {"type": "entity_mixup", "chapter": "A2", "quote": "正文（E1）"}
    final, _ = run(eng, [new_chapter], [card_flag])
    assert final["redlines"] == [new_chapter] and eng.card["verdict"].startswith("新")


def test_tinyfish_bypasses_its_cache_and_keys_results_by_the_callers_url(monkeypatch):
    from modules import tinyfish
    sent = {}

    class Resp:
        status_code = 200

        def json(self):
            return {"results": [{"url": u, "text": "<p>$29/month</p>"} for u in sent["urls"]]}

    class Client:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, url, headers=None, json=None):
            sent["urls"] = json["urls"]
            return Resp()

    monkeypatch.setattr(tinyfish, "_API_KEY", "k")
    monkeypatch.setattr(tinyfish.httpx, "AsyncClient", Client)
    out = asyncio.run(tinyfish.fetch_batch_html(["https://a.com/pricing", "https://a.com/p?x=1"]))
    assert all("_af=" in u for u in sent["urls"]) and "x=1&_af=" in sent["urls"][1]
    assert set(out) == {"https://a.com/pricing", "https://a.com/p?x=1"} and out["https://a.com/pricing"]["url"] == "https://a.com/pricing"


def test_pricing_skips_a_question_heading_like_need_more_credits():
    from bs4 import BeautifulSoup
    from modules.pricing import _extract_pricing
    html = ("<div class='plan'><h3>Pro</h3><p>$29/month</p></div><div class='plan'><h3>Team</h3><p>$99/month</p></div>"
            "<div class='plan'><h3>Need more credits?</h3><p>Top-ups from $15/month</p></div>")
    soup = BeautifulSoup(html, "html.parser")
    names = [t["name"] for t in _extract_pricing(soup, soup.get_text("\n"), "https://a.com/pricing", "A").get("tiers") or []]
    assert "Need more credits?" not in names


def test_last_redline_stays_when_markdown_hides_the_quote_or_it_sits_in_a_table():
    bold = _stripper({"A2": "**两家共享大量自然搜索词**（E5）。\n**所以我们该：** 做对比页。"})
    final = {"score": 78.0, "redlines": [{"type": "conclusion_contradicts_data", "chapter": "A2", "quote": "两家共享大量自然搜索词（E5）"}]}
    with mock.patch.object(R, "check", return_value=[]):
        bold._clear_last_redlines(final)
    assert final["redlines"] and "共享" in bold.chapters["A2"]
    table = _stripper({"B3": "| 渠道 | 预算 |\n|---|---|\n| PH 发布 | $300 |\n| 合计 | $1,000 |"})
    final = {"score": 78.0, "redlines": [{"type": "unsourced_number", "chapter": "B3", "detail": "| PH 发布 | $300 |"}]}
    with mock.patch.object(R, "check", return_value=[]):
        table._clear_last_redlines(final)
    assert final["redlines"] and "PH 发布" in table.chapters["B3"]


def test_growth_plan_without_enough_credits_starts_locked_preview_then_unlocks_once(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    import app as app_module
    from modules import credit_service
    from modules.credit_catalog import task_credits

    plan, scan = task_credits("run_growth_plan"), task_credits("quick_scan")
    balance = {"credits": scan}
    charges, started = [], []

    async def fake_charge(user, amount, *, reason, surface="web"):
        charges.append(amount)
        if amount > balance["credits"]:
            return {"ok": False, "error": "INSUFFICIENT_CREDITS"}
        balance["credits"] -= amount
        return {"ok": True, "charge": {"amount": amount}}

    def fake_start(user, spec, charge, persist, *, surface="web", preview=False):
        job_id = f"gp-{len(started)}"
        started.append(preview)
        service.jobs[job_id] = {"status": "locked" if preview else "running", "stage": "done", "spec": spec,
                                "user_id": str(user["id"]), "preview": preview, "credit_charge": charge}
        return job_id

    monkeypatch.setenv("ANALOOK_REPORT_V2", "on")
    monkeypatch.setattr(app_module, "REPORTS_DIR", str(tmp_path))
    monkeypatch.setattr(app_module, "save_report_to_db", mock.AsyncMock(return_value=True))
    monkeypatch.setattr(app_module, "_extract_user", mock.AsyncMock(return_value={"id": "u1"}))
    monkeypatch.setattr(credit_service, "charge", fake_charge)
    monkeypatch.setattr(service, "start", fake_start)
    monkeypatch.setattr(service, "find_cached", mock.AsyncMock(return_value=None))
    monkeypatch.setattr(app_module, "_claimed_previews", set())
    client = TestClient(app_module.app)
    body = {"own_url": "waffo.ai", "competitor_urls": "creem.io", "lang": "en"}

    r = client.post("/api/v2/growth-plan", json=body).json()
    assert r["preview"] is True and r["credits"] == scan and r["unlock_credits"] == plan - scan
    assert started == [True] and balance["credits"] == 0
    view = client.get(f"/api/v2/report/{r['job_id']}").json()
    assert view["status"] == "locked" and view["unlock_credits"] == plan - scan

    unlock = {**body, "from_preview": r["job_id"]}
    assert client.post("/api/v2/growth-plan", json=unlock).status_code == 402
    assert not service.jobs[r["job_id"]].get("converted")
    balance["credits"] = plan - scan
    full = client.post("/api/v2/growth-plan", json=unlock)
    assert full.status_code == 200 and full.json()["credits"] == plan - scan
    assert started[-1] is False and service.jobs[r["job_id"]]["converted"] is True
    balance["credits"] = plan
    assert client.post("/api/v2/growth-plan", json=unlock).status_code == 409
    # A second click that read the preview before the first one marked it converted.
    stale = {"user_id": "u1", "view": {**service.public_view(r["job_id"], service.jobs[r["job_id"]]), "converted": False}}
    monkeypatch.setattr(app_module, "_load_report_v2", lambda job_id: stale)
    assert client.post("/api/v2/growth-plan", json=unlock).status_code == 409
    assert balance["credits"] == plan
    other = {**unlock, "competitor_urls": "stripe.com"}
    assert client.post("/api/v2/growth-plan", json=other).status_code == 409
    monkeypatch.setattr(credit_service, "used_free_preview", mock.AsyncMock(return_value=True))
    balance["credits"] = scan
    again = client.post("/api/v2/growth-plan", json={**body, "competitor_urls": "polar.sh"})
    assert again.status_code == 402 and balance["credits"] == scan


def test_preview_job_writes_card_and_a0_then_locks_with_actions_hidden(monkeypatch):
    from modules.report_v2 import collect as collect_mod, llm as llm_mod
    reg = Registry("2026-12-10")
    reg.add("W", "seo", "Organic keywords 1,200", "https://www.semrush.com/x", source="Semrush")
    reg.add("C", "seo", "Organic keywords 4,800", "https://www.semrush.com/y", source="Semrush")
    for n, item in enumerate(reg.items, 1):
        item["id"] = f"E{n}"
    calls = {}

    async def fake_collect(brand, competitors, **kw):
        calls.update(kw)
        return {"audit_date": "2026-12-10", "entities": [], "registry": reg, "data_cost_usd": 0.2, "provider_calls": []}

    item = {"text": "Search", "confidence": "medium", "evidence": ["E2"]}
    card = {"verdict": "C wins on search", "verdict_confidence": "medium", "verdict_evidence": ["E2"], "pivots": item,
            "best_channel": item, "borrow": [item] * 3, "avoid": [item] * 3,
            "actions": [{"action": "Ship a comparison page", "why": "w", "budget": "$300", "owner": "PM", "metric": "m",
                         "stop_rule": "s", "confidence": "medium", "evidence": ["E2"], "chapter": "B5"}] * 3}

    async def fake_chat(self, system, user, *, role="writer", **kw):
        if role == "quick":
            return '{"headline":"C leads","points":[{"text":"C ranks for 4,800 keywords (E2)","evidence":["E2"],"confidence":"medium"}]}'
        return "## A0. Decision summary\nC leads on search with 4,800 keywords (Confidence: Medium | E2).\n**So we should:** build one page."

    async def fake_json(self, system, user, **kw):
        return dict(card)

    monkeypatch.setattr(collect_mod, "collect", fake_collect)
    monkeypatch.setattr(llm_mod.LLM, "chat", fake_chat)
    monkeypatch.setattr(llm_mod.LLM, "chat_json", fake_json)
    spec = {"kind": "plan", "brand": {"name": "W", "url": "https://waffo.ai"},
            "competitors": [{"name": "C", "url": "https://creem.io"}], "lang": "en"}
    service.jobs["gp-prev"] = {"status": "running", "stage": "collect", "spec": spec, "preview": True,
                               "started_at": time.time(), "drafted": [], "user_id": "u1"}

    async def run():
        hb = asyncio.create_task(asyncio.sleep(30))
        await service._run_job("gp-prev", lambda *a: None, hb)
    asyncio.run(run())
    job = service.jobs["gp-prev"]
    assert job["status"] == "locked", job.get("error_detail")
    assert calls == {"use_similarweb": False, "data_budget_usd": service.PREVIEW_DATA_BUDGET_USD}
    view = service.public_view("gp-prev", job)
    assert view["card"]["actions_locked"] and view["card"]["actions"][0]["action"] == "Ship a comparison page"
    assert not any(k in a for a in view["card"]["actions"] for k in ("budget", "owner", "metric", "stop_rule", "why"))
    assert job["card"]["actions"][0]["budget"] == "$300"
    assert "## A0. Decision summary" in view["markdown"] and "<summary>Evidence cited in this preview (1)</summary>" in view["markdown"]
    assert "| E2 |" in view["markdown"] and "| E1 |" not in view["markdown"]
    assert "## A1" not in view["markdown"] and view["quick"]["points"]
    running = {**job, "status": "running", "stage": "research", "drafted": ["card"]}
    assert service._progress_view(running)["expected_s"] == service.PREVIEW_EXPECTED_S


def test_one_free_preview_per_account_unless_refunded(monkeypatch):
    from modules import credit_service, insforge_client
    rows = []

    async def events(user_id, limit=50, *, reason=None, charge_ids=None):
        return [r for r in rows if (reason is None or r["reason"] == reason)
                and (charge_ids is None or r["metadata"]["charge_id"] in charge_ids)]
    monkeypatch.setattr(insforge_client, "list_account_credit_events", events)
    used = lambda: asyncio.run(credit_service.used_free_preview({"id": "u1"}))
    assert used() is False
    rows.append({"delta": -15, "reason": service.PREVIEW_DEBIT, "metadata": {"charge_id": "c1"}})
    assert used() is True
    rows.append({"delta": 15, "reason": "run_growth_plan_restart_refund", "metadata": {"charge_id": "c1"}})
    assert used() is False
    rows.append({"delta": -15, "reason": service.PREVIEW_DEBIT, "metadata": {"charge_id": "c2"}})
    assert used() is True


def test_english_chapters_use_english_tokens():
    from modules.report_v2 import redlines as R2
    ok = ("## A4. Traffic\nCreem has about 12,000 organic visits (Confidence: Medium | E1). "
          "The search signal is the main driver (Confidence: Medium).\n**So we should:** invest in SEO.")
    assert {i["type"] for i in R2.check({"A4": ok}, {}, {"E1"}, "en", "2026-12-07") if i["chapter"] == "A4"} == set()
    bad = ("## A4. Traffic\nWaffo gets 50,000 monthly visits. 这一段没有翻译成英文，直接把中文留在了英文报告里面。\n"
           "Creem is strong (Confidence: High | E1).")
    found = {i["type"] for i in R2.check({"A4": bad}, {}, {"E1"}, "en", "2026-12-07")}
    assert {"unsourced_number", "chinese_leak", "missing_decision"} <= found
    term = "Build a dedicated 承接 page for it (Confidence: Medium | E1).\n**So we should:** ship it."
    assert "chinese_leak" in {i["type"] for i in R2.check({"A4": term}, {}, {"E1"}, "en", "2026-12-07")}
    plan = "| Reddit | budget $200 | target 20 signups |\n**So we should:** run the test."
    assert {i["type"] for i in R2.check({"B3": plan}, {}, set(), "en", "2026-12-07") if i["chapter"] == "B3"} == set()


def test_english_card_accepts_english_confidence_and_renders_english():
    from modules.report_v2 import redlines as R2
    from modules.report_v2.engine import render_card as rc
    item = {"text": "x", "confidence": "medium", "evidence": ["E1"]}
    card = {"verdict": "Win on search", "verdict_confidence": "high", "verdict_evidence": ["E1"], "pivots": item,
            "best_channel": item, "borrow": [item] * 3, "avoid": [item] * 3,
            "actions": [{"action": "a", "why": "b", "budget": "$1", "owner": "c", "metric": "d", "stop_rule": "e",
                         "confidence": "low", "evidence": [], "chapter": "B3"}] * 3}
    assert R2.check_card(card) == []
    md = rc(card, "en")
    assert "## Verdict card" in md and "(Confidence: high | E1)" in md and "| Action | Why |" in md
    assert not re.search(r"[\u4e00-\u9fff]", md)


def test_english_engine_scales_limits_and_writes_english_titles():
    from modules.report_v2 import chapters as C2
    from modules.report_v2.engine import Engine
    eng = Engine({"name": "Waffo", "url": "https://waffo.ai"}, [{"name": "Creem", "url": "https://creem.io"}], lang="en")
    zh = Engine({"name": "Waffo", "url": "https://waffo.ai"}, [{"name": "Creem", "url": "https://creem.io"}])
    assert eng._limits()["A1"] == int(zh._limits()["A1"] * C2.EN_WORDS) and eng._cap("A") < zh._cap("A")
    sys = C2.writer_system("A1", "产品与商业模式", 900, brand="Waffo", competitors="Creem", lang="en", audit_date="2026-12-07")
    assert "## A1. Product and business model" in sys and "**So we should:**" in sys


def test_english_appendix_translates_only_chinese_evidence_rows():
    from modules.report_v2 import translate as T

    class FakeLLM:
        async def chat(self, sys, text, **k):
            return text.replace("导航：Pricing", "Nav: Pricing").replace("官网实抓", "Website (fetched live)")

    md = ("## A1. Product\nText (Confidence: High | E1)\n\n## Appendix: Evidence table\n\n| ID | Entity |\n\n"
          "| E1 | Waffo | site | 官网实抓 | 2026-12-07 | 导航：Pricing | https://waffo.ai |\n\n| E2 | Creem | seo | Semrush | x | 634 | u |")
    out = asyncio.run(T.english_appendix(FakeLLM(), md))
    assert "Nav: Pricing" in out and "| E2 | Creem |" in out and not re.search(r"[\u4e00-\u9fff]", out)


def test_namesake_site_on_other_domain_is_dropped():
    from modules.report_v2.collect import _namesake_site
    assert _namesake_site("https://waffo.com/en/solutions/ai", "waffo.ai")
    assert not _namesake_site("https://blog.waffo.ai/post", "waffo.ai")
    assert not _namesake_site("https://www.waffo.ai/pricing", "waffo.ai")
    assert not _namesake_site("https://www.producthunt.com/products/waffo", "waffo.ai")


def test_last_redline_in_a_table_without_total_drops_the_row():
    table = _stripper({"B1": "| # | Block | Issue |\n|---|---|---|\n| 4 | Hero | Vague claim |\n| 5 | Trust | No visible customer logos on the site |"})
    final = {"score": 78.0, "redlines": [{"type": "conclusion_contradicts_data", "chapter": "B1", "quote": "No visible customer logos on the site"}]}
    with mock.patch.object(R, "check", return_value=[]):
        table._clear_last_redlines(final)
    assert not final["redlines"] and "logos" not in table.chapters["B1"] and "Hero" in table.chapters["B1"]


def test_last_redline_in_a_budget_table_stays_when_total_sits_below_it():
    text = "| Channel | Budget |\n|---|---|\n| Reddit | 200 |\n| PH launch | 300 |\n\nTotal: 500 (budget)."
    table = _stripper({"B3": text})
    final = {"score": 78.0, "redlines": [{"type": "unsourced_number", "chapter": "B3", "detail": "| PH launch | 300 |"}]}
    with mock.patch.object(R, "check", return_value=[]):
        table._clear_last_redlines(final)
    assert final["redlines"] and "PH launch" in table.chapters["B3"]
    plan = _stripper({"B3": "| Channel | Budget |\n|---|---|\n| Reddit | $200 |\n| PH launch | $800 |"})
    final = {"score": 78.0, "redlines": [{"type": "unsourced_number", "chapter": "B3", "detail": "| PH launch | $800 |"}]}
    with mock.patch.object(R, "check", return_value=[]):
        plan._clear_last_redlines(final)
    assert final["redlines"] and "PH launch" in plan.chapters["B3"]


def test_english_price_named_as_plan_still_needs_a_source():
    from modules.report_v2 import redlines as R2
    unit = "Creem's Pro Plan costs $49 per month, versus 30,000 monthly visits."
    assert "unsourced_number" in {i["type"] for i in R2.check({"A1": unit}, {}, set(), "en", "2026-12-07")}
    assert "unsourced_number" in {i["type"] for i in R2.check({"A1": "Creem 月访问 30,000 次，target 不明。"}, {}, set(), "zh", "2026-12-07")}


def test_english_confidence_tag_in_a_table_cell_keeps_the_cell():
    from modules.report_v2.engine import TAG_PIPE
    row = "| Trust | Add logos (Confidence: Medium | E21, E22) | Signups |"
    fixed = TAG_PIPE.sub(r"\1 \\| ", row)
    assert fixed == "| Trust | Add logos (Confidence: Medium \\| E21, E22) | Signups |"
    assert TAG_PIPE.sub(r"\1 \\| ", fixed) == fixed


def test_last_redline_quoting_an_escaped_confidence_tag_drops_the_row():
    table = _stripper({"B1": "| # | Block | Issue |\n|---|---|---|\n| 4 | Hero | Vague claim |\n| 5 | Trust | No logos (Confidence: Medium | E21) |"})
    final = {"score": 78.0, "redlines": [{"type": "conclusion_contradicts_data", "chapter": "B1", "quote": "| 5 | Trust | No logos (Confidence: Medium \\| E21) |"}]}
    with mock.patch.object(R, "check", return_value=[]):
        table._clear_last_redlines(final)
    assert not final["redlines"] and "logos" not in table.chapters["B1"]
