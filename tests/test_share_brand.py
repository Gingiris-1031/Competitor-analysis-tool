import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class SharePageBrandTests(unittest.TestCase):
    def test_audit_share_uses_gingiris_palette_and_contacts(self):
        html = (ROOT / "static/share-audit.html").read_text(encoding="utf-8")
        for old in ("#FB923C", "#0D0D0F", "t.me/analookgroup", "AFFiNE"):
            self.assertNotIn(old, html)
        self.assertIn("--green:#C0D696", html)
        self.assertIn("15290810236", html)

    def test_audit_share_chrome_has_chinese_copy(self):
        html = (ROOT / "static/share-audit.html").read_text(encoding="utf-8")
        self.assertIn("function applyChrome()", html)
        self.assertIn('"tab_exec": "\\ud83d\\udccb \\u6267\\u884c\\u6458\\u8981"', html)
        self.assertNotIn("/api/audit/qa", html)

    def test_auth_email_templates_are_bilingual(self):
        for path in (ROOT / "docs/email-templates/supabase-auth").glob("*.html"):
            body = path.read_text(encoding="utf-8")
            code_only = path.name in {"magic_link.html", "confirm_signup.html"}
            self.assertEqual(0 if code_only else 2, body.count("{{ .ConfirmationURL }}"), path.name)
            self.assertIn("#C0D696", body)
            self.assertIn("A Gingiris product", body)


if __name__ == "__main__":
    unittest.main()
