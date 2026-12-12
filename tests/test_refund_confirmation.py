"""Refund confirmation regressions; every balance operation is mocked."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from modules import credit_service
from modules.report_v2 import service


def charge():
    return {"charge_id": "c1", "user_id": "u1", "amount": 10,
            "source": "profile", "refunded": 0, "key_id": None}


def test_failed_partial_full_and_repeated_refund():
    job = {"credit_charge": charge(), "refunded": True}
    async def refund(record, **kwargs):
        delta = next(deltas)
        record["refunded"] += delta
        return delta
    deltas = iter([0, 4, 6, 0])
    async def run():
        with patch.object(credit_service, "refund", refund):
            for confirmed, total in [(False, 0), (False, 4), (True, 10), (True, 10)]:
                await service._refund(job, "failed")
                assert job["refunded"] is confirmed
                assert job["refund_pending"] is not confirmed
                assert job["credit_charge"]["refunded"] == total
    asyncio.run(run())


def test_exception_remains_pending_and_is_retryable():
    job = {"credit_charge": charge()}
    async def run():
        with patch.object(credit_service, "refund", AsyncMock(side_effect=RuntimeError("offline"))):
            await service._refund(job, "failed")
        assert job["refund_pending"] and not job["refunded"]
        assert "_refund_in_progress" not in job
    asyncio.run(run())


def test_concurrent_job_refunds_do_not_confirm_in_flight_amount():
    job = {"credit_charge": charge()}
    async def run():
        started, finish = asyncio.Event(), asyncio.Event()
        async def refund(record, **kwargs):
            record["refunded"] = 10  # Existing API reserves this optimistically.
            started.set()
            await finish.wait()
            record["refunded"] = 0
            return 0
        with patch.object(credit_service, "refund", AsyncMock(side_effect=refund)) as call:
            task = asyncio.create_task(service._refund(job, "failed"))
            await started.wait()
            await service._refund(job, "failed")
            assert not job["refunded"] and job["refund_pending"]
            finish.set()
            await task
            assert call.await_count == 1
            assert not job["refunded"] and job["refund_pending"]
    asyncio.run(run())


def test_profile_lost_response_reconciles_without_second_credit():
    record = charge()
    sb = MagicMock()
    sb.rpc.return_value.execute.side_effect = RuntimeError("response lost after commit")
    sb.table.return_value.select.return_value.eq.return_value.eq.return_value.single.return_value.execute.return_value = SimpleNamespace(
        data={"amount": 10, "refunded_amount": 10})
    async def run():
        with patch("modules.supabase_client.get_supabase", return_value=sb):
            assert await credit_service.refund(record, reason="failed") == 0
            assert record["refunded"] == 10
            assert await credit_service.refund(record, reason="failed") == 0
        assert sb.rpc.call_count == 1
    asyncio.run(run())


def test_unconfirmed_zero_can_retry_then_only_refunds_once():
    record = charge()
    sb = MagicMock()
    sb.rpc.return_value.execute.side_effect = [SimpleNamespace(data=0), SimpleNamespace(data=10)]
    sb.table.return_value.select.return_value.eq.return_value.eq.return_value.single.return_value.execute.side_effect = RuntimeError("offline")
    async def run():
        with patch("modules.supabase_client.get_supabase", return_value=sb), patch.object(credit_service, "_mirror", AsyncMock()), patch.object(credit_service, "_track"):
            assert await credit_service.refund(record, reason="failed") == 0
            assert record["refunded"] == 0
            assert await credit_service.refund(record, reason="failed") == 10
            assert await credit_service.refund(record, reason="failed") == 0
        assert sb.rpc.call_count == 2
    asyncio.run(run())


def test_cancelled_legacy_attempt_does_not_confirm_reserved_amount():
    record = {**charge(), "source": "profile_legacy"}
    job = {"credit_charge": record}
    async def run():
        with patch.object(credit_service, "_credit_back_legacy", AsyncMock(side_effect=asyncio.CancelledError)):
            try:
                await service._refund(job, "failed")
            except asyncio.CancelledError:
                pass
            else:
                raise AssertionError("Cancellation must propagate")
        assert record["refunded"] == 0
        assert not job["refunded"] and job["refund_pending"]
        assert "_refund_in_progress" not in job
    asyncio.run(run())
