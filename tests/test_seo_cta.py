import re
import unittest
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "static"
PAGES = sorted(STATIC.glob("compare/*.html")) + sorted(STATIC.glob("alternatives/*.html"))


class SeoCtaTest(unittest.TestCase):
    def test_every_compare_and_alternatives_page_meets_the_cta_spec(self):
        self.assertEqual(len(PAGES), 25)
        for path in PAGES:
            html = path.read_text()
            main = html[html.index("<main"):html.index("</main>")]
            template = "compare" if path.parent.name == "compare" else "alternatives"
            with self.subTest(page=path.name, template=template):
                self.assertIn(f'data-seo-template="{template}"', main)
                hero = main.index('data-placement="hero"')
                self.assertLess(hero, main.index("<h2"))
                for placement in ("hero", "inline", "end"):
                    self.assertIn(f'data-placement="{placement}"', main)
                # Only the added mid-page CTA counts as inline; links already in the copy are "body".
                for tag in re.findall(r'<a\b[^>]*data-placement="inline"[^>]*>', main):
                    self.assertIn('data-variant="v1"', tag)
                self.assertNotRegex(html, r'href="/[^"]*utm_')
                self.assertNotIn("Try AnyRival free — no signup required", html)
                self.assertNotIn('href="/" class', main)
                self.assertIn('action="/workspace.html"', main)
                self.assertIn("/js/seo-cta.js", html)
                self.assertIn("/css/seo-cta.css", html)

    def test_tracker_sends_the_four_properties_and_prefills_workspace(self):
        js = (STATIC / "js/seo-cta.js").read_text()
        for prop in ("template:", "page:", "placement:", "variant:"):
            self.assertIn(prop, js)
        self.assertIn("'?url=' + encodeURIComponent(url) + '&surface='", js)
        self.assertNotIn("utm_", js)

    def test_workspace_carries_entry_surface_into_report_starts(self):
        js = (STATIC / "js/app.js").read_text()
        self.assertIn("entryParams.get('surface')", js)
        self.assertEqual(len(re.findall(r"entry_surface: sessionStorage", js)), 2)


if __name__ == "__main__":
    unittest.main()
