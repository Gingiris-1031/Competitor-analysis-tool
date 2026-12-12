import re
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

import app as app_module

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "static"


class PartnersEntryPointsTest(unittest.TestCase):
    def test_every_shared_header_links_partners(self):
        for page in STATIC.rglob("*.html"):
            html = page.read_text(encoding="utf-8")
            m = re.search(r"<!-- ac:header -->.*?<!-- /ac:header -->", html, re.S)
            if not m:
                continue
            rel = page.relative_to(STATIC).as_posix()
            want = "/zh/partners.html" if rel.startswith("zh/") else "/partners.html"
            self.assertIn(f'<a href="{want}">', m.group(0), rel)

    def test_pricing_and_home_link_partners(self):
        for rel, want in (("pricing.html", "/partners.html"), ("zh/pricing.html", "/zh/partners.html")):
            html = (STATIC / rel).read_text(encoding="utf-8")
            cta = re.search(r'<p[^>]*id="partners-cta".*?</p>', html, re.S)
            self.assertIsNotNone(cta, rel)
            self.assertIn(f'href="{want}"', cta.group(0))
            self.assertIn("30%", cta.group(0))
        for rel, want in (("index.html", "/partners.html"), ("zh/index.html", "/zh/partners.html")):
            html = (STATIC / rel).read_text(encoding="utf-8")
            strip = re.search(r'<section class="partners-strip".*?</section>', html, re.S)
            self.assertIsNotNone(strip, rel)
            self.assertIn(f'href="{want}"', strip.group(0))
            self.assertLess(html.index('class="closing"'), strip.start(), rel)
            self.assertLess(strip.start(), html.index("<!-- ac:footer -->"), rel)


class DataSourceClaimsTest(unittest.TestCase):
    PAGES = ["workspace.html", "zh/workspace.html", "comparison.html", "zh/comparison.html",
             "reports/index.html", "zh/reports/index.html", "privacy.html", "zh/privacy.html",
             "pricing.html", "zh/pricing.html", "index.html", "zh/index.html"]

    def _product_pages(self):
        for rel in self.PAGES:
            yield rel
        for sub in ("alternatives", "compare"):
            for page in (STATIC / sub).glob("*.html"):
                yield page.relative_to(STATIC).as_posix()

    def test_no_outdated_source_count(self):
        bad = re.compile(r"15\+ ?(?:data sources|sources|signals?|signal categories|APIs|数据源|信号)|13 other signal")
        for rel in self._product_pages():
            html = (STATIC / rel).read_text(encoding="utf-8")
            self.assertIsNone(bad.search(html), rel)

    def test_product_pages_do_not_claim_dataforseo(self):
        for rel in self._product_pages():
            html = (STATIC / rel).read_text(encoding="utf-8")
            # Sample-report caveats describe data collected in June 2026 and stay accurate.
            html = re.sub(r"[^<>]*(?:Data as of June 2026|数据截至 2026 年 6 月|Reports updated June 2026|报告更新于 2026 年 6 月|not total website traffic\. Actual total traffic is|实际总流量通常显著更高)[^<>]*", "", html)
            self.assertNotIn("DataForSEO", html, rel)

    def test_report_meta_uses_ten_sources(self):
        for zh in (True, False):
            _, desc = app_module._report_seo("Linear", "linear.app", zh)
            self.assertIn("10", desc)
            self.assertNotIn("15", desc)


class SitemapReportLanguageTest(unittest.TestCase):
    def setUp(self):
        app_module._sitemap_lang_cache.clear()

    def test_chinese_reports_listed_at_zh_url(self):
        reports = [
            {"id": "en1", "created_at": "2026-12-01"},
            {"id": "zh1", "created_at": "2026-12-02"},
            {"id": "ga-x", "created_at": "2026-12-03"},
        ]
        metas = {"en1": {"lang": "en"}, "zh1": {"lang": "zh"}}
        with patch.object(app_module, "_public_reports_data", AsyncMock(return_value=reports)), \
             patch.object(app_module, "_lookup_report_meta", AsyncMock(side_effect=lambda rid: metas.get(rid))):
            xml = TestClient(app_module.app).get("/sitemap.xml").text
        self.assertIn("<loc>https://www.anyrival.com/report/en1</loc>", xml)
        self.assertIn('hreflang="zh" href="https://www.anyrival.com/zh/report/en1"', xml)
        self.assertIn("<loc>https://www.anyrival.com/zh/report/zh1</loc>", xml)
        self.assertNotIn("https://www.anyrival.com/report/zh1", xml)
        self.assertIn("<lastmod>2026-12-02</lastmod>", xml)
        self.assertNotIn("ga-x", xml)
        self.assertIn('xmlns:xhtml="http://www.w3.org/1999/xhtml"', xml)

    def test_failed_language_lookup_is_retried(self):
        lookup = AsyncMock(side_effect=[None, {"lang": "zh"}])
        with patch.object(app_module, "_lookup_report_meta", lookup):
            import asyncio
            self.assertEqual("", asyncio.run(app_module._sitemap_report_lang("zh2")))
            self.assertEqual("zh", asyncio.run(app_module._sitemap_report_lang("zh2")))


if __name__ == "__main__":
    unittest.main()
