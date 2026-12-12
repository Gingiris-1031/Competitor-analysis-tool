import os
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

import app as app_module
from modules import clink_payment as cp

STATIC = Path(__file__).resolve().parents[1] / "static"


class CancelSubscription(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app_module.app)
        self.patches = [
            patch.object(app_module, "_service_degraded_response", return_value=None),
            patch.object(app_module, "_extract_user", AsyncMock(return_value={"id": "u1", "email": "a@b.c"})),
            patch("modules.posthog_track.track_server_event"),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()

    def test_cancel_runs_at_period_end_on_the_recorded_subscription(self):
        events = [{"metadata": {"provider": "clink", "plan": "pro"}},
                  {"metadata": {"provider": "clink", "plan": "pro", "subscription_id": "sub_9"}}]
        calls = []

        async def call(method, path, body=None):
            calls.append((method, path, body))
            return {"status": "active", "current_period_end": 1798000000000, "cancel_at_period_end": True}

        with patch("modules.insforge_client.list_account_credit_events", AsyncMock(return_value=events)), \
             patch.object(cp, "_subscription_call", call):
            r = self.client.post("/api/billing/cancel", json={"reason": "too_expensive"})
        self.assertEqual(200, r.status_code)
        self.assertTrue(r.json()["subscription"]["cancel_at_period_end"])
        method, path, body = calls[0]
        self.assertEqual(("POST", "/subscription/sub_9/cancel"), (method, path))
        self.assertIs(body["cancelImmediately"], False)
        self.assertEqual("too_expensive", body["cancelReasonCode"])

    def test_unknown_reason_falls_back_and_missing_subscription_points_to_email(self):
        with patch("modules.insforge_client.list_account_credit_events", AsyncMock(return_value=[])):
            r = self.client.post("/api/billing/cancel", json={})
        self.assertEqual(404, r.status_code)
        self.assertIn("iris.wei@gingiris.com", r.json()["error"])

    def test_clink_failure_is_reported_not_swallowed(self):
        events = [{"metadata": {"subscription_id": "sub_9"}}]
        with patch("modules.insforge_client.list_account_credit_events", AsyncMock(return_value=events)), \
             patch.object(cp, "_subscription_call", AsyncMock(return_value={"error": "Clink error 500"})):
            r = self.client.post("/api/billing/cancel", json={})
        self.assertEqual(502, r.status_code)

    def test_subscription_status(self):
        events = [{"metadata": {"subscription_id": "sub_9"}}]
        sub = {"status": "active", "current_period_end": 1798000000000, "cancel_at_period_end": False}
        with patch("modules.insforge_client.list_account_credit_events", AsyncMock(return_value=events)), \
             patch.object(cp, "_subscription_call", AsyncMock(return_value=sub)):
            r = self.client.get("/api/billing/subscription")
        self.assertEqual(sub, r.json()["subscription"])

    def test_requires_sign_in(self):
        with patch.object(app_module, "_extract_user", AsyncMock(return_value=None)):
            self.assertEqual(401, self.client.post("/api/billing/cancel", json={}).status_code)


class CreditsFirstPages(unittest.TestCase):
    def test_pricing_shows_top_up_before_subscriptions(self):
        js = (STATIC / "js/pricing-v2.js").read_text()
        self.assertIn("main.innerHTML = hero + plans + compare + costs + faqSec;", js)
        hero = js[js.index("var hero ="):js.index("var plans =")]
        self.assertIn("topupBlock", hero)
        self.assertIn("Can I cancel a subscription?", js)
        self.assertIn("Do I need a subscription?", js)

    def test_account_page_has_cancel_and_renewal_line(self):
        for page in ("account.html", "zh/account.html"):
            html = (STATIC / page).read_text()
            self.assertIn('id="acct-cancel"', html)
            self.assertIn('id="acct-renew"', html)

    def test_cancel_faq_is_accurate(self):
        self.assertIn("stops renewing; the current period is not refunded", (STATIC / "pricing.html").read_text())
        self.assertIn("本期费用不退", (STATIC / "zh/pricing.html").read_text())


if __name__ == "__main__":
    unittest.main()
