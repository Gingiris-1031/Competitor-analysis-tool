import os
import unittest
from datetime import datetime, timezone
from unittest import mock

from modules import widget_stats

NOW = datetime(2026, 12, 12, 4, 0, tzinfo=timezone.utc)  # 12:00 Beijing
USERS = [
    {"id": "a", "email": "a@example.com", "created_at": "2026-12-11T17:00:00Z"},  # 01:00 Beijing today
    {"id": "b", "email": "b@example.com", "created_at": "2026-12-11T15:00:00Z"},  # yesterday in Beijing
    {"id": "c", "email": "c@example.com", "created_at": "2026-10-01T00:00:00Z"},
    {"id": "d", "email": "d@example.com", "created_at": "2026-09-01T00:00:00Z"},
    {"id": "iris", "email": "iris103195@gmail.com", "created_at": "2026-12-12T01:00:00Z"},
    {"id": "team", "email": "someone@gingiris.com", "created_at": "2026-12-12T01:00:00Z"},
]
PURCHASES = [
    {"legacy_user_id": "a", "created_at": "2026-12-12T02:00:00+00:00"},
    {"legacy_user_id": "a", "created_at": "2026-12-12T03:00:00+00:00"},
    {"legacy_user_id": "c", "created_at": "2026-11-01T00:00:00+00:00"},
    {"legacy_user_id": "iris", "created_at": "2026-12-12T03:30:00+00:00"},
]


class SummarizeTest(unittest.TestCase):
    def test_counts_external_accounts_and_paying_users(self):
        s = widget_stats.summarize(USERS, {"d": "growth_audit", "b": "free"}, PURCHASES, now=NOW)
        self.assertEqual(s["signups"], 4)
        self.assertEqual(s["signups_today"], 1)
        self.assertEqual(s["signups_7d"], 2)
        self.assertEqual(s["paid_users"], 3)  # a and c bought, d bought before the ledger existed
        self.assertEqual(s["paid_today"], 1)
        self.assertEqual(s["paid_7d"], 1)
        self.assertEqual(s["last_paid_at"], "2026-12-12T03:00:00+00:00")

    def test_no_purchases(self):
        s = widget_stats.summarize(USERS[:1], {}, [], now=NOW)
        self.assertEqual((s["paid_users"], s["last_paid_at"]), (0, None))


class EndpointTest(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient
        import app as app_module

        self.app = app_module
        app_module._widget_stats_cache.clear()
        self.client = TestClient(app_module.app)

    def test_needs_its_own_token(self):
        with mock.patch.dict(os.environ, {"STATS_WIDGET_TOKEN": ""}):
            self.assertEqual(self.client.get("/api/admin/widget-stats").status_code, 503)
        with mock.patch.dict(os.environ, {"STATS_WIDGET_TOKEN": "w", "AUTOPILOT_TICK_TOKEN": "admin"}):
            for h in ({}, {"Authorization": "Bearer admin"}, {"X-Autopilot-Tick-Token": "admin"}):
                self.assertEqual(self.client.get("/api/admin/widget-stats", headers=h).status_code, 403)

    def test_returns_counts_only(self):
        sb = mock.MagicMock()
        sb.table.return_value.select.return_value.neq.return_value.execute.return_value.data = [
            {"id": "d", "plan_type": "pro"}]
        with mock.patch.dict(os.environ, {"STATS_WIDGET_TOKEN": "w"}), \
                mock.patch("modules.supabase_client.get_supabase", return_value=sb), \
                mock.patch("modules.insforge_client.list_credit_events", mock.AsyncMock(return_value=PURCHASES)), \
                mock.patch.object(self.app, "_list_auth_users", mock.AsyncMock(return_value=USERS)):
            r = self.client.get("/api/admin/widget-stats", headers={"Authorization": "Bearer w"})
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual((body["signups"], body["paid_users"]), (4, 3))
        self.assertNotIn("@", r.text)

    def test_unavailable_source_is_an_error_not_zero(self):
        with mock.patch.dict(os.environ, {"STATS_WIDGET_TOKEN": "w"}), \
                mock.patch("modules.supabase_client.get_supabase", return_value=mock.MagicMock()), \
                mock.patch("modules.insforge_client.list_credit_events", mock.AsyncMock(return_value=None)):
            r = self.client.get("/api/admin/widget-stats", headers={"Authorization": "Bearer w"})
        self.assertEqual(r.status_code, 503)


if __name__ == "__main__":
    unittest.main()
