import json
import re
import unittest
from pathlib import Path

STATIC = Path("static")


class HomepagePerformance(unittest.TestCase):
    def test_no_tailwind_play_cdn(self):
        css = STATIC / "css" / "tailwind.css"
        self.assertGreater(css.stat().st_size, 10_000)
        for page in STATIC.rglob("*.html"):
            text = page.read_text(encoding="utf-8")
            self.assertNotIn("cdn.tailwindcss.com", text, page)
            self.assertNotIn("tailwind.config", text, page)

    def test_english_homepage_has_no_chinese_font_or_text(self):
        text = (STATIC / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("lxgw-wenkai", text)
        self.assertIsNone(re.search(r"[\u4e00-\u9fff]", text))
        self.assertEqual(text.count("<h1"), 1)

    def test_video_is_click_to_load_with_video_object(self):
        for rel, lang in (("index.html", "en"), ("zh/index.html", "zh"),
                          ("compare/similarweb.html", "en"), ("alternatives/similarweb.html", "en")):
            text = (STATIC / rel).read_text(encoding="utf-8")
            self.assertNotIn("<video", text, rel)
            self.assertIn(f'data-src="/assets/video/anyrival-demo-{lang}.mp4"', text, rel)
            self.assertTrue((STATIC / "assets" / "video" / f"anyrival-demo-{lang}.mp4").exists())
            graphs = [json.loads(m) for m in re.findall(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', text, re.S)]
            nodes = [n for g in graphs for n in (g.get("@graph") or [g])]
            video = [n for n in nodes if n.get("@type") == "VideoObject"]
            self.assertEqual(len(video), 1, rel)
            self.assertEqual(video[0]["duration"], "PT49S")

    def test_software_application_offers_match_pricing(self):
        text = (STATIC / "index.html").read_text(encoding="utf-8")
        ld = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', text, re.S).group(1))
        app = next(n for n in ld["@graph"] if n["@type"] == "SoftwareApplication")
        self.assertEqual({o["name"]: o["price"] for o in app["offers"]}, {"Free": "0", "Pro": "29", "Team": "99"})

    def test_llms_txt_matches_catalog(self):
        text = (STATIC / "llms.txt").read_text(encoding="utf-8")
        self.assertIn("Similarweb alternative", text)
        self.assertIn("1,000 credits", text)
        self.assertNotIn("1,200", text)
        self.assertNotIn("$10–$300", text)
        self.assertNotIn("30 seconds", text)
        self.assertNotIn("(DataForSEO)", text)


class AffineStarCount(unittest.TestCase):
    def test_affine_tenure_stars_match_gingiris_com(self):
        import pathlib
        pat = re.compile(r"AFFiNE[^<\n]{0,40}(?:60,000|60K)")
        pages = list(pathlib.Path("static").rglob("*.html")) + [pathlib.Path("static/llms.txt")]
        hits = [str(p) for p in pages if pat.search(p.read_text(encoding="utf-8"))]
        self.assertEqual(hits, [])
        self.assertIn("0 to 33K GitHub stars", pathlib.Path("static/llms.txt").read_text(encoding="utf-8"))


class DemoVideoRoutes(unittest.TestCase):
    def test_video_ranges_and_static_poster_and_captions(self):
        from fastapi.testclient import TestClient
        import app

        client = TestClient(app.app)
        r = client.get("/assets/video/anyrival-demo-en.mp4", headers={"Range": "bytes=0-99"})
        self.assertEqual(r.status_code, 206)
        self.assertEqual(len(r.content), 100)
        self.assertEqual(client.get("/assets/video/anyrival-demo-en.jpg").status_code, 200)
        self.assertEqual(client.get("/assets/video/anyrival-demo-zh.jpg").status_code, 200)
        self.assertEqual(client.get("/assets/video/anyrival-demo-en.vtt").status_code, 200)
        self.assertEqual(client.get("/assets/video/Bad_Name.mp4").status_code, 404)


if __name__ == "__main__":
    unittest.main()
