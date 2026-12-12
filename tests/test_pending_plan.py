import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
APP_JS = (ROOT / "static/js/app.js").read_text(encoding="utf-8")


class PendingPlanTests(unittest.TestCase):
    def test_restore_keeps_valid_plan_and_respects_current_url(self):
        save_start = APP_JS.index("function _savePendingPlan() {")
        restore_start = APP_JS.index("function _restorePendingPlan() {")
        save_body = APP_JS[save_start:restore_start]
        body = APP_JS[restore_start:].split("\n}\n", 1)[0]

        self.assertNotRegex(
            body,
            r"raw = localStorage\.getItem\([^\n]+\);\s*\n\s*localStorage\.removeItem",
        )
        self.assertIn("page: location.pathname + location.search", save_body)
        self.assertIn("Date.now() - p.at > 30 * 60 * 1000", body)
        url_only_start = body.index("if (!p.competitors) {")
        url_only_end = body.index("if (!compInput) return false;", url_only_start)
        url_only_branch = body[url_only_start:url_only_end]
        self.assertIn(
            "if (!currentUrl) { urlInput.value = p.url; _syncUrlPrefix(); }",
            url_only_branch,
        )
        self.assertIn("if (p.page !== location.pathname + location.search) return false;", body)
        self.assertIn("normalizeUrl(currentUrl) !== savedUrl", body)
        mismatch_start = body.index("if (currentUrl && normalizeUrl(currentUrl) !== savedUrl)")
        page_gate = body.index(
            "if (p.page !== location.pathname + location.search) return false;",
            mismatch_start,
        )
        url_override = body.index("urlInput.value = p.url;", mismatch_start)
        self.assertLess(page_gate, url_override)
        self.assertIn("localStorage.removeItem(_PENDING_PLAN_KEY);", body)

    def test_restore_follows_query_prefill_and_precedes_suggestions(self):
        prefill = APP_JS.index("mainUrlInput.value = requestedUrl.slice")
        restore = APP_JS.index("if (_restorePendingPlan())")
        suggest = APP_JS.index("suggestCompetitors(mainUrlInput.value)", restore)

        self.assertLess(prefill, restore)
        self.assertLess(restore, suggest)

    def test_start_analysis_clears_plan_only_after_auth_gate(self):
        start = APP_JS.index("async function startAnalysis() {")
        end = APP_JS.index("\nfunction _beginProgress", start)
        body = APP_JS[start:end]

        auth_gate = body.index("if (window._analookAuth && !window._analookAuth.user)")
        auth_return = body.index("return;", auth_gate)
        remove_plan = body.index("localStorage.removeItem(_PENDING_PLAN_KEY)")
        read_url = body.index("const rawUrl =")

        self.assertGreater(remove_plan, auth_return)
        self.assertLess(remove_plan, read_url)
        self.assertRegex(body, re.compile(r"try\s*\{\s*localStorage\.removeItem\(_PENDING_PLAN_KEY\)"))


if __name__ == "__main__":
    unittest.main()
