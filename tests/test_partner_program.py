import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

import app as app_module
from modules import partner_program

GOOD = {"name": "Amu", "email": "amu@example.com", "website": "https://example.com",
        "audience": "2,000 SaaS founders", "plan": "Newsletter feature", "lang": "zh"}


class PartnerApplyTest(unittest.TestCase):
    def setUp(self):
        partner_program._RECENT.clear()
        self.client = TestClient(app_module.app)

    def test_valid_application_is_submitted(self):
        with patch.object(partner_program, "submit", AsyncMock(return_value=True)) as sub:
            r = self.client.post("/api/partners/apply", json=GOOD)
        self.assertEqual(200, r.status_code)
        self.assertEqual("zh", sub.call_args.args[0]["lang"])

    def test_missing_field_and_bad_email(self):
        r = self.client.post("/api/partners/apply", json={**GOOD, "plan": ""})
        self.assertEqual("MISSING_PLAN", r.json()["error"])
        r = self.client.post("/api/partners/apply", json={**GOOD, "email": "nope"})
        self.assertEqual("INVALID_EMAIL", r.json()["error"])

    def test_honeypot_is_silently_dropped(self):
        with patch.object(partner_program, "submit", AsyncMock(return_value=True)) as sub:
            r = self.client.post("/api/partners/apply", json={**GOOD, "company_url": "x"})
        self.assertEqual(200, r.status_code)
        sub.assert_not_called()

    def test_rate_limit(self):
        with patch.object(partner_program, "submit", AsyncMock(return_value=True)):
            codes = [self.client.post("/api/partners/apply", json=GOOD).status_code for _ in range(6)]
        self.assertEqual([200] * 5 + [429], codes)

    def test_unavailable_when_nothing_saved(self):
        with patch.object(partner_program, "submit", AsyncMock(return_value=False)):
            r = self.client.post("/api/partners/apply", json=GOOD)
        self.assertEqual(503, r.status_code)


class FirstTouchTimeTest(unittest.TestCase):
    def _post(self, ts):
        from unittest.mock import MagicMock
        sb = MagicMock()
        q = sb.table.return_value.update
        q.return_value.eq.return_value.is_.return_value.execute.return_value.data = [{}]
        with patch.object(app_module, "_extract_user", AsyncMock(return_value={"id": "u1"})), \
             patch("modules.supabase_client.get_supabase", return_value=sb):
            TestClient(app_module.app).post("/api/profile/attribution",
                                            json={"utm_source": "partner", "utm_campaign": "amu", "ts": ts})
        return q.call_args.args[0]["first_touch_at"]

    def test_keeps_browser_first_visit_time(self):
        self.assertTrue(self._post("2026-11-20T08:00:00.000Z").startswith("2026-11-20T08:00:00"))

    def test_rejects_bad_or_future_time(self):
        for ts in ("nope", "2099-01-01T00:00:00Z", None):
            self.assertFalse(self._post(ts).startswith(("2099", "nope")))
