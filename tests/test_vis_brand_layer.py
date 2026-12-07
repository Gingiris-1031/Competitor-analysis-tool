import unittest
from pathlib import Path


class VisBrandLayerTest(unittest.TestCase):
    def test_every_page_loads_vis_layer_and_brand_fonts(self):
        pages = [p for p in Path("static").rglob("*.html") if "</head>" in p.read_text(encoding="utf-8")]
        self.assertGreater(len(pages), 60)
        for page in pages:
            text = page.read_text(encoding="utf-8")
            with self.subTest(page=str(page)):
                self.assertIn("/css/analook-vis.css", text)
                self.assertIn("Josefin+Slab", text)
                self.assertIn("lxgw-wenkai-webfont", text)
                self.assertNotIn("Instrument Serif", text)
                self.assertLess(text.index("/css/analook-vis.css"), text.index("</head>"))

    def test_homepage_has_no_internal_notices(self):
        for page in ("static/index.html", "static/zh/index.html"):
            text = Path(page).read_text(encoding="utf-8")
            self.assertNotIn('class="notice"', text)
            self.assertNotIn("研究通过现有工作台运行", text)


if __name__ == "__main__":
    unittest.main()
