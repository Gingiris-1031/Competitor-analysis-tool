import json
import re
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import app as app_module
from scripts import build_pseo


class PseoBuildTest(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        self.data = self.root / "data/pseo/companies.json"
        self.analysis_path = self.root / "data/pseo/analysis.json"
        self.data.parent.mkdir(parents=True)
        (self.root / "data/teardowns").mkdir(parents=True)
        (self.root / "static/reports").mkdir(parents=True)
        (self.root / "static/lists").mkdir(parents=True)
        (self.root / "static/reports/index.html").write_text(
            "<main>\n  <!-- FAQ -->\n</main>\n", encoding="utf-8"
        )
        self.category = "test-category"
        self.companies = [self.company("alpha", "Alpha"), self.company("beta", "Beta"),
                          self.company("gamma", "Gamma")]
        self.data.write_text(json.dumps(self.companies), encoding="utf-8")
        self.patches = [
            patch.object(build_pseo, "ROOT", self.root),
            patch.object(build_pseo, "DATA", self.data),
            patch.object(build_pseo, "ANALYSIS", self.analysis_path),
            patch.object(build_pseo, "CATEGORIES", {
                self.category: ("Test companies", "tools for tests"),
            }),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tempdir.cleanup()

    def company(self, slug, name, reviewed=True):
        return {
            "slug": slug,
            "name": name,
            "url": f"https://{slug}.example.com",
            "category": "test-category",
            "collected_at": "2026-12-12",
            "reviewed_by": "editor" if reviewed else None,
            "traffic": {
                "monthly_visits": 900,
                "metric": "estimated organic visits",
                "month": "2026-05",
                "confidence": "medium",
                "source": "Example traffic source",
                "history": [
                    {"month": "2026-03", "etv": 1000, "keywords": 100},
                    {"month": "2026-05", "etv": 900, "keywords": 30},
                ],
            },
            "pricing": {"from": "$10/month", "source": "Pricing page", "changes": []},
            "competitors": [
                {"name": other, "difference": "A different approach"}
                for other in ("Alpha", "Beta", "Gamma") if other != name
            ] + [{"name": "Other tool", "difference": "A further comparison"}],
            "observations": [
                {"text": f"Observation {i} for {name}", "source": f"Source {i}"}
                for i in range(3)
            ],
        }

    @staticmethod
    def analysis(paragraphs=None):
        return {
            "written_at": "2026-12-12",
            "paragraphs": paragraphs if paragraphs is not None else [
                {"heading": f"Finding {i}", "text": f"Analysis text {i}", "sources": [f"Source {i}"]}
                for i in range(3)
            ],
        }

    def test_missing_analysis_is_a_validation_problem(self):
        problems = build_pseo.validate([self.companies[0]])
        self.assertIn("alpha: missing analysis", problems)

    def test_analysis_paragraph_without_source_is_a_validation_problem(self):
        analysis = {"alpha": self.analysis([
            {"heading": "First", "text": "Text", "sources": ["Source"]},
            {"heading": "Second", "text": "Text", "sources": []},
            {"heading": "Third", "text": "Text", "sources": ["Source"]},
        ])}
        problems = build_pseo.validate([self.companies[0]], analysis)
        self.assertIn("alpha: analysis paragraph without source", problems)
        short_analysis = {"alpha": self.analysis([
            {"heading": "One", "text": "Text", "sources": ["Source"]},
        ])}
        self.assertIn("alpha: analysis needs 3+ paragraphs",
                      build_pseo.validate([self.companies[0]], short_analysis))

    def test_analysis_section_is_escaped_and_after_competitors(self):
        analysis = {"alpha": self.analysis([
            {"heading": "Signal & <detail>", "text": "Text <b>not markup</b> & more",
             "sources": ["https://example.com/?a=1&b=2", "A source & note"]},
            {"heading": "Second", "text": "Text", "sources": ["Source"]},
            {"heading": "Third", "text": "Text", "sources": ["Source"]},
        ])}
        doc = build_pseo.company_page(self.companies[0], self.companies, analysis)
        competitors = doc.index("Alpha competitors and how they differ")
        competitor_table_end = doc.index("</table>", competitors)
        analysis_heading = doc.index("What the numbers say about Alpha")
        growth = doc.index("Growth observations")

        self.assertLess(competitor_table_end, analysis_heading)
        self.assertLess(analysis_heading, growth)
        self.assertIn("<h3>Signal &amp; &lt;detail&gt;</h3>", doc)
        self.assertIn("<p>Text &lt;b&gt;not markup&lt;/b&gt; &amp; more</p>", doc)
        self.assertIn('href="https://example.com/?a=1&amp;b=2" rel="nofollow noopener"', doc)
        self.assertIn("A source &amp; note", doc)

    def test_build_skips_teardowns_and_unreviewed_pages_from_sitemaps(self):
        self.companies[1]["reviewed_by"] = None
        self.data.write_text(json.dumps(self.companies), encoding="utf-8")
        (self.root / "data/teardowns/gamma.json").write_text("{}", encoding="utf-8")
        self.analysis_path.write_text(json.dumps({
            "alpha": self.analysis(),
            "beta": self.analysis(),
        }), encoding="utf-8")

        with patch.object(build_pseo, "validate", return_value=[]), \
                patch.object(build_pseo, "MIN_WORDS", 0), \
                patch.object(build_pseo, "MAX_SIMILARITY", 1):
            result = build_pseo.build()
        sitemap = (self.root / "static/sitemap-reports.xml").read_text(encoding="utf-8")

        self.assertEqual(["gamma"], result["skipped"])
        self.assertEqual(2, result["pages"])
        self.assertFalse(result["problems"])
        self.assertFalse((self.root / "static/reports/gamma.html").exists())
        self.assertNotIn("gamma: missing analysis", result["problems"])
        self.assertIn('<meta name="robots" content="noindex,follow">', (
            self.root / "static/reports/beta.html"
        ).read_text(encoding="utf-8"))
        self.assertIn("/reports/alpha.html", sitemap)
        self.assertNotIn("/reports/beta.html", sitemap)
        self.assertNotIn("/reports/gamma.html", sitemap)

    def test_build_does_not_write_pages_or_sitemaps_when_validation_fails(self):
        self.companies[0]["observations"][0]["source"] = ""
        self.data.write_text(json.dumps(self.companies), encoding="utf-8")
        self.analysis_path.write_text(json.dumps({
            company["slug"]: self.analysis() for company in self.companies
        }), encoding="utf-8")

        result = build_pseo.build(write=True)

        self.assertTrue(self.companies[0]["reviewed_by"])
        self.assertIn("alpha: observation without source", result["problems"])
        self.assertFalse((self.root / "static/reports/alpha.html").exists())
        self.assertFalse((self.root / "static/sitemap-reports.xml").exists())

    def test_build_check_does_not_write_reports_hub(self):
        index_path = self.root / "static/reports/index.html"
        original = index_path.read_text(encoding="utf-8")
        with patch.object(build_pseo, "validate", return_value=[]), \
                patch.object(build_pseo, "MIN_WORDS", 0), \
                patch.object(build_pseo, "MAX_SIMILARITY", 1):
            build_pseo.build(write=False)
        self.assertEqual(original, index_path.read_text(encoding="utf-8"))

    def test_list_page_lede_skips_largest_low_confidence_change(self):
        amplitude = self.company("amplitude", "Amplitude")
        umami = self.company("umami", "Umami")
        for company in (amplitude, umami):
            company["category"] = "product-analytics"
        amplitude["traffic"]["monthly_visits"] = 900
        umami["traffic"]["monthly_visits"] = 5000
        umami["traffic"]["confidence"] = "low"
        amplitude["traffic"]["history"] = [
            {"month": "2025-05", "etv": 1000, "keywords": 100},
            {"month": "2026-05", "etv": 740, "keywords": 100},
        ]
        umami["traffic"]["history"] = [
            {"month": "2025-05", "etv": 1000, "keywords": 100},
            {"month": "2026-05", "etv": 40, "keywords": 100},
        ]

        with patch.object(build_pseo, "CATEGORIES", {
            "product-analytics": ("Product analytics tools", "analytics tools"),
        }):
            doc = build_pseo.list_page("product-analytics", [amplitude, umami])

        lede_start = doc.index('<p class="lede">')
        lede = doc[lede_start:doc.index("</p>", lede_start)]
        self.assertIn("Among companies without low traffic confidence, Amplitude gets the most", lede)
        self.assertIn(
            "Among companies without low traffic confidence, Amplitude changed the most over 12 months (-26%).",
            lede,
        )
        self.assertNotIn("Umami changed the most", lede)

    def test_all_low_confidence_list_leads_are_marked(self):
        amplitude = self.company("amplitude", "Amplitude")
        umami = self.company("umami", "Umami")
        for company in (amplitude, umami):
            company["category"] = "product-analytics"
            company["traffic"]["confidence"] = "low"
        amplitude["traffic"]["monthly_visits"] = 900
        umami["traffic"]["monthly_visits"] = 1200
        amplitude["traffic"]["history"] = [
            {"month": "2025-05", "etv": 1000, "keywords": 100},
            {"month": "2026-05", "etv": 740, "keywords": 100},
        ]
        umami["traffic"]["history"] = [
            {"month": "2025-05", "etv": 1000, "keywords": 100},
            {"month": "2026-05", "etv": 40, "keywords": 100},
        ]

        with patch.object(build_pseo, "CATEGORIES", {
            "product-analytics": ("Product analytics tools", "analytics tools"),
        }):
            doc = build_pseo.list_page("product-analytics", [amplitude, umami])

        lede_start = doc.index('<p class="lede">')
        lede = doc[lede_start:doc.index("</p>", lede_start)]
        self.assertIn("Umami gets the most US organic search visits (about 1,200 a month) (low confidence).", lede)
        self.assertIn("Umami changed the most over 12 months (-96%) (low confidence).", lede)

    def test_homepage_share_copy_attributes_top_pages_snapshot(self):
        company = self.company("alpha", "Alpha")
        company["traffic"]["homepage_share"] = 0.175
        company["traffic"]["top_pages"] = [
            {"url": "https://alpha.example.com/blog", "etv": 80, "keywords": 10},
        ]

        company_doc = build_pseo.company_page(company, [company])
        list_doc = build_pseo.list_page(self.category, [company])

        self.assertIn("homepage share of organic visits (top-pages snapshot)", company_doc)
        self.assertIn(
            "In the provider's top-pages snapshot (a separate estimate from the monthly total above), "
            "about 18% of organic visits go to the homepage, and the page with the most search visits "
            "is https://alpha.example.com/blog with about 80 a month.",
            company_doc,
        )
        self.assertIn(
            "In the provider's top-pages snapshot, about 18% of organic search traffic went to the homepage.",
            list_doc,
        )

    def test_current_teardown_slugs_are_skipped_without_json_files(self):
        companies = [self.company("cursor", "Cursor"), *self.companies[:2]]
        self.data.write_text(json.dumps(companies), encoding="utf-8")
        self.analysis_path.write_text(json.dumps({
            "alpha": self.analysis(),
            "beta": self.analysis(),
        }), encoding="utf-8")

        result = build_pseo.build()

        self.assertEqual(["cursor"], result["skipped"])
        self.assertFalse((self.root / "static/reports/cursor.html").exists())
        self.assertNotIn("cursor: missing analysis", result["problems"])

    def test_app_serves_generated_pseo_routes(self):
        client = TestClient(app_module.app)
        for path in ("/sitemap_index.xml", "/reports/notion.html", "/lists/ai-coding-tools.html"):
            with self.subTest(path=path):
                self.assertEqual(200, client.get(path).status_code)

    def test_sitemap_index_and_unreviewed_report_sitemap(self):
        companies = [self.company("alpha", "Alpha"), self.company("beta", "Beta")]
        for company in companies:
            company["reviewed_by"] = None
        companies[1]["collected_at"] = "2026-12-13"

        build_pseo.write_sitemaps(companies)

        ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
        index = ET.parse(self.root / "static/sitemap_index.xml").getroot()
        sitemaps = index.findall("sm:sitemap", ns)
        self.assertEqual([
            "https://www.anyrival.com/sitemap.xml",
            "https://www.anyrival.com/sitemap-reports.xml",
            "https://www.anyrival.com/sitemap-lists.xml",
        ], [item.findtext("sm:loc", namespaces=ns) for item in sitemaps])
        self.assertEqual(["2026-12-13"] * 3, [
            item.findtext("sm:lastmod", namespaces=ns) for item in sitemaps
        ])
        reports = ET.parse(self.root / "static/sitemap-reports.xml").getroot()
        self.assertEqual([], reports.findall("sm:url", ns))

    def test_keyword_index_note_uses_dataset_medians(self):
        self.companies[1]["traffic"]["history"] = [
            {"month": "2026-03", "etv": 1000, "keywords": 200},
            {"month": "2026-05", "etv": 950, "keywords": 160},
        ]
        self.companies[2]["traffic"]["history"] = [
            {"month": "2026-03", "etv": 1000, "keywords": 100},
            {"month": "2026-05", "etv": 800, "keywords": 30},
        ]
        kw_ratio, etv_ratio, count = build_pseo.keyword_index_shift(self.companies)
        doc = build_pseo.company_page(
            self.companies[0], self.companies, {}, (kw_ratio, etv_ratio, count)
        )

        self.assertEqual((0.3, 0.9, 3), (kw_ratio, etv_ratio, count))
        self.assertIn(
            "keyword counts of 2 of the 3 sites we track fell by a median 70% "
            "while their estimated visits fell a median 10%",
            doc,
        )


class PseoHubBlockTest(unittest.TestCase):
    def test_hub_links_reviewed_reports_and_all_indexable_lists_idempotently(self):
        root = Path(__file__).resolve().parents[1]
        companies = json.loads((root / "data/pseo/companies.json").read_text(encoding="utf-8"))
        skipped = build_pseo.skipped_company_slugs(companies)
        index = (root / "static/reports/index.html").read_text(encoding="utf-8")

        once = build_pseo.update_pseo_hub(index, companies, skipped)
        twice = build_pseo.update_pseo_hub(once, companies, skipped)
        start = once.index(build_pseo.PSEO_HUB_START)
        end = once.index(build_pseo.PSEO_HUB_END, start) + len(build_pseo.PSEO_HUB_END)
        block = once[start:end]
        reviewed = build_pseo.reviewed_company_pages(companies, skipped)
        reviewed_slugs = {company["slug"] for company in reviewed}

        self.assertEqual(once, twice)
        self.assertEqual(1, once.count(build_pseo.PSEO_HUB_START))
        self.assertEqual(1, once.count(build_pseo.PSEO_HUB_END))
        self.assertIn(f"for {len(reviewed)} SaaS products", block)
        for company in reviewed:
            self.assertIn(f'href="/reports/{company["slug"]}.html"', block)
        for company in companies:
            if company["slug"] not in reviewed_slugs:
                self.assertNotIn(f'href="/reports/{company["slug"]}.html"', block)

        self.assertNotIn('href="/reports/cursor.html"', block)
        for category in build_pseo.CATEGORIES:
            self.assertIn(f'href="/lists/{category}.html"', block)

    def test_legacy_teardown_lists_are_indexable_without_linking_cursor(self):
        root = Path(__file__).resolve().parents[1]
        companies = json.loads((root / "data/pseo/companies.json").read_text(encoding="utf-8"))
        list_pages = {
            category: build_pseo.list_page(category, companies)
            for category in (
                "ai-coding-tools",
                "developer-infrastructure",
                "productivity-collaboration",
            )
        }

        for category, doc in list_pages.items():
            with self.subTest(category=category):
                self.assertIn('<meta name="robots" content="index,follow">', doc)

        ai_coding = list_pages["ai-coding-tools"]
        self.assertNotIn('href="/reports/cursor.html"', ai_coding)
        self.assertIn("<h3>Cursor</h3>", ai_coding)
        self.assertNotIn("Full Cursor analysis", ai_coding)
        schemas = [
            json.loads(payload)
            for payload in re.findall(
                r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>',
                ai_coding,
                re.S,
            )
        ]
        item_list = next(schema for schema in schemas if schema.get("@type") == "ItemList")
        cursor_item = next(item for item in item_list["itemListElement"] if item["name"] == "Cursor")
        self.assertNotIn("url", cursor_item)

        developer_infrastructure = list_pages["developer-infrastructure"].split("<!-- ac:footer -->", 1)[0]
        productivity = list_pages["productivity-collaboration"].split("<!-- ac:footer -->", 1)[0]
        self.assertIn('href="/reports/vercel.html"', developer_infrastructure)
        self.assertIn('href="/reports/linear.html"', productivity)

    def test_generated_pseo_pages_do_not_link_to_legacy_cursor(self):
        root = Path(__file__).resolve().parents[1]
        companies = json.loads((root / "data/pseo/companies.json").read_text(encoding="utf-8"))
        skipped = build_pseo.skipped_company_slugs(companies)
        analysis = build_pseo.load_analysis()
        keyword_shift = build_pseo.keyword_index_shift(companies)

        for company in companies:
            if company["slug"] in skipped:
                continue
            doc = build_pseo.company_page(company, companies, analysis, keyword_shift)
            with self.subTest(report=company["slug"]):
                self.assertNotIn('href="/reports/cursor.html"', doc)

        for category in build_pseo.CATEGORIES:
            doc = build_pseo.list_page(category, companies)
            with self.subTest(list_page=category):
                self.assertNotIn('href="/reports/cursor.html"', doc)

        block = build_pseo.render_pseo_hub_block(companies, skipped)
        self.assertNotIn('href="/reports/cursor.html"', block)


if __name__ == "__main__":
    unittest.main()
