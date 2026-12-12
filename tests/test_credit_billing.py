import os
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from modules import credit_catalog, credit_service


class CatalogTests(unittest.TestCase):
    def test_legacy_prices_until_v2_enabled(self):
        with patch.dict(os.environ, {"ANALOOK_CREDIT_PRICING": ""}):
            self.assertEqual(1, credit_catalog.task_credits("quick_scan"))
            self.assertEqual(10, credit_catalog.task_credits("run_growth_audit"))
            self.assertEqual(250, credit_catalog.task_credits("run_growth_plan"))

    def test_v2_prices(self):
        with patch.dict(os.environ, {"ANALOOK_CREDIT_PRICING": "v2"}):
            self.assertEqual(15, credit_catalog.task_credits("quick_scan"))
            self.assertEqual(110, credit_catalog.task_credits("run_growth_audit"))
            self.assertEqual(5, credit_catalog.task_credits("page_screenshots", pages=5))
            self.assertEqual(20, credit_catalog.task_credits("page_screenshots", pages=500))
            quote = credit_catalog.estimate("quick_scan")
            self.assertEqual(1.5, quote["list_price_usd"])
            self.assertEqual("v2", quote["pricing_version"])

    def test_estimate_validation(self):
        self.assertEqual("UNKNOWN_TASK", credit_catalog.estimate("nope")["error"])
        self.assertEqual("INVALID_ARGUMENT", credit_catalog.estimate("run_growth_plan", competitors=0)["error"])
        self.assertEqual(4, len(credit_catalog.catalogue()["topup_packs"]))


def _sc(sb, required=True):
    return patch.multiple(
        "modules.supabase_client",
        get_supabase=MagicMock(return_value=sb),
        supabase_required=MagicMock(return_value=required),
        ensure_data_profile=MagicMock(return_value=True),
        normalize_new_free_tier_credits=MagicMock(return_value=False),
    )


def _rpc_returning(data=None, exc=None):
    sb = MagicMock()
    call = sb.rpc.return_value.execute
    if exc:
        call.side_effect = exc
    else:
        call.return_value = SimpleNamespace(data=data)
    return sb


class ChargeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.mirror = patch.object(credit_service, "_mirror", AsyncMock())
        self.mirror.start()

    async def asyncTearDown(self):
        self.mirror.stop()

    async def test_web_charge_uses_one_atomic_rpc(self):
        sb = _rpc_returning(data=40)
        with _sc(sb):
            result = await credit_service.charge({"id": "u1"}, 60, reason="run_growth_audit_debit")
        self.assertTrue(result["ok"])
        self.assertEqual("profile", result["charge"]["source"])
        name, args = sb.rpc.call_args.args
        self.assertEqual("charge_credits", name)
        self.assertEqual(60, args["p_amount"])

    async def test_insufficient_balance(self):
        with _sc(_rpc_returning(data=None)):
            result = await credit_service.charge({"id": "u1"}, 60, reason="x")
        self.assertEqual({"ok": False, "error": "INSUFFICIENT_CREDITS"}, result)

    async def test_pre_migration_fallback_reverses_partial_debit(self):
        sb = _rpc_returning(exc=Exception("PGRST202 Could not find the function"))
        deduct = AsyncMock(side_effect=[True, True, False])
        back = AsyncMock(return_value=True)
        with _sc(sb), patch("modules.supabase_client.deduct_credit", deduct), \
                patch.object(credit_service, "_credit_back_legacy", back):
            result = await credit_service.charge({"id": "u1"}, 10, reason="x")
        self.assertFalse(result["ok"])
        back.assert_awaited_once_with("u1", 2)

    async def test_dev_mode_is_free_only_without_supabase_config(self):
        with _sc(None, required=False):
            self.assertTrue((await credit_service.charge({"id": "u"}, 5, reason="x"))["ok"])
        with _sc(None, required=True):
            self.assertEqual("SERVICE_DEGRADED", (await credit_service.charge({"id": "u"}, 5, reason="x"))["error"])

    async def test_mcp_key_spends_shared_account_balance(self):
        user = {"id": "u1", "auth_type": "mcp_api_key", "mcp_key_id": "k1"}
        sb = _rpc_returning(data=99)
        with _sc(sb), \
                patch("modules.insforge_client.reserve_mcp_key_budget", AsyncMock(return_value=True)), \
                patch("modules.insforge_client.consume_mcp_credit", AsyncMock(return_value=None)):
            result = await credit_service.charge(user, 15, reason="quick_scan_debit", surface="mcp")
        self.assertTrue(result["ok"])
        self.assertEqual("profile", result["charge"]["source"])
        self.assertEqual("k1", result["charge"]["key_id"])

    async def test_mcp_legacy_account_credits_spent_first(self):
        user = {"id": "u1", "auth_type": "mcp_api_key", "mcp_key_id": "k1"}
        sb = _rpc_returning(data=99)
        with _sc(sb), \
                patch("modules.insforge_client.reserve_mcp_key_budget", AsyncMock(return_value=True)), \
                patch("modules.insforge_client.consume_mcp_credit", AsyncMock(return_value=2)):
            result = await credit_service.charge(user, 1, reason="x", surface="mcp")
        self.assertEqual("mcp_account", result["charge"]["source"])
        sb.rpc.assert_not_called()

    async def test_unknown_legacy_debit_outcome_does_not_charge_profile(self):
        user = {"id": "u1", "auth_type": "mcp_api_key", "mcp_key_id": "k1"}
        sb = _rpc_returning(data=99)
        release = AsyncMock()
        with _sc(sb), \
                patch("modules.insforge_client.reserve_mcp_key_budget", AsyncMock(return_value=True)), \
                patch("modules.insforge_client.consume_mcp_credit", AsyncMock(side_effect=RuntimeError("timeout"))), \
                patch("modules.insforge_client.release_mcp_key_budget", release):
            result = await credit_service.charge(user, 15, reason="x", surface="mcp")
        self.assertEqual("CHARGE_FAILED", result["error"])
        sb.rpc.assert_not_called()
        release.assert_awaited_once()

    async def test_key_budget_blocks_and_releases_on_failure(self):
        user = {"id": "u1", "auth_type": "mcp_api_key", "mcp_key_id": "k1"}
        with _sc(_rpc_returning(data=1)), \
                patch("modules.insforge_client.reserve_mcp_key_budget", AsyncMock(return_value=False)):
            result = await credit_service.charge(user, 15, reason="x", surface="mcp")
        self.assertEqual("KEY_BUDGET_EXCEEDED", result["error"])

        release = AsyncMock()
        with _sc(_rpc_returning(data=None)), \
                patch("modules.insforge_client.reserve_mcp_key_budget", AsyncMock(return_value=True)), \
                patch("modules.insforge_client.consume_mcp_credit", AsyncMock(return_value=None)), \
                patch("modules.insforge_client.release_mcp_key_budget", release):
            result = await credit_service.charge(user, 15, reason="x", surface="mcp")
        self.assertEqual("INSUFFICIENT_CREDITS", result["error"])
        release.assert_awaited_once_with("k1", 15, datetime.now(timezone.utc).strftime("%Y-%m"))

    async def test_balance_reports_what_one_job_can_spend(self):
        profile = AsyncMock(return_value={"credits_balance": 30})
        with patch("modules.supabase_client.get_user_profile", profile), \
                patch("modules.insforge_client.get_mcp_account_balance", AsyncMock(return_value=40)):
            web = await credit_service.get_balance({"id": "u1"})
            mcp = await credit_service.get_balance({"id": "u1", "auth_type": "mcp_api_key"})
        self.assertEqual(30, web["credits_balance"])
        self.assertEqual(40, mcp["credits_balance"])
        self.assertEqual(40, web["legacy_mcp_credits"])

    async def test_refund_is_idempotent(self):
        record = {"charge_id": "c1", "user_id": "u1", "amount": 60, "source": "profile",
                  "key_id": None, "refunded": 0, "surface": "web"}
        sb = _rpc_returning(data=60)
        with _sc(sb):
            self.assertEqual(60, await credit_service.refund(record, reason="failed"))
            self.assertEqual(0, await credit_service.refund(record, reason="failed"))
        self.assertEqual(1, sb.rpc.call_count)
        self.assertEqual(("refund_credit_charge", {"p_charge_id": "c1", "p_amount": 60}), sb.rpc.call_args.args)

    async def test_refund_releases_budget_in_reserved_month(self):
        record = {"charge_id": "c1", "user_id": "u1", "amount": 15, "source": "profile",
                  "key_id": "k1", "budget_period": "2026-11", "refunded": 0, "surface": "mcp"}
        release = AsyncMock()
        with _sc(_rpc_returning(data=15)), \
                patch("modules.insforge_client.release_mcp_key_budget", release):
            await credit_service.refund(record, reason="failed")
        release.assert_awaited_once_with("k1", 15, "2026-11")

    async def test_legacy_mcp_charge_refunds_to_mcp_account(self):
        record = {"charge_id": "c1", "user_id": "u1", "amount": 15, "source": "mcp_account",
                  "key_id": "k1", "budget_period": "2026-12", "refunded": 0, "surface": "mcp"}
        sb = _rpc_returning(data=15)
        refund_mcp = AsyncMock(return_value=True)
        with _sc(sb), \
                patch("modules.insforge_client.refund_mcp_credit", refund_mcp), \
                patch("modules.insforge_client.release_mcp_key_budget", AsyncMock()), \
                patch("modules.credit_service._credit_back_legacy", AsyncMock()) as profile_refund:
            self.assertEqual(15, await credit_service.refund(record, reason="failed"))
        refund_mcp.assert_awaited_once_with("k1", 15)
        profile_refund.assert_not_called()
        sb.rpc.assert_not_called()

    async def test_failed_refund_can_be_retried(self):
        record = {"charge_id": "c1", "user_id": "u1", "amount": 10, "source": "profile",
                  "key_id": None, "refunded": 0}
        with _sc(_rpc_returning(exc=Exception("network"))):
            self.assertEqual(0, await credit_service.refund(record, reason="failed"))
        self.assertEqual(0, record["refunded"])


class SurfaceTests(unittest.IsolatedAsyncioTestCase):
    async def test_estimate_cost_needs_no_auth(self):
        from modules import mcp_app
        with patch("modules.mcp_app._resolve_user", AsyncMock(return_value=None)):
            quote = await mcp_app.estimate_cost("run_growth_audit")
            listing = await mcp_app.estimate_cost()
            bad = await mcp_app.estimate_cost("nope")
        self.assertIn("credits", quote)
        self.assertIn("tasks", listing)
        self.assertEqual("INVALID_ARGUMENT", bad["error"])

    async def test_mcp_analyze_reports_required_credits(self):
        from modules import mcp_app
        user = {"id": "u1", "auth_type": "mcp_api_key", "mcp_key_id": "k1"}
        with patch("modules.mcp_app._resolve_user", AsyncMock(return_value=user)), \
                patch.dict(os.environ, {"ANALOOK_REPORT_V2": "on"}), \
                patch("modules.credit_service.charge",
                      AsyncMock(return_value={"ok": False, "error": "INSUFFICIENT_CREDITS"})):
            result = await mcp_app.analyze_competitor("https://example.com")
        self.assertEqual("INSUFFICIENT_CREDITS", result["error"])
        self.assertIn("required_credits", result)

    async def test_failed_job_refunds_its_charge(self):
        import app
        record = {"charge_id": "c1", "user_id": "u1", "amount": 10, "source": "profile", "refunded": 0}
        refund = AsyncMock(return_value=10)
        with patch("modules.credit_service.refund", refund):
            await app._refund_job_charge({"credit_charge": record}, "growth_audit_failed_refund")
            await app._refund_job_charge({}, "noop")
        refund.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()


class ReportPrivacyTest(unittest.TestCase):
    def test_resume_checkpoint_is_not_served(self):
        import app as app_module

        sb = MagicMock()
        sb.table.return_value.select.return_value.eq.return_value.limit.return_value.execute.return_value = \
            SimpleNamespace(data=[{"id": "ga-1", "report": {
                "_partial": True, "_growth_audit_job": {"credit_charge": {"charge_id": "c1"}}}}])
        with patch("modules.insforge_client.get_report_record_sync", return_value=None), \
                patch("modules.supabase_client.get_supabase", return_value=sb):
            report = app_module._load_persisted_report("ga-1")
        self.assertEqual({"_partial": True}, report)


class GrowthAuditFailureTest(unittest.IsolatedAsyncioTestCase):
    async def test_failure_before_any_checkpoint_still_records_failed_row(self):
        import app as app_module

        sb = MagicMock()
        sb.table.return_value.update.return_value.eq.return_value.execute.return_value = SimpleNamespace(data=[])
        with patch("modules.supabase_client.get_supabase", return_value=sb):
            await app_module._mark_growth_audit_failed("ga-4", {"url": "https://x.com", "user_id": "u1"})
        row = sb.table.return_value.upsert.call_args.args[0]
        self.assertEqual(("ga-4", "failed"), (row["id"], row["status"]))
        self.assertNotIn("_growth_audit_job", row["report"])

    async def test_failure_after_sections_saved_keeps_row(self):
        import app as app_module

        sb = MagicMock()
        sb.table.return_value.update.return_value.eq.return_value.execute.return_value = SimpleNamespace(data=[{"id": "ga-5"}])
        with patch("modules.supabase_client.get_supabase", return_value=sb):
            await app_module._mark_growth_audit_failed("ga-5", {"url": "https://x.com"})
        sb.table.return_value.upsert.assert_not_called()

    async def test_failed_row_restores_as_failed_without_resuming(self):
        import app as app_module

        sb = MagicMock()
        sb.table.return_value.select.return_value.eq.return_value.limit.return_value.execute.return_value = \
            SimpleNamespace(data=[{"id": "ga-3", "url": "https://x.com", "status": "failed",
                                   "report": {"_growth_audit_job": {"credit_charge": {"charge_id": "c"}}}}])
        refund = AsyncMock()
        with patch("modules.supabase_client.get_supabase", return_value=sb), \
                patch.object(app_module, "_refund_job_charge", refund):
            job = await app_module._restore_growth_audit("ga-3")
        self.assertEqual("failed", job["status"])
        refund.assert_not_awaited()


class PlanCreditsByPricingVersion(unittest.TestCase):
    def test_legacy_grants_and_topups_unavailable(self):
        from modules import clink_payment as cp
        with patch.dict(os.environ, {"ANALOOK_CREDIT_PRICING": ""}):
            self.assertEqual(cp.plan_credits("pro"), 30)
            self.assertEqual(cp.plan_credits("topup_10"), 0)
            self.assertFalse(cp.plan_available("topup_10"))
            self.assertEqual(cp.plan_amount_usd("pro"), 19)

    def test_v2_grants_match_catalog(self):
        from modules import clink_payment as cp
        with patch.dict(os.environ, {"ANALOOK_CREDIT_PRICING": "v2"}):
            self.assertEqual(cp.plan_credits("pro"), 350)
            self.assertEqual(cp.plan_credits("team"), 1000)
            self.assertEqual(cp.plan_credits("topup_100"), 1150)
            self.assertTrue(cp.plan_available("topup_300"))
            self.assertEqual(cp.plan_amount_usd("team"), 99)
            self.assertEqual(cp.plan_amount_usd("topup_30"), 30)

    def test_v2_entry_pack_and_one_off_purchases(self):
        from modules import clink_payment as cp
        with patch.dict(os.environ, {"ANALOOK_CREDIT_PRICING": "v2"}):
            self.assertEqual(cp.plan_credits("topup_15"), 150)
            self.assertEqual(cp.plan_amount_usd("topup_15"), 15)
            self.assertEqual(cp.plan_credits("topup_10"), 100)  # retired pack: in-flight checkouts still credited
            self.assertFalse(cp.plan_available("topup_10"))
            self.assertEqual((cp.plan_amount_usd("audit_once"), cp.plan_credits("audit_once")), (10, 110))
            self.assertEqual((cp.plan_amount_usd("plan_unlock"), cp.plan_credits("plan_unlock")), (15, 235))
            self.assertTrue(cp.plan_available("plan_unlock"))
        with patch.dict(os.environ, {"ANALOOK_CREDIT_PRICING": ""}):
            self.assertFalse(cp.plan_available("audit_once"))
            self.assertEqual(cp.plan_credits("plan_unlock"), 0)

    def test_v2_checkout_total_matches_line_item(self):
        from modules import clink_payment as cp
        sent = {}

        class Resp:
            status_code = 200

            def json(self):
                return {"data": {"url": "https://pay", "sessionId": "s"}}

        class Client:
            def __init__(self, *a, **k): pass
            async def __aenter__(self): return self
            async def __aexit__(self, *a): return False
            async def post(self, url, headers=None, json=None):
                sent.update(json)
                return Resp()

        import asyncio
        with patch.dict(os.environ, {"ANALOOK_CREDIT_PRICING": "v2", "CLINK_SECRET_KEY": "k"}), \
                patch.object(cp.httpx, "AsyncClient", Client), patch.dict(cp.CLINK_PRODUCTS, {"pro": ""}):
            asyncio.run(cp.create_checkout("pro"))
        self.assertEqual(sent["originalAmount"], 29)
        self.assertEqual(sent["priceDataList"][0]["unitAmount"], 29)


class ClinkWebhookTests(unittest.IsolatedAsyncioTestCase):
    """One credit grant per payment, whichever Clink events arrive."""

    def setUp(self):
        from modules import clink_payment as cp
        self.cp = cp
        cp._seen_events.clear()
        self.balance = {"u1": 0}
        self.plan = {}
        self.ledger = set()
        test = self

        class Query:
            def __init__(self): self.update_row = None
            def select(self, *_): return self
            def update(self, row): self.update_row = row; return self
            def eq(self, *_): return self
            def single(self): return self
            def execute(self):
                if self.update_row is None:
                    return SimpleNamespace(data={"credits_balance": test.balance["u1"]})
                if "credits_balance" in self.update_row:
                    test.balance["u1"] = self.update_row["credits_balance"]
                if "plan_type" in self.update_row:
                    test.plan["u1"] = self.update_row["plan_type"]
                return SimpleNamespace(data=None)

        class Sb:
            def table(self, _): return Query()

        async def insert(profile, delta, reason, *, source_event_id=None, metadata=None):
            if source_event_id in self.ledger:
                return "duplicate"
            self.ledger.add(source_event_id)
            return "inserted"

        self.patches = [
            patch.dict(os.environ, {"ANALOOK_CREDIT_PRICING": "v2"}),
            patch("modules.supabase_client.get_supabase", return_value=Sb()),
            patch("modules.supabase_client.ensure_data_profile", return_value=True),
            patch("modules.supabase_client.get_user_profile", AsyncMock(return_value={"id": "u1", "email": "a@b.c"})),
            patch("modules.insforge_client.insert_account_credit_event", insert),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()

    def ev(self, etype, **obj):
        obj.setdefault("metadata", {"user_id": "u1", "product_key": obj.pop("plan", "topup_10")})
        return {"id": f"evt_{len(self.ledger)}_{etype}", "type": etype, "data": {"object": obj}}

    async def test_topup_session_and_order_grant_once(self):
        await self.cp.handle_webhook_event(self.ev("session.complete", sessionId="s1", status="complete"))
        await self.cp.handle_webhook_event(self.ev("order.succeeded", sessionId="s1", orderId="o1"))
        self.cp._seen_events.clear()  # another machine / restart
        await self.cp.handle_webhook_event(self.ev("order.succeeded", sessionId="s1", orderId="o1"))
        self.assertEqual(100, self.balance["u1"])

    async def test_plan_unlock_grants_once_per_paid_checkout(self):
        meta = {"user_id": "u1", "product_key": "plan_unlock", "preview_id": "gp-abc"}
        await self.cp.handle_webhook_event(self.ev("session.complete", sessionId="s20", metadata=dict(meta)))
        await self.cp.handle_webhook_event(self.ev("order.succeeded", sessionId="s20", orderId="o20", metadata=dict(meta)))
        self.assertEqual(235, self.balance["u1"])
        await self.cp.handle_webhook_event(self.ev("session.complete", sessionId="s21", metadata=dict(meta)))
        self.assertEqual(470, self.balance["u1"])

    async def test_retired_topup_matched_by_product_id(self):
        with patch.dict(self.cp.CLINK_RETIRED_PRODUCTS, {"topup_10": "prod_old10"}):
            await self.cp.handle_webhook_event({"id": "evt_old", "type": "session.complete", "data": {"object": {
                "sessionId": "s30", "status": "complete", "productId": "prod_old10",
                "metadata": {"user_id": "u1"}}}})
        self.assertEqual(100, self.balance["u1"])

    async def test_subscription_grants_per_paid_invoice_only(self):
        await self.cp.handle_webhook_event(self.ev("session.complete", plan="pro", sessionId="s2"))
        await self.cp.handle_webhook_event(self.ev("subscription.activated", plan="pro", subscriptionId="sub"))
        self.assertEqual(0, self.balance["u1"])
        self.assertEqual("pro", self.plan["u1"])
        await self.cp.handle_webhook_event(self.ev("order.succeeded", plan="pro", sessionId="s2", invoiceId="i1"))
        await self.cp.handle_webhook_event(self.ev("order.succeeded", plan="pro", sessionId="s2", invoiceId="i1"))
        self.assertEqual(350, self.balance["u1"])
        await self.cp.handle_webhook_event(self.ev("order.succeeded", plan="pro", sessionId="s2", invoiceId="i2"))
        self.assertEqual(700, self.balance["u1"])

    async def test_subscription_grant_records_the_subscription_from_its_invoice(self):
        # order.succeeded as Clink documents it: invoiceId and customerId, no subscriptionId.
        order = {"orderId": "o9", "type": "recurring", "invoiceId": "i9", "customerId": "cus_1",
                 "customerEmail": "a@b.c", "productId": "prod_pro", "priceId": "price_pro", "status": "SUCCEEDED",
                 "metadata": {"user_id": "u1", "product_key": "pro"}}
        seen, urls = [], []
        real = __import__("modules.insforge_client", fromlist=["x"]).insert_account_credit_event

        async def capture(profile, delta, reason, *, source_event_id=None, metadata=None):
            seen.append((reason, metadata))
            return await real(profile, delta, reason, source_event_id=source_event_id, metadata=metadata)

        class Resp:
            status_code = 200
            content = b"x"
            def json(self):
                return {"code": 200, "data": {"invoiceId": "i9", "subscriptionId": "sub_9", "customerId": "cus_1"}}

        class Client:
            def __init__(self, *a, **k): pass
            async def __aenter__(self): return self
            async def __aexit__(self, *a): return False
            async def get(self, url, headers=None):
                urls.append(url)
                return Resp()

        with patch("modules.insforge_client.insert_account_credit_event", capture), \
             patch.object(self.cp, "_get_api_key", return_value="k"), \
             patch.object(self.cp, "_headers", return_value={}), \
             patch.object(self.cp.httpx, "AsyncClient", Client):
            await self.cp.handle_webhook_event({"id": "evt_o9", "type": "order.succeeded", "data": {"object": order}})
        self.assertTrue(urls[0].endswith("/subscription/invoice/i9"))
        self.assertEqual(("subscription_credit_grant", "sub_9"), (seen[0][0], seen[0][1].get("subscription_id")))

    async def test_cancel_keeps_balance(self):
        self.balance["u1"] = 120
        await self.cp.handle_webhook_event(self.ev("subscription.cancelled", plan="pro"))
        self.assertEqual(120, self.balance["u1"])
        self.assertEqual("free", self.plan["u1"])

    async def test_legacy_shape_and_failed_order(self):
        await self.cp.handle_webhook_event({"order": {"status": "FAILED", "sessionId": "s3",
                                                      "metadata": {"user_id": "u1", "product_key": "topup_10"}}})
        self.assertEqual(0, self.balance["u1"])
        await self.cp.handle_webhook_event({"order": {"status": "SUCCEEDED", "sessionId": "s3",
                                                      "metadata": {"user_id": "u1", "product_key": "topup_10"}}})
        self.assertEqual(100, self.balance["u1"])

    async def test_failed_balance_write_releases_claim(self):
        released = []

        async def release(key):
            released.append(key)
            self.ledger.discard(key)
            return True

        boom = MagicMock()
        boom.table.side_effect = RuntimeError("supabase down")
        with patch("modules.insforge_client.delete_account_credit_event", release), \
             patch("modules.supabase_client.get_supabase", return_value=boom):
            await self.cp.handle_webhook_event(self.ev("order.succeeded", sessionId="s9", orderId="o9"))
        self.assertEqual(["clink:checkout:s9"], released)
        await self.cp.handle_webhook_event(self.ev("session.complete", sessionId="s9"))
        self.assertEqual(100, self.balance["u1"])

    async def test_guest_checkout_resolves_by_email(self):
        with patch.object(self.cp, "_find_user_by_email", AsyncMock(return_value="u1")):
            await self.cp.handle_webhook_event({"type": "order.succeeded", "data": {"object": {
                "sessionId": "s10", "referenceCustomerId": "anon-topup_10-1", "customerEmail": "a@b.c",
                "metadata": {"product_key": "topup_10"}}}})
        self.assertEqual(100, self.balance["u1"])


class AccountMirrorRaceTest(unittest.IsolatedAsyncioTestCase):
    async def test_concurrent_create_falls_back_to_update(self):
        from modules import insforge_client
        calls = []

        class Resp:
            def __init__(self, code, data=None): self.status_code, self._d = code, data
            def json(self): return self._d

        class Client:
            async def __aenter__(self): return self
            async def __aexit__(self, *a): return False
            async def get(self, *a, **k): calls.append("get"); return Resp(200, [])
            async def post(self, *a, **k): calls.append("post"); return Resp(409)
            async def patch(self, *a, **k): calls.append("patch"); return Resp(204)

        with patch.object(insforge_client, "enabled", return_value=True), \
             patch.object(insforge_client.httpx, "AsyncClient", lambda **k: Client()):
            ok = await insforge_client.save_account_profile({"id": "u1", "email": "a@b.c"})
        self.assertTrue(ok)
        self.assertEqual(["get", "post", "patch"], calls)


def test_new_free_account_gets_v2_starter_credits(monkeypatch):
    from unittest.mock import MagicMock
    from modules import supabase_client

    sb = MagicMock()
    query = sb.table.return_value.update.return_value
    for name in ("eq", "gt"):
        getattr(query, name).return_value = query
    query.execute.return_value = MagicMock(data=[{"id": "u1"}])
    monkeypatch.setattr(supabase_client, "get_supabase", lambda: sb)
    monkeypatch.setenv("ANALOOK_CREDIT_PRICING", "v2")
    assert supabase_client.normalize_new_free_tier_credits("u1")
    sb.table.return_value.update.assert_called_with({"credits_balance": 30, "credits_monthly_quota": 30})
    monkeypatch.setenv("ANALOOK_CREDIT_PRICING", "legacy")
    supabase_client.normalize_new_free_tier_credits("u1")
    sb.table.return_value.update.assert_called_with({"credits_balance": 2, "credits_monthly_quota": 2})
