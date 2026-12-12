import unittest
from unittest.mock import AsyncMock, patch

import app
from modules import mcp_app


class McpReportAccessTests(unittest.IsolatedAsyncioTestCase):
    async def test_authenticated_owner_reads_markdown(self):
        app.jobs["mcp-test"] = {
            "user_id": "user-1",
            "status": "completed",
            "markdown": "# OpenMontage\n\n## OSS Growth Channel Attribution\nhttps://news.ycombinator.com/item?id=48616398",
        }
        try:
            with patch("modules.mcp_app._resolve_user", AsyncMock(return_value={"id": "user-1"})):
                result = await mcp_app.get_report_markdown("mcp-test")
        finally:
            app.jobs.pop("mcp-test", None)
        self.assertIn("markdown", result)
        self.assertIn("news.ycombinator.com", result["markdown"])

    async def test_unauthenticated_request_is_rejected(self):
        with patch("modules.mcp_app._resolve_user", AsyncMock(return_value=None)):
            result = await mcp_app.get_report_markdown("missing")
        self.assertEqual("AUTH_REQUIRED", result["error"])

    async def test_authenticated_non_owner_cannot_read_markdown(self):
        app.jobs["mcp-private"] = {
            "user_id": "owner-user",
            "status": "completed",
            "markdown": "# Private report",
        }
        try:
            with patch("modules.mcp_app._resolve_user", AsyncMock(return_value={"id": "other-user"})), \
                 patch("modules.insforge_client.get_report_record", AsyncMock(return_value=None)):
                result = await mcp_app.get_report_markdown("mcp-private")
        finally:
            app.jobs.pop("mcp-private", None)
        self.assertEqual("MARKDOWN_NOT_FOUND", result["error"])


class McpShareReportTests(unittest.IsolatedAsyncioTestCase):
    VIEW = {"status": "completed", "markdown": "# Plan", "lang": "en"}

    def _patches(self, view, plan="pro", saved=True):
        return (patch("modules.mcp_app._resolve_user", AsyncMock(return_value={"id": "user-1", "auth_type": "mcp_api_key"})),
                patch("modules.mcp_app._own_report_v2", AsyncMock(return_value=view)),
                patch("app._v2_plan_type", return_value=plan),
                patch("app._update_v2_extras", AsyncMock(return_value=saved)))

    async def test_owner_with_pro_gets_public_link(self):
        p1, p2, p3, p4 = self._patches(self.VIEW)
        with p1, p2, p3, p4 as update:
            result = await mcp_app.share_report("gp-abc")
        self.assertEqual({"shared": True, "url": "https://www.anyrival.com/growth-plan.html?job=gp-abc&shared=1"}, result)
        update.assert_awaited_once_with("gp-abc", shared=True)

    async def test_owner_with_pro_can_share_a_finished_quick_scan(self):
        view = {**self.VIEW, "kind": "scan"}
        p1, p2, p3, p4 = self._patches(view)
        with p1, p2, p3, p4 as update:
            result = await mcp_app.share_report("qs-abc")
        self.assertEqual({"shared": True, "url": "https://www.anyrival.com/growth-plan.html?job=qs-abc&shared=1"}, result)
        update.assert_awaited_once_with("qs-abc", shared=True)

    async def test_chinese_link_and_turning_off(self):
        p1, p2, p3, p4 = self._patches(self.VIEW, plan="starter")
        with p1, p2, p3, p4 as update:
            result = await mcp_app.share_report("gp-abc", enabled=False, lang="zh")
        self.assertEqual("https://www.anyrival.com/zh/growth-plan.html?job=gp-abc&shared=1", result["url"])
        self.assertFalse(result["shared"])
        update.assert_awaited_once_with("gp-abc", shared=False)

    async def test_free_plan_is_told_to_upgrade(self):
        p1, p2, p3, p4 = self._patches(self.VIEW, plan="starter")
        with p1, p2, p3, p4 as update:
            result = await mcp_app.share_report("gp-abc")
        self.assertEqual("PRO_REQUIRED", result["error"])
        self.assertIn("upgrade_url", result)
        update.assert_not_awaited()

    async def test_free_plan_cannot_share_a_quick_scan(self):
        view = {**self.VIEW, "kind": "scan"}
        p1, p2, p3, p4 = self._patches(view, plan="starter")
        with p1, p2, p3, p4 as update:
            result = await mcp_app.share_report("qs-abc")
        self.assertEqual("PRO_REQUIRED", result["error"])
        self.assertIn("upgrade_url", result)
        update.assert_not_awaited()

    async def test_below_bar_report_cannot_be_shared(self):
        p1, p2, p3, p4 = self._patches({**self.VIEW, "status": "below_bar"})
        with p1, p2, p3, p4 as update:
            result = await mcp_app.share_report("gp-abc")
        self.assertEqual("NOT_SHAREABLE", result["error"])
        update.assert_not_awaited()

    async def test_locked_quick_scan_preview_is_not_found(self):
        view = {**self.VIEW, "kind": "scan", "status": "locked"}
        p1, p2, p3, p4 = self._patches(view)
        with p1, p2, p3, p4 as update:
            result = await mcp_app.share_report("qs-abc")
        self.assertEqual("NOT_FOUND", result["error"])
        update.assert_not_awaited()

    async def test_someone_elses_or_unfinished_report_is_not_found(self):
        for view in (None, {"status": "running", "lang": "en"}):
            p1, p2, p3, p4 = self._patches(view)
            with p1, p2, p3, p4 as update:
                result = await mcp_app.share_report("gp-abc")
            self.assertEqual("NOT_FOUND", result["error"])
            update.assert_not_awaited()

    async def test_requires_key(self):
        with patch("modules.mcp_app._resolve_user", AsyncMock(return_value=None)):
            result = await mcp_app.share_report("gp-abc")
        self.assertEqual("AUTH_REQUIRED", result["error"])


if __name__ == "__main__":
    unittest.main()
