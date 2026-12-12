import asyncio

from modules import pricing
from modules.report_v2.collect import _pricing, _scope_prefix
from modules.report_v2.evidence import Registry


def test_scoped_pricing_evidence_is_marked_as_parent_site(monkeypatch):
    calls = []

    async def fake_analyze_pricing(url, name):
        calls.append((url, name))
        return {
            "found": True,
            "model": "subscription",
            "free_plan": True,
            "free_trial": False,
            "tiers": [{"name": "Pro", "price_monthly": "$10"}],
            "source_url": "https://github.com/pricing",
        }

    monkeypatch.setattr(pricing, "analyze_pricing", fake_analyze_pricing)
    ent = {
        "name": "GitHub (incl. Copilot)",
        "url": "https://github.com",
        "page": "https://github.com/features/copilot",
    }
    reg = Registry("2026-12-12")

    asyncio.run(_pricing(reg, ent))

    item = next(item for item in reg.items if item["kind"] == "pricing")
    assert calls == [(ent["url"], ent["name"])]
    assert item["claim"].startswith(_scope_prefix(ent))
    assert "收费模式：subscription" in item["claim"]
    assert item["url"] == "https://github.com/pricing"
    assert not reg.gaps


def test_scoped_pricing_failure_keeps_the_existing_gap(monkeypatch):
    async def fake_analyze_pricing(url, name):
        return {"found": False}

    monkeypatch.setattr(pricing, "analyze_pricing", fake_analyze_pricing)
    ent = {
        "name": "GitHub (incl. Copilot)",
        "url": "https://github.com",
        "page": "https://github.com/features/copilot",
    }
    reg = Registry("2026-12-12")

    asyncio.run(_pricing(reg, ent))

    assert reg.gaps == [{
        "entity": ent["name"],
        "kind": "pricing",
        "reason": "未抓到定价（页面无价格）",
        "impact": "定价对比降为低置信度",
    }]
