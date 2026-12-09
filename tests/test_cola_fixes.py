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
        self.assertEqual("请先登录", self._error(referer="https://www.analook.com/zh/growth-plan.html"))
        self.assertEqual("请先登录", self._error(**{"accept-language": "zh-CN,zh;q=0.9"}))

    def test_english_page_wins_over_chinese_browser(self):
        self.assertEqual("Please sign in first", self._error(
            referer="https://www.analook.com/growth-plan.html", **{"accept-language": "zh-CN"}))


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


if __name__ == "__main__":
    unittest.main()
