import asyncio
import os
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from modules import autopilot_worker as w
from modules.report_v2 import service as report_v2

SUB = {"id": "sub-1", "user_id": "u-1", "target_url": "https://acme.dev", "product_name": "Acme",
       "frequency": "weekly", "lang": "en"}


@patch.dict(os.environ, {"ANALOOK_CREDIT_PRICING": "v2"})
class AutopilotBilling(unittest.TestCase):
    def test_short_balance_skips_without_counting_a_failure(self):
        charge = AsyncMock(return_value={"ok": False, "error": "INSUFFICIENT_CREDITS"})
        with patch("modules.credit_service.charge", charge), \
                patch.object(report_v2, "start") as start, \
                patch.object(w, "_notify_no_credits", AsyncMock(return_value=True)) as notify, \
                patch.object(w.ap, "claim", return_value=True), \
                patch.object(w.ap, "reschedule") as reschedule:
            out = asyncio.run(w.run_one(dict(SUB)))
        self.assertTrue(out["skipped"])
        self.assertTrue(out["email_sent"])
        start.assert_not_called()
        reschedule.assert_called_once_with("sub-1", "weekly", ok=True)
        self.assertEqual(charge.call_args.args[1], 110)
        self.assertEqual(charge.call_args.kwargs["reason"], w.AUTOPILOT_DEBIT)
        self.assertEqual(notify.call_args.args[2], 110)

    def test_check_claimed_elsewhere_or_paused_is_not_charged(self):
        charge = AsyncMock()
        with patch("modules.credit_service.charge", charge), patch.object(w.ap, "claim", return_value=False):
            out = asyncio.run(w.run_one(dict(SUB)))
        self.assertTrue(out["skipped"])
        charge.assert_not_called()

    def test_claim_is_conditional_on_active_and_unchanged_schedule(self):
        sb = MagicMock()
        q = sb.table.return_value.update.return_value
        q.eq.return_value = q
        q.execute.return_value.data = []
        with patch.object(w.ap, "_sb", return_value=sb):
            self.assertFalse(w.ap.claim({**SUB, "next_run_at": "2026-12-10T00:00:00+00:00"}))
        filters = [c.args for c in q.eq.call_args_list]
        self.assertIn(("status", "active"), filters)
        self.assertIn(("next_run_at", "2026-12-10T00:00:00+00:00"), filters)

    def test_charge_is_passed_to_the_audit_so_failures_refund(self):
        record = {"charge_id": "c1", "amount": 110}
        job = {"status": "completed", "card": {"actions": []}}

        def start(user, spec, charge, persist, *, surface):
            self.assertEqual(charge, record)
            self.assertEqual(surface, "autopilot")
            report_v2.jobs["ga-x"] = job
            return "ga-x"

        async def go():
            job["task"] = asyncio.ensure_future(asyncio.sleep(0))
            return await w._run_audit(dict(SUB), "en", None)

        with patch("modules.credit_service.charge", AsyncMock(return_value={"ok": True, "charge": record})), \
                patch.object(report_v2, "start", side_effect=start):
            out = asyncio.run(go())
        report_v2.jobs.pop("ga-x", None)
        self.assertEqual(out["job_id"], "ga-x")

    def test_no_credit_email_is_localized_and_escaped(self):
        zh = w._nocredit_html("Acme <b>", 110, 40, "sub-1", "zh")
        self.assertIn("扣 110 积分", zh)
        self.assertIn("/zh/pricing.html", zh)
        self.assertNotIn("Acme <b>", zh)
        self.assertIn("costs 110 credits", w._nocredit_html("Acme", 110, 40, "sub-1", "en"))


class JobCost(unittest.TestCase):
    def test_cost_estimate(self):
        job = {"surface": "web", "spec": {"kind": "plan"}, "result": {
            "data_cost_usd": 0.8,
            "llm_usage": {"prompt_tokens": 1_000_000, "cached_tokens": 500_000, "completion_tokens": 100_000}}}
        cost = report_v2.cost_of(job)
        self.assertEqual(cost["data_usd"], 0.8)
        self.assertEqual(cost["llm_usd_est"], 3.15)
        self.assertEqual(cost["total_usd_est"], 3.95)

    def test_no_cost_without_result(self):
        self.assertIsNone(report_v2.cost_of({"status": "running"}))


if __name__ == "__main__":
    unittest.main()
