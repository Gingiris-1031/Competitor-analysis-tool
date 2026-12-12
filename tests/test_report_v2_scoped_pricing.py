import asyncio

from modules import pricing
from modules.report_v2.collect import _pricing, _scope_prefix
from modules.report_v2.evidence import Registry


def test_scoped_pricing_uses_product_page_when_it_has_tiers(monkeypatch):
    calls = []

    async def product_pricing(url, name):
        calls.append((url, name))
        return {
            "found": True,
            "model": "subscription",
            "free_plan": False,
            "free_trial": False,
            "tiers": [{"name": "Copilot Pro", "price_monthly": "$10"}],
            "source_url": "https://github.com/features/copilot/plans",
        }

    ent = {
        "name": "GitHub (incl. Copilot)",
        "url": "https://github.com",
        "page": "https://github.com/features/copilot",
    }
    monkeypatch.setattr(pricing, "analyze_pricing", product_pricing)
    reg = Registry("2026-12-12")

    asyncio.run(_pricing(reg, ent))

    assert calls == [(ent["page"], ent["name"])]
    assert len(reg.items) == 1
    item = reg.items[0]
    assert item["kind"] == "pricing"
    assert not item["claim"].startswith(_scope_prefix(ent))
    assert "Copilot Pro: 月付 $10" in item["claim"]
    assert item["url"] == "https://github.com/features/copilot/plans"
    assert not reg.gaps


def test_scoped_pricing_falls_back_to_parent_with_whole_site_prefix(monkeypatch):
    calls = []

    async def fake_analyze_pricing(url, name):
        calls.append((url, name))
        if url.endswith("/features/copilot"):
            return {"found": False}
        return {
            "found": True,
            "model": "subscription",
            "free_plan": True,
            "free_trial": True,
            "tiers": [{"name": "Enterprise", "price_monthly": "$20"}],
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

    assert calls == [(ent["page"], ent["name"]), (ent["url"], ent["name"])]
    assert len(reg.items) == 1
    item = reg.items[0]
    assert item["kind"] == "pricing"
    assert item["claim"].startswith(_scope_prefix(ent))
    assert item["url"] == "https://github.com/pricing"
    assert not reg.gaps


def test_scoped_pricing_gap_fires_after_both_probes_fail(monkeypatch):
    calls = []

    async def fake_analyze_pricing(url, name):
        calls.append((url, name))
        return {"found": False}

    monkeypatch.setattr(pricing, "analyze_pricing", fake_analyze_pricing)
    ent = {
        "name": "GitHub (incl. Copilot)",
        "url": "https://github.com",
        "page": "https://github.com/features/copilot",
    }
    reg = Registry("2026-12-12")

    asyncio.run(_pricing(reg, ent))

    assert calls == [(ent["page"], ent["name"]), (ent["url"], ent["name"])]
    assert not reg.items
    assert reg.gaps == [{
        "entity": ent["name"],
        "kind": "pricing",
        "reason": "未抓到定价（页面无价格）",
        "impact": "定价对比降为低置信度",
    }]
