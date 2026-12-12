import asyncio
import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

import app as app_module
from modules import email_brand, insforge_client, preview_reminder as pr

ENV = {"PREVIEW_REMINDER_SINCE": "2026-12-12T00:00:00Z", "EMAIL_POSTAL_ADDRESS": "1 Test Road, Singapore",
       "EMAIL_LINK_SECRET": "s3cret", "RESEND_API_KEY": "re_test"}
NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)


def view(**kw):
    v = {"status": "locked", "preview": True, "converted": None, "refunded": False, "lang": "en", "kind": "plan",
         "product": {"name": "Acme", "url": "https://acme.dev"},
         "competitors": [{"name": "Rival", "url": "https://rival.com"}],
         "card": {"verdict": "Rival wins on SEO; Acme cuts in on price."}, "unlock_credits": 235}
    v.update(kw)
    return v


def row(**kw):
    return {"id": "gp-1", "user_id": "u1", "created_at": "2026-12-13T11:00:00Z", "report": {"report_v2": view(**kw)}}


class Render(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, ENV)
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def test_english_email_has_one_button_sample_partner_and_unsubscribe(self):
        subject, html, text = pr.render("gp-1", view(), balance=15, unsubscribe_url="https://u/x")
        self.assertEqual("Acme vs Rival: your full plan", subject)
        self.assertIn("growth-plan.html?job=gp-1&amp;src=preview_reminder", html)
        self.assertEqual(1, html.count("Open the preview"))
        self.assertIn("job=gp-a349d6d2a7", html)
        self.assertIn("/partners.html", html)
        self.assertIn("Unlock just this report for $15", html)
        self.assertIn("1 Test Road, Singapore", html)
        self.assertNotIn("<img", html)
        self.assertIn("Unsubscribe: https://u/x", text)
        self.assertIn("Open the preview: https://www.anyrival.com/growth-plan.html?job=gp-1&src=preview_reminder", text)

    def test_chinese_email_with_enough_credits_and_no_ad_prefix(self):
        subject, html, _ = pr.render("gp-1", view(lang="zh"), balance=300, unsubscribe_url="https://u/x")
        self.assertEqual("Acme vs Rival：完整方案还差一步", subject)
        self.assertNotIn("(AD)", subject)
        self.assertIn("用 235 积分解锁", html)
        self.assertIn("/zh/growth-plan.html?job=gp-1", html)
        self.assertIn("/zh/partners.html", html)

    def test_long_subject_falls_back_and_sample_is_skipped_for_the_sample_pair(self):
        v = view(product={"name": "A Very Long Product Name Inc", "url": "https://lovable.dev"},
                 competitors=[{"name": "Bolt", "url": "https://bolt.new"}])
        subject, html, _ = pr.render("gp-1", v, balance=0, unsubscribe_url="https://u/x")
        self.assertEqual("Your Bolt growth plan", subject)
        self.assertNotIn("gp-a349d6d2a7", html)

    def test_names_are_escaped(self):
        _, html, _ = pr.render("gp-1", view(product={"name": "<b>x</b>", "url": "https://acme.dev"}),
                               balance=0, unsubscribe_url="https://u/x")
        self.assertNotIn("<b>x</b>", html)

    def test_token_round_trip(self):
        tok = pr.unsubscribe_token("u1")
        self.assertEqual("u1", pr.verify_token(tok))
        self.assertIsNone(pr.verify_token(tok[:-1] + ("0" if tok[-1] != "0" else "1")))
        self.assertIsNone(pr.verify_token("garbage"))


class Tick(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, ENV)
        self.env.start()
        self.cache = {}

        async def get(key):
            return self.cache.get(key)

        async def put(key, value, ttl):
            self.cache[key] = value
            return True

        async def claim(key, value, ttl):
            if key in self.cache:
                return False
            self.cache[key] = value
            return True

        self.patches = [
            patch.object(insforge_client, "get_internal_cache", side_effect=get),
            patch.object(insforge_client, "set_internal_cache", side_effect=put),
            patch.object(insforge_client, "claim_internal_cache", side_effect=claim),
            patch.object(insforge_client, "find_report_v2", AsyncMock(return_value=[])),
            patch.object(pr, "_user_email", AsyncMock(return_value="a@b.co")),
            patch("modules.credit_service.get_balance", AsyncMock(return_value={"credits_balance": 15})),
            patch("modules.posthog_track.track_server_event"),
        ]
        for p in self.patches:
            p.start()
        self.send = patch.object(email_brand, "send", AsyncMock(return_value="msg_1")).start()

    def tearDown(self):
        patch.stopall()
        self.env.stop()

    def run_tick(self, rows):
        with patch.object(insforge_client, "list_locked_previews", AsyncMock(return_value=rows)) as lst:
            n = asyncio.run(pr.tick(NOW))
        return n, lst

    def test_sends_once_with_one_click_headers_and_window(self):
        n, lst = self.run_tick([row()])
        self.assertEqual(1, n)
        kw = self.send.call_args.kwargs
        self.assertEqual("List-Unsubscribe=One-Click", kw["headers"]["List-Unsubscribe-Post"])
        self.assertIn("/api/email/unsubscribe?t=u1.", kw["headers"]["List-Unsubscribe"])
        self.assertEqual(email_brand.REPLY_TO, "iris.wei@gingiris.com")
        self.assertEqual(("2026-12-12T12:00:00Z", "2026-12-13T11:30:00Z"), lst.call_args.args)
        self.assertEqual(0, self.run_tick([row()])[0])  # same preview never again

    def test_one_per_user_per_week(self):
        self.run_tick([row()])
        r2 = row()
        r2["id"] = "gp-2"
        self.assertEqual(0, self.run_tick([r2])[0])

    def test_skips_unlocked_refunded_opted_out_and_owned(self):
        self.assertEqual(0, self.run_tick([row(converted=True), row(refunded=True), row(status="failed")])[0])
        self.cache["email_optout:u1"] = {"at": "x"}
        self.assertEqual(0, self.run_tick([row()])[0])
        self.cache.clear()
        full = {"report": {"report_v2": {**view(), "preview": False, "status": "completed"}}}
        with patch.object(insforge_client, "find_report_v2", AsyncMock(return_value=[full])):
            self.assertEqual(0, self.run_tick([row()])[0])
        self.send.assert_not_called()

    def test_off_without_address_or_start_date(self):
        with patch.dict(os.environ, {"EMAIL_POSTAL_ADDRESS": ""}):
            self.assertEqual(0, self.run_tick([row()])[0])
        with patch.dict(os.environ, {"PREVIEW_REMINDER_SINCE": ""}):
            self.assertEqual(0, self.run_tick([row()])[0])
        self.send.assert_not_called()

    def test_previews_before_launch_are_not_queried(self):
        with patch.dict(os.environ, {"PREVIEW_REMINDER_SINCE": "2026-12-13T11:10:00Z"}):
            _, lst = self.run_tick([])
        self.assertEqual("2026-12-13T11:10:00Z", lst.call_args.args[0])


class Unsubscribe(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, ENV)
        self.env.start()
        self.client = TestClient(app_module.app)

    def tearDown(self):
        self.env.stop()

    def test_get_only_confirms_and_post_opts_out(self):
        tok = pr.unsubscribe_token("u1")
        with patch.object(pr, "opt_out", AsyncMock(return_value=True)) as out, \
                patch("modules.posthog_track.track_server_event"):
            r = self.client.get(f"/api/email/unsubscribe?t={tok}")
            self.assertEqual(200, r.status_code)
            self.assertIn('method="post"', r.text)
            out.assert_not_called()
            self.assertEqual(200, self.client.post(f"/api/email/unsubscribe?t={tok}").status_code)
        self.assertEqual(["u1"], [c.args[0] for c in out.call_args_list])

    def test_bad_token_is_rejected(self):
        with patch.object(pr, "opt_out", AsyncMock()) as out:
            self.assertEqual(400, self.client.get("/api/email/unsubscribe?t=u1.bad").status_code)
        out.assert_not_called()


class SharedLook(unittest.TestCase):
    def test_other_emails_use_the_brand_page(self):
        from modules import autopilot_worker as w
        from modules.growth_audit_email import _copy
        for html in (_copy("Acme", "https://x", "en")[1], w._nocredit_html("Acme", 110, 40, "s", "en")):
            self.assertIn("A Gingiris product", html)
            self.assertIn('role="presentation"', html)
            self.assertNotIn("display:flex", html)


if __name__ == "__main__":
    unittest.main()
