import unittest
from urllib.parse import parse_qs, urlparse

from modules import short_links


class ShortLinksTest(unittest.TestCase):
    def test_every_code_is_valid_and_points_at_this_site_with_full_utm(self):
        for code, target in short_links.LINKS.items():
            with self.subTest(code=code):
                self.assertRegex(code, r"^[a-z0-9-]{1,40}$")
                self.assertEqual(short_links.resolve(code), target)
                u = urlparse(target)
                self.assertEqual((u.scheme, u.netloc), ("", ""))
                q = parse_qs(u.query)
                for key in ("utm_source", "utm_medium", "utm_campaign"):
                    self.assertRegex(q[key][0], r"^[a-z0-9_]+$")
                self.assertRegex(q["utm_campaign"][0], r"^coldstart_w[1-4]$")

    def test_unknown_or_malformed_codes_do_not_resolve(self):
        for code in ("", "nope", "HN", "../x", "a" * 41, "hn?x=1"):
            self.assertIsNone(short_links.resolve(code))

    def test_route_redirects_known_codes_and_sends_unknown_ones_home(self):
        from fastapi.testclient import TestClient
        import app as app_module

        c = TestClient(app_module.app)
        r = c.get("/go/hn", follow_redirects=False)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r.headers["location"], short_links.LINKS["hn"])
        self.assertEqual(r.headers["x-robots-tag"], "noindex")
        r = c.get("/go/HN", follow_redirects=False)
        self.assertEqual(r.headers["location"], short_links.LINKS["hn"])
        r = c.get("/go/unknown", follow_redirects=False)
        self.assertEqual((r.status_code, r.headers["location"]), (302, "/"))


if __name__ == "__main__":
    unittest.main()
