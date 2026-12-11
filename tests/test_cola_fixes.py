import os
import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient


class ApiErrorLanguageTests(unittest.TestCase):
    def setUp(self):
        import app
        self.client = TestClient(app.app)

    def _error(self, **headers):
        with patch("app._extract_user", AsyncMock(return_value=None)):
            r = self.client.post("/api/v2/quick-scan", json={}, headers=headers)
        self.assertEqual(401, r.status_code)
        return r.json()["error"]

    def test_api_clients_get_english(self):
        self.assertEqual("Please sign in first", self._error())

    def test_chinese_pages_get_chinese(self):
        self.assertEqual("请先登录", self._error(referer="https://www.anyrival.com/zh/growth-plan.html"))
        self.assertEqual("请先登录", self._error(**{"accept-language": "zh-CN,zh;q=0.9"}))

    def test_english_page_wins_over_chinese_browser(self):
        self.assertEqual("Please sign in first", self._error(
            referer="https://www.anyrival.com/growth-plan.html", **{"accept-language": "zh-CN"}))


    def test_accept_language_weights(self):
        from app import _accept_language_pick
        self.assertEqual("zh", _accept_language_pick("en;q=0.5, zh-CN;q=0.9"))
        self.assertEqual("en", _accept_language_pick("en-US,en;q=0.9,zh;q=0.8"))
        self.assertEqual("en", _accept_language_pick("fr-FR"))


class PublicReportsSourceTests(unittest.IsolatedAsyncioTestCase):
    async def test_source_is_not_capped_at_gallery_size(self):
        import app
        rows = [{"id": f"r{i}", "url": f"https://site{i}.com", "product_name": f"S{i}",
                 "created_at": "2026-12-01"} for i in range(75)]
        app._public_reports_cache["data"] = None
        with patch("modules.insforge_client.get_internal_cache", AsyncMock(return_value=None)), \
             patch("modules.insforge_client.get_public_report_gallery_rows", AsyncMock(return_value=rows)), \
             patch("modules.insforge_client.set_internal_cache", AsyncMock()):
            reports = await app._public_reports_data()
        app._public_reports_cache["data"] = None
        self.assertEqual(75, len(reports))


class CatalogAliasTests(unittest.TestCase):
    def test_analyze_competitor_quotes_quick_scan_price(self):
        from modules import credit_catalog
        with patch.dict(os.environ, {"ANALOOK_CREDIT_PRICING": "v2"}):
            quote = credit_catalog.estimate("analyze_competitor")
            self.assertEqual(credit_catalog.estimate("quick_scan")["credits"], quote["credits"])
        self.assertEqual(15, quote["credits"])
        self.assertTrue(quote["available"])
        self.assertEqual("quick_scan", quote["alias_of"])


class BrowsePublicReportsTests(unittest.IsolatedAsyncioTestCase):
    async def test_paging_reports_total(self):
        from modules import mcp_app
        rows = [{"id": f"r{i}", "product_name": f"P{i}", "domain": f"p{i}.com",
                 "category": "AI / Agents" if i % 2 else "Dev Tools"} for i in range(150)]
        with patch("app._public_reports_data", AsyncMock(return_value=rows)):
            first = await mcp_app.browse_public_reports(limit=100)
            last = await mcp_app.browse_public_reports(limit=100, offset=100)
            ai = await mcp_app.browse_public_reports(category="ai", limit=10)
            bad = await mcp_app.browse_public_reports(limit="x")
        self.assertEqual((100, 150, 100), (first["count"], first["total"], first["next_offset"]))
        self.assertEqual((50, None), (last["count"], last["next_offset"]))
        self.assertEqual((10, 75), (ai["count"], ai["total"]))
        self.assertEqual("INVALID_ARGUMENT", bad["error"])




class QuickScanMarkdownTests(unittest.TestCase):
    def _md(self, lang):
        from modules.report_v2.quick import scan_markdown
        quick = {"headline": "h", "points": [{"text": "Point", "confidence": "medium",
                                               "evidence": [{"id": "E1"}, {"id": "E2"}]}]}
        return scan_markdown("Acme", quick, [], "2026-12-09", lang)

    def test_english_confidence_tag_uses_ascii_punctuation(self):
        md = self._md("en")
        self.assertIn("1. Point (Confidence: Medium | E1,E2)", md)
        self.assertNotIn("（", md)

    def test_chinese_confidence_tag_unchanged(self):
        self.assertIn("1. Point（置信度：中｜E1,E2）", self._md("zh"))


if __name__ == "__main__":
    unittest.main()
