import re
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
                zh = page.parts[1] == "zh" or 'lang="zh' in text[:300]
                if zh:
                    self.assertTrue("lxgw-wenkai-webfont" in text or '<style id="wenkai-faces">' in text)
                if '<style id="wenkai-faces">' in text:
                    for font in re.findall(r"/fonts/wenkai/([a-z0-9-]+\.woff2)", text):
                        self.assertTrue((Path("static/fonts/wenkai") / font).exists(), font)
                if "lxgw-wenkai-webfont" in text and not zh:
                    self.assertIn('media="print"', text)
                self.assertNotIn("Instrument Serif", text)
                self.assertLess(text.index("/css/analook-vis.css"), text.index("</head>"))

    def test_homepage_has_no_internal_notices(self):
        for page in ("static/index.html", "static/zh/index.html"):
            text = Path(page).read_text(encoding="utf-8")
            self.assertNotIn('class="notice"', text)
            self.assertNotIn("研究通过现有工作台运行", text)


if __name__ == "__main__":
    unittest.main()
