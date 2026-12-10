"""Fast, network-free checks for provider monitoring and report fallbacks."""
import unittest
from unittest.mock import AsyncMock, patch

from modules import provider_alerts


class ProviderAlertsTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        provider_alerts._MEMORY_STATE.clear()

    async def test_critical_alert_is_sent_once_then_deduplicated(self):
        report = {
            "providers": [
                {"provider": "DataForSEO", "status": "exhausted", "note": "balance below zero"},
                {"provider": "GitHub PAT", "status": "missing", "note": "Env var not set"},
            ],
            "summary": {},
        }
        with patch("modules.api_balances.check_all", AsyncMock(return_value=report)), \
             patch("modules.provider_alerts._store", return_value=None), \
             patch("modules.provider_alerts._send_email", AsyncMock(return_value=True)) as send:
            first = await provider_alerts.check_and_alert(force=True)
            second = await provider_alerts.check_and_alert(force=True)

        self.assertTrue(first["email_sent"])
        self.assertEqual(["DataForSEO"], [x["provider"] for x in first["alert_candidates"]])
        self.assertFalse(second["email_sent"])
        self.assertEqual([], second["alert_candidates"])
        self.assertEqual(1, send.await_count)

    async def test_dry_run_never_sends_or_persists(self):
        report = {"providers": [{"provider": "DataForSEO", "status": "exhausted", "note": "balance below zero"}], "summary": {}}
        with patch("modules.api_balances.check_all", AsyncMock(return_value=report)), \
             patch("modules.provider_alerts._store", return_value=None), \
             patch("modules.provider_alerts._send_email", AsyncMock(return_value=True)) as send:
            result = await provider_alerts.check_and_alert(force=True, dry_run=True)

        self.assertEqual("DataForSEO", result["alert_candidates"][0]["provider"])
        send.assert_not_awaited()
        self.assertEqual({}, provider_alerts._MEMORY_STATE)


class AisaBalanceTest(unittest.IsolatedAsyncioTestCase):
    async def check(self, body):
        import httpx
        from modules import api_balances
        client = httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, json=body)))
        with patch.dict("os.environ", {"AISA_API_KEY": "k", "AISA_LOW_BALANCE_USD": ""}):
            return await api_balances._aisa(client)

    async def test_below_ten_dollars_is_low_and_alerted(self):
        result = await self.check({"available_balance_micros_usd": 9_500_000, "api_key": {"unlimited": True}})
        self.assertEqual(("low", 9.5), (result["status"], result["balance_usd"]))
        self.assertIn("AIsa", provider_alerts._ALERTED_PROVIDERS)

    async def test_key_limit_caps_the_wallet(self):
        result = await self.check({"available_balance_micros_usd": 387_000_000,
                                   "api_key": {"unlimited": False, "remaining_micros_usd": 0}})
        self.assertEqual("exhausted", result["status"])
        ok = await self.check({"available_balance_micros_usd": 387_420_000, "api_key": {"unlimited": True}})
        self.assertEqual(("ok", 387.42), (ok["status"], ok["balance_usd"]))


class OpenRouterBalanceTest(unittest.IsolatedAsyncioTestCase):
    async def test_unlimited_key_reports_account_credits(self):
        import httpx
        from modules import api_balances

        def reply(req):
            if req.url.path.endswith("/credits"):
                return httpx.Response(200, json={"data": {"total_credits": 60, "total_usage": 39.79}})
            return httpx.Response(200, json={"data": {"usage": 14.2, "limit": None}})

        client = httpx.AsyncClient(transport=httpx.MockTransport(reply))
        with patch.dict("os.environ", {"OPENROUTER_API_KEY": "k"}):
            result = await api_balances._openrouter(client)
        self.assertEqual(20.21, result["balance_usd"])


if __name__ == "__main__":
    unittest.main()
