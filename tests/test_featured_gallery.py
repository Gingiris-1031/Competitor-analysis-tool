from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

import app as app_module
from modules import featured_reports


def test_gallery_api_lists_only_current_engine_reports():
    client = TestClient(app_module.app)
    en = client.get("/api/public-reports").json()["reports"]
    zh = client.get("/api/public-reports?lang=zh").json()["reports"]
    assert en and all(r["id"].startswith(("gp-", "ga-", "oa-")) for r in en)
    assert en[0]["href"] == "/growth-plan.html?job=gp-a349d6d2a7&shared=1"
    assert zh[0]["href"].startswith("/zh/growth-plan.html?job=gp-a349d6d2a7&shared=1")


def test_gallery_page_does_not_render_legacy_rows():
    legacy = [{"id": "legacy123", "product_name": "Old", "domain": "old.com", "category": "X", "created_at": "2026-11-01"}]
    with patch.object(app_module, "_public_reports_data", AsyncMock(return_value=legacy)):
        for path in ("/reports/", "/zh/reports/"):
            html = TestClient(app_module.app).get(path).text
            assert "legacy123" not in html
            assert "gp-a349d6d2a7" in html


def test_legacy_report_page_shows_old_engine_notice():
    meta = {"product_name": "Old", "url": "https://old.com", "lang": "en"}
    with patch.object(app_module, "_lookup_report_meta", AsyncMock(return_value=meta)):
        en = app_module.asyncio.run(app_module._serve_report_shell("static/workspace.html", "legacy123", False))
        zh = app_module.asyncio.run(app_module._serve_report_shell("static/zh/workspace.html", "legacy123", True))
    assert 'id="legacy-report-notice"' in en.body.decode() and "earlier version" in en.body.decode()
    assert "旧版 AnyRival" in zh.body.decode()


def test_featured_reports_are_v2():
    assert all(r["id"].startswith(("gp-", "ga-", "oa-")) for r in featured_reports.FEATURED)
