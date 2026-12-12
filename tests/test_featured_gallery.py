from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

import app as app_module
from modules import featured_reports


EXPECTED_REPORT_IDS = ["gp-a349d6d2a7", "gp-c9215d1b9c", "gp-c087d1ce47"]


def test_gallery_api_lists_only_current_engine_reports():
    client = TestClient(app_module.app)
    en = client.get("/api/public-reports").json()["reports"]
    zh = client.get("/api/public-reports?lang=zh").json()["reports"]
    assert [r["id"] for r in en] == EXPECTED_REPORT_IDS
    assert [r["id"] for r in zh] == EXPECTED_REPORT_IDS
    assert en[0]["href"] == "/growth-plan.html?job=gp-a349d6d2a7&shared=1"
    assert zh[0]["href"].startswith("/zh/growth-plan.html?job=gp-a349d6d2a7&shared=1")
    assert en[1]["title"] == "Linear vs Atlassian (incl. Jira)"
    assert en[1]["href"] == "/growth-plan.html?job=gp-c9215d1b9c&shared=1"
    assert en[2]["title"] == "Vercel vs Netlify"
    assert en[2]["href"] == "/growth-plan.html?job=gp-c087d1ce47&shared=1"


def test_gallery_page_does_not_render_legacy_rows():
    legacy = [{"id": "legacy123", "product_name": "Old", "domain": "old.com", "category": "X", "created_at": "2026-11-01"}]
    with patch.object(app_module, "_public_reports_data", AsyncMock(return_value=legacy)):
        for path in ("/reports/", "/zh/reports/"):
            html = TestClient(app_module.app).get(path).text
            assert "legacy123" not in html
            assert html.count('class="report-card-ssr"') == len(EXPECTED_REPORT_IDS)
            assert all(f"job={report_id}&shared=1" in html for report_id in EXPECTED_REPORT_IDS)
            assert f'"numberOfItems": {len(EXPECTED_REPORT_IDS)}' in html


def test_legacy_report_page_shows_old_engine_notice():
    meta = {"product_name": "Old", "url": "https://old.com", "lang": "en"}
    with patch.object(app_module, "_lookup_report_meta", AsyncMock(return_value=meta)):
        en = app_module.asyncio.run(app_module._serve_report_shell("static/workspace.html", "legacy123", False))
        zh = app_module.asyncio.run(app_module._serve_report_shell("static/zh/workspace.html", "legacy123", True))
    assert 'id="legacy-report-notice"' in en.body.decode() and "earlier version" in en.body.decode()
    assert "旧版 AnyRival" in zh.body.decode()


def test_featured_reports_are_v2():
    assert [report["id"] for report in featured_reports.FEATURED] == EXPECTED_REPORT_IDS
