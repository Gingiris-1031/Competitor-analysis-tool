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

    def test_tags_are_validated_and_added_as_utm_term(self):
        target = short_links.resolve("x-zh", tag="Notion-1212")
        parsed = urlparse(target)
        self.assertEqual(parsed.path, "/zh/")
        self.assertEqual(parse_qs(parsed.query)["utm_content"], ["account_zh"])
        self.assertEqual(parse_qs(parsed.query)["utm_term"], ["notion-1212"])

        for tag in ("Bad Tag!/x", "//evil.com"):
            with self.subTest(tag=tag):
                target = short_links.resolve("x-zh", tag=tag)
                parsed = urlparse(target)
                self.assertEqual(parsed.path, "/zh/")
                self.assertNotIn("utm_term", parse_qs(parsed.query))

    def test_report_overrides_stay_on_site_and_keep_link_utms(self):
        cases = (
            ("x-en", "QS-abc123", "notion-1212", "/growth-plan.html",
             {"job": ["qs-abc123"], "shared": ["1"], "utm_source": ["x"],
              "utm_medium": ["organic_post"], "utm_campaign": ["coldstart_w1"],
              "utm_content": ["account_en"], "utm_term": ["notion-1212"]}),
            ("x-zh", "gp-abc123", None, "/zh/growth-plan.html",
             {"job": ["gp-abc123"], "shared": ["1"], "lang": ["zh"],
              "utm_source": ["x"], "utm_medium": ["organic_post"],
              "utm_campaign": ["coldstart_w1"], "utm_content": ["account_zh"]}),
            ("x-en", "ga-abc123", None, "/growth-plan.html",
             {"job": ["ga-abc123"], "shared": ["1"], "utm_source": ["x"], "utm_medium": ["organic_post"],
              "utm_campaign": ["coldstart_w1"], "utm_content": ["account_en"]}),
        )
        for code, report, tag, path, expected in cases:
            with self.subTest(report=report):
                target = short_links.resolve(code, report=report, tag=tag)
                parsed = urlparse(target)
                self.assertTrue(target.startswith("/") and not target.startswith("//"))
                self.assertEqual((parsed.scheme, parsed.netloc, parsed.path), ("", "", path))
                self.assertEqual(parse_qs(parsed.query), expected)

    def test_invalid_report_is_ignored_and_unknown_code_stays_unresolved(self):
        for report in ("https://evil.com", "../x", "xx-abc123"):
            with self.subTest(report=report):
                target = short_links.resolve("x-en", report=report)
                self.assertEqual(target, short_links.LINKS["x-en"])
                self.assertTrue(target.startswith("/") and not target.startswith("//"))
        self.assertIsNone(short_links.resolve("unknown", report="qs-abc123", tag="source"))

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

    def test_route_passes_query_values_to_resolver(self):
        from fastapi.testclient import TestClient
        import app as app_module

        c = TestClient(app_module.app)
        cases = (
            ("/go/x-zh?u=notion-1212", "/zh/", "account_zh", "notion-1212"),
            ("/go/x-zh?u=Bad%20Tag%21%2Fx", "/zh/", "account_zh", None),
            ("/go/x-zh?u=%2F%2Fevil.com", "/zh/", "account_zh", None),
        )
        for url, path, content, term in cases:
            with self.subTest(url=url):
                response = c.get(url, follow_redirects=False)
                location = response.headers["location"]
                parsed = urlparse(location)
                query = parse_qs(parsed.query)
                self.assertEqual(response.status_code, 302)
                self.assertTrue(location.startswith("/") and not location.startswith("//"))
                self.assertEqual(parsed.path, path)
                self.assertEqual(query["utm_content"], [content])
                if term:
                    self.assertEqual(query["utm_term"], [term])
                else:
                    self.assertNotIn("utm_term", query)

    def test_route_redirects_to_shared_reports_and_keeps_utm_tags(self):
        from fastapi.testclient import TestClient
        import app as app_module

        c = TestClient(app_module.app)
        cases = (
            ("/go/x-en?r=qs-abc123&u=notion-1212", "/growth-plan.html",
             {"job": ["qs-abc123"], "shared": ["1"], "utm_source": ["x"],
              "utm_medium": ["organic_post"], "utm_campaign": ["coldstart_w1"],
              "utm_term": ["notion-1212"]}),
            ("/go/x-zh?r=gp-abc123", "/zh/growth-plan.html",
             {"job": ["gp-abc123"], "shared": ["1"], "lang": ["zh"],
              "utm_source": ["x"], "utm_medium": ["organic_post"],
              "utm_campaign": ["coldstart_w1"], "utm_content": ["account_zh"]}),
            ("/go/x-en?r=ga-abc123", "/growth-plan.html",
             {"job": ["ga-abc123"], "shared": ["1"], "utm_source": ["x"], "utm_medium": ["organic_post"],
              "utm_campaign": ["coldstart_w1"], "utm_content": ["account_en"]}),
        )
        for url, path, expected in cases:
            with self.subTest(url=url):
                response = c.get(url, follow_redirects=False)
                location = response.headers["location"]
                parsed = urlparse(location)
                self.assertEqual(response.status_code, 302)
                self.assertTrue(location.startswith("/") and not location.startswith("//"))
                self.assertEqual((parsed.scheme, parsed.netloc, parsed.path), ("", "", path))
                query = parse_qs(parsed.query)
                for key, values in expected.items():
                    self.assertEqual(query[key], values)

        for url in ("/go/x-en?r=https%3A%2F%2Fevil.com",
                    "/go/x-en?r=..%2Fx", "/go/x-en?r=xx-abc123"):
            with self.subTest(url=url):
                location = c.get(url, follow_redirects=False).headers["location"]
                self.assertTrue(location.startswith("/") and not location.startswith("//"))
                self.assertEqual(location, short_links.LINKS["x-en"])

        unknown = c.get("/go/unknown?r=qs-abc123&u=tag", follow_redirects=False)
        self.assertEqual(unknown.headers["location"], "/")


if __name__ == "__main__":
    unittest.main()
