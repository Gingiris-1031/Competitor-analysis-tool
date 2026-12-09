import asyncio
import re
import unittest
from pathlib import Path
from unittest.mock import patch

from modules import autopilot_worker as w

ROOT = Path(__file__).resolve().parents[1]
DIFF = {
    "resolved": [{"title": "Pricing page <script>", "severity": "high"}],
    "new": [{"title": "No changelog", "severity": "medium"}],
    "persistent": [],
    "progress_score": 1,
}


class AutopilotDigestLanguage(unittest.TestCase):
    def render(self, lang):
        return w._digest_html(product_name="Acme <b>", target_url="https://acme.dev", summary_md="ok",
                              diff=DIFF, sub_id="sub-1", audit_share_url="https://www.analook.com/share/audit/j", lang=lang)

    def test_english_digest(self):
        out = self.render("en")
        self.assertIn("Weekly Autopilot", out)
        self.assertIn("View full report", out)
        self.assertIn("/autopilot.html?unsub=sub-1", out)
        self.assertNotIn("每周", out)

    def test_chinese_digest(self):
        out = self.render("zh")
        for s in ("每周增长巡检", "本周小结", "查看完整报告", "本期已解决", "没有遗留问题", "/zh/autopilot.html?unsub=sub-1"):
            self.assertIn(s, out)
        self.assertNotIn("Weekly Autopilot", out)

    def test_escapes_user_text(self):
        out = self.render("zh")
        self.assertNotIn("Acme <b>", out)
        self.assertNotIn("<script>", out)

    def test_subject_copy(self):
        self.assertEqual(w._copy("zh")["subject"].format(mark="✓", product="Acme", resolved=1, new=2),
                         "✓ Acme 周报：已解决 1 个，新增 2 个")
        self.assertIn("weekly", w._copy("en")["subject"])

    def test_sub_lang_prefers_stored_value(self):
        self.assertEqual(w._sub_lang({"lang": "zh"}), "zh")
        self.assertEqual(w._sub_lang({"lang": "en"}), "en")
        with patch.object(w.ap, "_sb", return_value=None):
            self.assertEqual(w._sub_lang({"user_id": "u"}), "en")

    def test_fallback_summary_is_chinese(self):
        async def none(*a, **k):
            return None
        with patch.object(w, "_try_openrouter", none), patch.object(w, "_try_deepseek", none):
            text = asyncio.run(w._weekly_summary_prose("Acme", DIFF, "https://acme.dev", "zh"))
        self.assertIn("已解决 1 个", text)


class AccountPages(unittest.TestCase):
    def test_account_pages_are_bilingual_and_branded(self):
        en = (ROOT / "static/account.html").read_text()
        zh = (ROOT / "static/zh/account.html").read_text()
        self.assertIn('lang="en"', en)
        self.assertIn('lang="zh-CN"', zh)
        for page, lang_link in ((en, 'href="/zh/account.html"'), (zh, 'href="/account.html"')):
            self.assertIn("ac-header", page)
            self.assertIn(lang_link, page)
            self.assertIn("noindex", page)
            self.assertIn("/js/account.js", page)
        self.assertIn("积分明细", zh)
        self.assertIn("Credit history", en)

    def test_auth_menu_links_to_account(self):
        js = (ROOT / "static/js/auth.js").read_text()
        self.assertIn("/account.html", js)
        self.assertIn("账户与积分", js)

    def test_autopilot_pages_send_language(self):
        self.assertIn("lang: 'en'", (ROOT / "static/autopilot.html").read_text())
        self.assertIn("lang: 'zh'", (ROOT / "static/zh/autopilot.html").read_text())

    def test_pricing_links_back_in_same_language(self):
        zh = (ROOT / "static/zh/pricing.html").read_text()
        self.assertTrue(re.search(r"/zh/workspace\.html\?payment=success", zh))


if __name__ == "__main__":
    unittest.main()
