import asyncio
import time
from unittest import mock

import pytest

from modules.report_v2 import translate as T

VIEW = {"job_id": "gp-1", "kind": "plan", "status": "completed", "lang": "en", "product": {"url": "https://a.io", "name": "A"},
        "competitors": [], "card": {"verdict": "Win on search", "verdict_confidence": "high"},
        "markdown": "## Verdict card\nA has 10 pages (Confidence: High | E1)", "score": 82, "quality": [{"score": 82}]}


@pytest.fixture
def client(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    import app as app_module
    from modules import insforge_client

    state = {"user": {"id": "u1"}, "plan": "free", "view": dict(VIEW)}

    async def user(request):
        return state["user"]

    monkeypatch.setattr(app_module, "REPORTS_DIR", str(tmp_path))
    monkeypatch.setattr(insforge_client, "enabled", lambda: False)
    monkeypatch.setattr(app_module, "_extract_user", user)
    monkeypatch.setattr(app_module, "_load_report_v2", lambda job_id: {"user_id": "u1", "view": state["view"]} if job_id == "gp-1" else None)
    monkeypatch.setattr(app_module, "_v2_plan_type", lambda uid: state["plan"])
    with TestClient(app_module.app) as c:
        c.state = state
        yield c


def test_share_and_export_need_a_paid_plan(client):
    assert client.post("/api/v2/report/gp-1/share", json={"enabled": True}).json()["code"] == "PRO_REQUIRED"
    assert client.get("/api/v2/report/gp-1/export").status_code == 402
    assert client.get("/api/v2/report/gp-1").json()["can_export"] is False


def test_shared_link_is_public_read_only_and_can_be_turned_off(client):
    assert client.get("/api/v2/shared/gp-1").status_code == 404
    client.state["plan"] = "pro"
    r = client.post("/api/v2/report/gp-1/share", json={"enabled": True, "lang": "zh"}).json()
    assert r["url"] == "https://www.anyrival.com/zh/growth-plan.html?job=gp-1&shared=1"
    client.state["user"] = None
    shared = client.get("/api/v2/shared/gp-1").json()
    assert shared["markdown"] == VIEW["markdown"] and "quality" not in shared and "user_id" not in shared
    assert client.post("/api/v2/report/gp-1/share", json={"enabled": False}).status_code == 401
    client.state["user"] = {"id": "u1"}
    client.post("/api/v2/report/gp-1/share", json={"enabled": False})
    assert client.get("/api/v2/shared/gp-1").status_code == 404


def test_only_the_owner_and_only_passing_reports_can_be_shared(client):
    client.state["plan"] = "pro"
    client.state["user"] = {"id": "someone-else"}
    assert client.post("/api/v2/report/gp-1/share", json={}).status_code == 404
    assert client.get("/api/v2/report/gp-1/export").status_code == 404
    client.state["user"] = {"id": "u1"}
    client.state["view"] = {**VIEW, "status": "below_bar"}
    assert client.post("/api/v2/report/gp-1/share", json={}).json()["code"] == "NOT_SHAREABLE"


def test_translation_is_free_runs_once_and_is_served_in_the_requested_language(client, monkeypatch):
    calls = []

    async def fake(llm, md, card, lang, concurrency=16):
        calls.append(lang)
        return {"markdown": "## 结论卡\nA 有 10 个页面（置信度：高｜E1）", "card": {**card, "verdict": "靠搜索赢"}}

    monkeypatch.setattr(T, "to_language", fake)
    assert client.post("/api/v2/report/gp-1/translate", json={"lang": "en"}).json()["status"] == "done"
    assert client.post("/api/v2/report/gp-1/translate", json={"lang": "xx"}).status_code == 400
    status = "running"
    for _ in range(50):
        status = client.post("/api/v2/report/gp-1/translate", json={"lang": "zh"}).json()["status"]
        if status == "done":
            break
        time.sleep(0.05)
    assert status == "done" and calls == ["zh"]
    view = client.get("/api/v2/report/gp-1?lang=zh").json()
    assert view["shown_lang"] == "zh" and view["card"]["verdict"] == "靠搜索赢" and "E1" in view["markdown"]
    assert client.get("/api/v2/report/gp-1").json()["shown_lang"] == "en"
    client.state["plan"] = "pro"
    assert client.get("/api/v2/report/gp-1/export?lang=zh").json()["markdown"].startswith("## 结论卡")


def test_chinese_translation_keeps_evidence_ids_and_confidence_codes():
    class FakeLLM:
        async def chat(self, sys, text, **k):
            if "JSON" in sys:
                return '{"verdict": "靠搜索赢", "verdict_confidence": "高", "actions": [{"action": "做一页", "confidence": "中"}]}'
            return "## 结论卡\nCreem 有 634 个自然关键词（置信度：高｜E3）"

    md = "## Verdict card\nCreem has 634 organic keywords (Confidence: High | E3)"
    card = {"verdict": "Win on search", "verdict_confidence": "high", "actions": [{"action": "Ship a page", "confidence": "medium"}]}
    out = asyncio.run(T.to_language(FakeLLM(), md, card, "zh"))
    assert "E3" in out["markdown"] and "置信度" in out["markdown"]
    assert out["card"]["verdict"] == "靠搜索赢"
    assert out["card"]["verdict_confidence"] == "high" and out["card"]["actions"][0]["confidence"] == "medium"


def test_chinese_translation_rejects_dropped_evidence_ids():
    class Dropper:
        async def chat(self, sys, text, **k):
            return "结论：没有证据编号"

    with pytest.raises(RuntimeError):
        asyncio.run(T._section(Dropper(), "Claim backed by E3 and E4", asyncio.Semaphore(1), "zh"))


def test_card_translation_retries_after_invalid_json():
    class Flaky:
        calls = 0

        async def chat(self, sys, text, **k):
            Flaky.calls += 1
            if Flaky.calls == 1:
                return '{"verdict": "引导"bolt.new pricing"流量", "actions": []}'
            return '{"verdict": "引导「bolt.new pricing」流量", "actions": []}'

    out = asyncio.run(T.translate_card(Flaky(), {"verdict": "Route 'bolt.new pricing' traffic", "actions": []}, "zh"))
    assert out["verdict"] == "引导「bolt.new pricing」流量" and Flaky.calls == 2


def test_chinese_translation_accepts_ids_right_after_chinese_text():
    assert T.faithful_zh("relevance 0.17 per E9 (E2, E8)", "相关性 0.17，来自E9（E2,E8）")


def test_card_translation_retries_when_actions_are_not_a_list():
    replies = iter(['{"verdict": "赢", "actions": 3}', '{"verdict": "赢", "actions": "abc"}',
                    '{"verdict": "赢", "actions": [{"action": "做"}, {"action": "改"}, {"action": "停"}]}'])

    class Bad:
        async def chat(self, sys, text, **k):
            return next(replies)

    card = {"verdict": "Win", "actions": [{"action": "Do"}, {"action": "Fix"}, {"action": "Stop"}]}
    assert asyncio.run(T.translate_card(Bad(), card, "zh"))["actions"][2]["action"] == "停"
