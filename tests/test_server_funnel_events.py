import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

from modules import clink_payment, posthog_track


class TrackServerEventTests(unittest.TestCase):
    def setUp(self):
        posthog_track._sent_ids.clear()
        self.client = MagicMock(api_key="phc_test")
        self.p = patch.object(posthog_track, "_posthog", self.client)
        self.p.start()

    def tearDown(self):
        self.p.stop()

    def test_joins_browser_identity_and_dedupes(self):
        self.assertTrue(posthog_track.track_server_event(
            "u1", "purchase_completed", {"plan": "pro"}, event_id="purchase:x", email="a@b.com"))
        self.assertFalse(posthog_track.track_server_event(
            "u1", "purchase_completed", {"plan": "pro"}, event_id="purchase:x", email="a@b.com"))
        kw = self.client.capture.call_args.kwargs
        self.assertEqual("user:u1", kw["distinct_id"])
        self.assertEqual("server", kw["properties"]["source"])
        self.assertIn("uuid", kw)
        self.assertEqual(1, self.client.capture.call_count)

    def test_internal_and_test_accounts_skipped(self):
        with patch.dict(os.environ, {"ANALYTICS_EXCLUDE_EMAILS": "qa@x.com"}):
            self.assertFalse(posthog_track.track_server_event("u2", "signup_completed", email="iris.wei+t@gingiris.com"))
            self.assertFalse(posthog_track.track_server_event("u3", "signup_completed", email="QA@x.com"))
        self.client.capture.assert_not_called()

    def test_noop_without_key(self):
        self.client.api_key = ""
        self.assertFalse(posthog_track.track_server_event("u1", "x", email="a@b.com"))


class ClinkPurchaseTests(unittest.IsolatedAsyncioTestCase):
    async def test_purchase_tracked_once_per_granted_payment(self):
        order = {"status": "SUCCEEDED", "metadata": {"user_id": "u1", "product_key": "topup_10"},
                 "sessionId": "s1", "customerEmail": "buyer@x.com"}
        with patch.object(clink_payment, "_grant_credits", AsyncMock(side_effect=[True, False])), \
             patch("modules.posthog_track.track_server_event") as track:
            await clink_payment._handle_order_event(order)
            await clink_payment._handle_session_event({**order, "status": "COMPLETE"})
        track.assert_called_once()
        args, kw = track.call_args
        self.assertEqual(("u1", "purchase_completed"), args[:2])
        self.assertEqual({"plan": "topup_10", "kind": "one_time", "revenue": 10, "currency": "USD",
                          "provider": "clink"}, args[2])
        self.assertEqual("purchase:clink:checkout:s1", kw["event_id"])


class SignupTests(unittest.TestCase):
    def test_signup_only_for_new_accounts(self):
        import app
        now = datetime.now(timezone.utc)
        with patch("modules.posthog_track.track_server_event") as track:
            app._track_signup("u1", "n@x.com", (now - timedelta(hours=2)).isoformat())
            app._track_signup("u2", "o@x.com", (now - timedelta(days=3)).isoformat())
            app._track_signup("u3", "o@x.com", None)
        track.assert_called_once()
        self.assertEqual("signup:u1", track.call_args.kwargs["event_id"])


if __name__ == "__main__":
    unittest.main()
