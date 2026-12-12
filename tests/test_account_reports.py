import asyncio
import json
import re
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

import app as app_module
from modules.report_v2 import service, translate

STATIC = Path(__file__).resolve().parent.parent / "static"
SPEC = {"kind": "plan", "lang": "en", "brand": {"name": "Acme", "url": "https://acme.com"},
        "competitors": [{"name": "Rival", "url": "https://rival.com"}]}


def _view(**kw):
    return {"status": "completed", "kind": "plan", "lang": "en", "sellable": True, "markdown": "# x", "score": 78,
            "product": {"name": "Acme", "url": "https://acme.com"},
            "competitors": [{"name": "Rival", "url": "https://rival.com"}], **kw}


class ReportListApiTest(unittest.TestCase):
    def test_account_list_passes_all_statuses_and_paging(self):
        rows = [{"id": "gp-0123456789"}] * 51
        with patch.object(app_module, "_extract_user", AsyncMock(return_value={"id": "u1"})), \
             patch.object(app_module, "list_user_reports", AsyncMock(return_value=rows)) as lst:
            r = TestClient(app_module.app).get("/api/v1/reports?all=1&offset=50&limit=50",
                                               headers={"Authorization": "Bearer t"})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["has_more"])
        self.assertEqual(len(r.json()["reports"]), 50)
        lst.assert_awaited_once_with("u1", limit=51, offset=50, all_statuses=True)

    def test_exactly_one_page_has_no_more(self):
        with patch.object(app_module, "_extract_user", AsyncMock(return_value={"id": "u1"})), \
             patch.object(app_module, "list_user_reports", AsyncMock(return_value=[{"id": "gp-0123456789"}] * 50)):
            r = TestClient(app_module.app).get("/api/v1/reports?all=1", headers={"Authorization": "Bearer t"})
        self.assertFalse(r.json()["has_more"])

    def test_workspace_list_stays_completed_only(self):
        with patch.object(app_module, "_extract_user", AsyncMock(return_value={"id": "u1"})), \
             patch.object(app_module, "list_user_reports", AsyncMock(return_value=[])) as lst:
            TestClient(app_module.app).get("/api/v1/reports", headers={"Authorization": "Bearer t"})
        lst.assert_awaited_once_with("u1", limit=51, offset=0, all_statuses=False)


class RerunSkipsCacheTest(unittest.TestCase):
    def test_rerun_never_serves_a_cached_copy(self):
        src = Path(app_module.__file__).read_text()
        self.assertIn('cached = None if body.get("rerun") else await report_v2.find_cached', src)


class FindOwnedTest(unittest.TestCase):
    def _run(self, rows, spec=SPEC):
        with patch("modules.insforge_client.find_report_v2", AsyncMock(return_value=rows)):
            return asyncio.run(service.find_owned(spec, "u1"))

    def test_delivered_report_is_offered_regardless_of_age(self):
        got = self._run([{"id": "gp-old", "created_at": "2026-12-10T14:31:53", "report": {"report_v2": _view()}}])
        self.assertEqual((got["job_id"], got["score"]), ("gp-old", 78))

    def test_locked_preview_is_offered(self):
        view = _view(status="locked", preview=True, sellable=False, markdown="")
        self.assertEqual(self._run([{"id": "gp-pre", "report": {"report_v2": view}}])["status"], "locked")

    def test_refunded_or_different_reports_are_not_offered(self):
        rows = [{"id": "a", "report": {"report_v2": _view(sellable=False, status="below_bar")}},
                {"id": "b", "report": {"report_v2": _view(lang="zh")}},
                {"id": "c", "report": {"report_v2": _view(competitors=[{"url": "https://other.com"}])}}]
        self.assertIsNone(self._run(rows))

    def test_repo_only_oss_diagnosis_is_offered(self):
        spec = {"kind": "oss", "lang": "en", "repo": "acme/acme", "brand": {"name": "Your project", "url": ""},
                "competitors": [{"name": "acme/acme", "url": "https://github.com/acme/acme"}]}
        view = _view(kind="oss", product={"name": "Your project", "url": ""},
                     competitors=[{"name": "acme/acme", "url": "https://github.com/acme/acme"}])
        with patch("modules.insforge_client.find_report_v2", AsyncMock(return_value=[{"id": "oa-1", "report": {"report_v2": view}}])) as f:
            got = asyncio.run(service.find_owned(spec, "u1"))
        self.assertEqual(got["job_id"], "oa-1")
        self.assertEqual(f.await_args.args[0], "")

    def test_quick_scans_are_never_blocked(self):
        self.assertIsNone(self._run([{"id": "x", "report": {"report_v2": _view()}}], {**SPEC, "kind": "scan"}))


class TranslateQuickTest(unittest.TestCase):
    QUICK = {"headline": "Acme trails Rival on search.", "points": [
        {"text": "Rival gets 3x the visits [E1].", "so_what": "Search is the gap.", "confidence": "medium",
         "evidence": ["E1"]}]}

    def _llm(self, reply):
        llm = AsyncMock()
        llm.chat = AsyncMock(return_value=json.dumps(reply, ensure_ascii=False))
        return llm

    def test_translates_and_keeps_evidence(self):
        llm = self._llm({"headline": "Acme 在搜索上落后 Rival。",
                         "points": [{"text": "Rival 的访问量是 Acme 的 3 倍 [E1]。", "so_what": "差距在搜索。"}]})
        out = asyncio.run(translate.translate_quick(llm, self.QUICK, "zh"))
        self.assertIn("[E1]", out["points"][0]["text"])
        self.assertEqual(out["points"][0]["evidence"], ["E1"])
        self.assertEqual(out["points"][0]["confidence"], "medium")

    def test_rejects_dropped_evidence_ids(self):
        llm = self._llm({"headline": "x", "points": [{"text": "Rival 的访问量更高。", "so_what": ""}]})
        with self.assertRaises(RuntimeError):
            asyncio.run(translate.translate_quick(llm, self.QUICK, "zh"))


class LiveTranslationTest(unittest.TestCase):
    def setUp(self):
        app_module._v2_live_tr.clear()

    def test_running_first_take_is_shown_in_page_language(self):
        view = {"status": "running", "lang": "en", "quick": {"headline": "hi", "points": [{"text": "a"}]}}

        async def go():
            with patch.object(app_module, "_translate_live_part",
                              AsyncMock(return_value={"headline": "你好", "points": [{"text": "甲"}]})):
                first = app_module._v2_live_in_lang("gp-1", view, "zh")
                await asyncio.sleep(0)
                return first, app_module._v2_live_in_lang("gp-1", view, "zh")

        first, second = asyncio.run(go())
        self.assertTrue(first["live_translating"])
        self.assertEqual(first["quick"]["headline"], "hi")
        self.assertEqual((second["quick"]["headline"], second["shown_lang"]), ("你好", "zh"))

    def test_failed_translation_is_retried(self):
        view = {"status": "running", "lang": "en", "quick": {"headline": "hi", "points": [{"text": "a"}]}}
        tr = AsyncMock(side_effect=[RuntimeError("llm"), {"headline": "你好", "points": [{"text": "甲"}]}])

        async def go():
            with patch.object(app_module, "_translate_live_part", tr):
                app_module._v2_live_in_lang("gp-3", view, "zh")
                await asyncio.sleep(0)
                app_module._v2_live_in_lang("gp-3", view, "zh")
                await asyncio.sleep(0)
                return app_module._v2_live_in_lang("gp-3", view, "zh")

        self.assertEqual(asyncio.run(go())["quick"]["headline"], "你好")
        self.assertEqual(tr.await_count, 2)

    def test_same_language_is_untouched(self):
        view = {"status": "running", "lang": "zh", "quick": {"points": [{"text": "a"}]}}
        self.assertIs(app_module._v2_live_in_lang("gp-2", view, "zh"), view)


class PagesTest(unittest.TestCase):
    def test_account_pages_list_reports(self):
        for page in ("account.html", "zh/account.html"):
            html = (STATIC / page).read_text()
            for needle in ('id="reports"', 'id="acct-reports"', 'id="acct-reports-more"', 'id="acct-afford"'):
                self.assertIn(needle, html, page)
        js = (STATIC / "js/account.js").read_text()
        self.assertIn("/api/v1/reports?all=1", js)
        self.assertRegex(js, r"\(gp\|ga\|qs\|oa\)")

    def test_rerun_guard_loaded_where_reports_start(self):
        for page in ("workspace.html", "growth-plan.html", "growth-audit.html"):
            for prefix in ("", "zh/"):
                self.assertIn("/js/rerun-guard.js", (STATIC / prefix / page).read_text(), prefix + page)

    def test_first_take_has_language_switch_keeping_job(self):
        for page, target in (("growth-plan.html", "/zh/growth-plan.html"), ("zh/growth-plan.html", "/growth-plan.html")):
            html = (STATIC / page).read_text()
            self.assertRegex(html, re.escape(f"sw.href = '{target}' + location.search + location.hash"))
            self.assertIn("renderQuick(d.quick, d)", html)

    def test_workspace_history_links_to_all_reports(self):
        self.assertIn("/account.html#reports", (STATIC / "js/app.js").read_text())


if __name__ == "__main__":
    unittest.main()


class InsforgeReportPageSize(unittest.IsolatedAsyncioTestCase):
    async def test_lookahead_row_is_not_capped_away(self):
        from modules import insforge_client
        seen = {}

        class Resp:
            status_code = 200
            def json(self):
                return []

        class Client:
            def __init__(self, *a, **k): pass
            async def __aenter__(self): return self
            async def __aexit__(self, *a): return False
            async def get(self, url, params=None, headers=None):
                seen.update(params)
                return Resp()

        with patch.object(insforge_client, "enabled", return_value=True), \
             patch.object(insforge_client.httpx, "AsyncClient", Client):
            await insforge_client.list_reports_for_user("u1", 51, all_statuses=True)
        self.assertEqual(51, seen["limit"])
