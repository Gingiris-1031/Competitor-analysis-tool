import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
AUTH_JS = (ROOT / "static/js/auth.js").read_text(encoding="utf-8")


class PasswordlessAuthTests(unittest.TestCase):
    def test_email_login_uses_one_time_code(self):
        self.assertIn("signInWithOtp", AUTH_JS)
        self.assertIn("verifyOtp", AUTH_JS)
        self.assertIn("type: 'email'", AUTH_JS)

    def test_no_password_flows_left(self):
        self.assertNotIn("signInWithPassword", AUTH_JS)
        self.assertNotIn("auth.signUp(", AUTH_JS)
        self.assertNotIn('type="password"', AUTH_JS)

    def test_google_login_kept(self):
        self.assertIn("provider: 'google'", AUTH_JS)

    def test_handoff_opens_after_auth_module_initializes(self):
        code_email = AUTH_JS.index("let _codeEmail = '';")
        first_open_call = AUTH_JS.index("_openModal();")
        handoff_open = AUTH_JS.index("if (_handoffNoSession && !session?.user)")
        bind_events = AUTH_JS.index("_bindEvents();")

        self.assertLess(code_email, first_open_call)
        self.assertLess(code_email, handoff_open)
        self.assertGreater(handoff_open, bind_events)

    def test_workspace_pages_use_shared_modal(self):
        for page in ("static/workspace.html", "static/zh/workspace.html"):
            html = (ROOT / page).read_text(encoding="utf-8")
            self.assertNotIn('id="auth-modal"', html, page)
            self.assertNotIn('type="password"', html, page)

    def test_email_templates_show_code(self):
        tpl = ROOT / "docs/email-templates/supabase-auth"
        for name in ("magic_link.html", "confirm_signup.html"):
            html = (tpl / name).read_text(encoding="utf-8")
            self.assertIn("{{ .Token }}", html, name)
            # Link scanners would redeem the token behind the code before the user types it.
            self.assertNotIn("{{ .ConfirmationURL }}", html, name)


if __name__ == "__main__":
    unittest.main()
