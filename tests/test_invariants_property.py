"""Property tests for invariants that past billing and job bugs broke."""
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

from hypothesis import given, settings, strategies as st

from modules import credit_service
from modules.report_v2 import service


def _profile_backend(outcomes):
    """Supabase stub whose refund RPC returns, per call, all, part or none of the requested amount."""
    calls = iter(outcomes)

    def rpc(name, params):
        mode = next(calls, "all")
        ex = MagicMock()
        if mode == "raise":
            ex.execute.side_effect = RuntimeError("db down")
        else:
            granted = {"all": params["p_amount"], "none": 0, "half": params["p_amount"] // 2}[mode]
            ex.execute.return_value = MagicMock(data=granted)
        return ex

    sb = MagicMock()
    sb.rpc.side_effect = rpc
    return sb


@settings(max_examples=200, deadline=None)
@given(amount=st.integers(1, 5000),
       requests=st.lists(st.one_of(st.none(), st.integers(-10, 6000)), min_size=1, max_size=8),
       outcomes=st.lists(st.sampled_from(["all", "none", "half", "raise"]), max_size=8))
def test_refunds_never_exceed_the_charge(amount, requests, outcomes):
    record = {"charge_id": "c", "user_id": "u", "amount": amount, "source": "profile", "refunded": 0}

    async def go():
        total = 0
        with patch("modules.supabase_client.get_supabase", return_value=_profile_backend(outcomes)), \
                patch.object(credit_service, "_mirror", AsyncMock()):
            for req in requests:
                got = await credit_service.refund(record, reason="t", amount=req)
                assert got >= 0
                total += got
                assert 0 <= record["refunded"] <= amount
                assert record["refunded"] == total
            if not outcomes:
                assert await credit_service.refund(record, reason="t") == amount - total
                assert record["refunded"] == amount
        return total

    asyncio.run(go())


@settings(max_examples=60, deadline=None)
@given(outcome=st.sampled_from(["sellable", "not_sellable", "boom"]),
       charged=st.booleans(), lang=st.sampled_from(["zh", "en"]))
def test_every_job_ends_terminal_and_is_refunded_at_most_once(outcome, charged, lang):
    refunds = []

    class FakeEngine:
        def __init__(self, *a, progress=None, **k):
            self.card = {"verdict": "v", "actions": [1, 2, 3]}
            self.progress = progress
            self.llm = None

        async def run(self):
            self.progress("collected", 1)
            if outcome == "boom":
                raise RuntimeError("x")
            return {"status": outcome, "score": 80, "markdown": "m", "card": self.card, "rounds": []}

    async def fake_refund(record, *, reason, amount=None):
        refunds.append(reason)
        return record["amount"]

    async def fake_en(llm, md, card):
        return {"markdown": md, "card": card}

    async def go():
        saved = {}
        spec, _ = service.validate({"own_url": "a.com", "competitor_urls": ["b.com"], "lang": lang})
        charge = {"charge_id": "c", "user_id": "u", "amount": 250, "source": "profile", "refunded": 0} if charged else None
        jid = service.start({"id": "u"}, spec, charge, lambda j, job: saved.update({j: job["status"]}))
        await service.jobs[jid]["task"]
        job = service.jobs.pop(jid)
        before = len(refunds)
        if job["refunded"]:
            await service._refund(job, "again")
        assert len(refunds) == before
        return job, saved.get(jid)

    with patch.object(service, "Engine", FakeEngine), patch.object(service, "to_english", fake_en), \
            patch("modules.credit_service.refund", fake_refund), patch.object(service, "snapshot_hook", None):
        job, persisted = asyncio.run(go())

    expected = {"sellable": "completed", "not_sellable": "below_bar", "boom": "failed"}[outcome]
    assert job["status"] == persisted == expected and job["stage"] == "done"
    assert len(refunds) == (1 if charged and outcome != "sellable" else 0)
