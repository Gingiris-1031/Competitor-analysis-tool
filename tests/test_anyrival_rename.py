import json
import pathlib
import re
import subprocess
import unittest
from html.parser import HTMLParser

from fastapi.testclient import TestClient

ROOT = pathlib.Path(__file__).resolve().parents[1]


class _Visible(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        a = dict(attrs)
        for key in ("alt", "title", "aria-label", "placeholder"):
            if a.get(key):
                self.parts.append(a[key])
        if tag == "meta" and a.get("content") and (a.get("name") or a.get("property") or "").startswith(("description", "og:", "twitter:")):
            self.parts.append(a["content"])

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def visible_text(html):
    parser = _Visible()
    parser.feed(html)
    return " ".join(parser.parts)


class OldDomainRedirect(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import app
        cls.client = TestClient(app.app)

    def get(self, method, url, host):
        return self.client.request(method, url, headers={"host": host}, follow_redirects=False)

    def test_old_and_apex_pages_move_to_same_path_once(self):
        for host in ("analook.com", "www.analook.com", "anyrival.com"):
            for method in ("GET", "HEAD"):
                r = self.get(method, "/compare/similarweb.html?utm_source=x&b=2", host)
                self.assertEqual(r.status_code, 301, (host, method))
                self.assertEqual(r.headers["location"], "https://www.anyrival.com/compare/similarweb.html?utm_source=x&b=2")
        self.assertEqual(self.get("GET", "/zh/", "www.analook.com").headers["location"], "https://www.anyrival.com/zh/")

    def test_new_domain_serves_pages(self):
        self.assertEqual(self.get("GET", "/", "www.anyrival.com").status_code, 200)

    def test_old_domain_keeps_api_mcp_and_auth_callback(self):
        self.assertNotEqual(self.get("GET", "/api/health", "www.analook.com").status_code, 301)
        self.assertNotEqual(self.get("POST", "/api/stripe/webhook", "www.analook.com").status_code, 301)
        for method in ("GET", "POST"):
            self.assertNotEqual(self.get(method, "/mcp", "www.analook.com").status_code, 301, method)
        mcp_source = (ROOT / "modules/mcp_app.py").read_text(encoding="utf-8")
        for origin in ("https://www.analook.com", "https://analook.com", "https://www.anyrival.com", "https://anyrival.com"):
            self.assertIn(f'"{origin}"', mcp_source)
        self.assertNotEqual(self.get("GET", "/?code=abc", "www.analook.com").status_code, 301)


class VisibleBrand(unittest.TestCase):
    def test_pages_only_mention_analook_as_former_name(self):
        hits = []
        for p in list((ROOT / "static").rglob("*.html")) + [ROOT / "static/llms.txt"]:
            text = visible_text(p.read_text(encoding="utf-8")) if p.suffix == ".html" else p.read_text(encoding="utf-8")
            text = re.sub(r"formerly Analook|原 Analook|t\.me/analookgroup|io\.github\.Gingiris-1031/analook|(?:auth|mail)\.analook\.com", "", text)
            if re.search(r"analook", text, re.I):
                hits.append(str(p.relative_to(ROOT)))
        self.assertEqual(hits, [])

    def test_former_name_is_disclosed(self):
        self.assertIn("AnyRival (formerly Analook", (ROOT / "static/llms.txt").read_text(encoding="utf-8").split("\n\n")[1])
        self.assertIn("AnyRival (formerly Analook)", (ROOT / "static/index.html").read_text(encoding="utf-8"))
        self.assertIn("AnyRival（原 Analook）", (ROOT / "static/zh/index.html").read_text(encoding="utf-8"))
        self.assertIn("AnyRival (formerly Analook)", (ROOT / "static/contact.html").read_text(encoding="utf-8"))

    def test_structured_data_names_the_old_brand(self):
        text = (ROOT / "static/index.html").read_text(encoding="utf-8")
        types = {}
        for block in re.findall(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', text, re.S):
            data = json.loads(block)
            for node in data.get("@graph", [data]) if isinstance(data, dict) else data:
                types[node.get("@type")] = node
        for t in ("Organization", "SoftwareApplication"):
            self.assertEqual(types[t]["name"], "AnyRival")
            self.assertEqual(types[t]["alternateName"], "Analook")
        self.assertIn("<title>AnyRival — Similarweb Alternative for Competitor Research</title>", text)

    def test_compatibility_identifiers_stay(self):
        server = json.loads((ROOT / "server.json").read_text())
        self.assertEqual(server["name"], "io.github.Gingiris-1031/analook")
        self.assertEqual(server["websiteUrl"], "https://www.anyrival.com")
        self.assertIn("auth.analook.com", (ROOT / "static/js/auth.js").read_text(encoding="utf-8"))
        self.assertIn("mail.analook.com", (ROOT / "modules/growth_audit_email.py").read_text(encoding="utf-8"))
        self.assertIn('"Iris from AnyRival <', (ROOT / "modules/autopilot_worker.py").read_text(encoding="utf-8"))
        self.assertIn("https://www.anyrival.com/?payment=success", (ROOT / "modules/clink_payment.py").read_text(encoding="utf-8"))


class SignInHandoff(unittest.TestCase):
    KEY = "sb-miscpkgclgixmqjftscl-auth-token"

    def run_handoff(self, hostname, search="", hash_="", store=None):
        page = (ROOT / "static/auth-handoff.html").read_text(encoding="utf-8")
        script = re.search(r"<script>(.*?)</script>", page, re.S).group(1)
        harness = (
            "const store=" + json.dumps(store or {}) + ",sess={};"
            "const localStorage={getItem:k=>store[k]??null,setItem:(k,v)=>{store[k]=v}};"
            "const sessionStorage={setItem:(k,v)=>{sess[k]=v}};"
            "const history={replaceState(){}};"
            "const location={hostname:" + json.dumps(hostname) + ",pathname:'/auth-handoff.html',search:" + json.dumps(search)
            + ",hash:" + json.dumps(hash_) + ",replace(v){this.to=v}};" + script
            + ";console.log(JSON.stringify({to:location.to,store,sess}))"
        )
        return json.loads(subprocess.check_output(["node", "-e", harness], text=True))

    def test_old_domain_serves_handoff_page_without_analytics(self):
        import app
        r = TestClient(app.app).get("/auth-handoff.html", headers={"host": "www.analook.com"}, follow_redirects=False)
        self.assertEqual(r.status_code, 200)
        self.assertIn("noindex", r.text)
        for tracker in ("gtag", "googletagmanager", "posthog", "analytics.js"):
            self.assertNotIn(tracker, r.text)

    def test_session_round_trip_lands_on_next_without_fragment(self):
        saved = json.dumps({"access_token": "A", "refresh_token": "R", "user": {"email": "é@x.com"}})
        out = self.run_handoff("www.analook.com", "?next=%2Fworkspace.html%3Fx%3D1", store={self.KEY: saved})
        self.assertTrue(out["to"].startswith("https://www.anyrival.com/auth-handoff.html#analook_handoff="), out["to"])
        back = self.run_handoff("www.anyrival.com", hash_="#" + out["to"].split("#", 1)[1])
        self.assertEqual(back["to"], "/workspace.html?x=1")
        self.assertEqual(back["store"][self.KEY], saved)
        self.assertEqual(back["store"]["analook_handoff_checked"], "1")
        self.assertEqual(back["sess"], {})

    def test_no_session_opens_sign_in_and_rejects_external_next(self):
        for nxt in ("%2F%2Fevil.example", "https%3A%2F%2Fevil.example"):
            out = self.run_handoff("analook.com", "?next=" + nxt)
            self.assertEqual(out["to"], "https://www.anyrival.com/auth-handoff.html#analook_handoff=none&next=%2F")
        back = self.run_handoff("www.anyrival.com", hash_="#analook_handoff=none&next=%2F%2Fevil.example")
        self.assertEqual(back["to"], "/")
        self.assertNotIn(self.KEY, back["store"])
        self.assertEqual(back["sess"], {"analook_open_signin": "1"})

    def test_auth_bounces_once_before_sign_in(self):
        auth = (ROOT / "static/js/auth.js").read_text(encoding="utf-8")
        self.assertIn("https://www.analook.com/auth-handoff.html?next=", auth)
        self.assertIn("if (_tryHandoff()) return;", auth)
        self.assertIn("localStorage.setItem(_HANDOFF_KEY, '1');", auth)
        self.assertNotIn("analook_handoff=", auth)

if __name__ == "__main__":
    unittest.main()
