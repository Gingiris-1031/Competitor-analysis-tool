from fastapi.testclient import TestClient

import app as app_module


def test_v2_report_routes_redirect_to_shared_growth_plan():
    client = TestClient(app_module.app)

    response = client.get(
        "/report/qs-abc123?utm_source=x&utm_content=y", follow_redirects=False
    )
    assert response.status_code == 302
    assert response.headers["location"] == (
        "/growth-plan.html?job=qs-abc123&shared=1&utm_source=x&utm_content=y"
    )

    response = client.get(
        "/report/oa-def123?lang=zh&job=other&shared=0&utm_source=x",
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert response.headers["location"] == (
        "/zh/growth-plan.html?job=oa-def123&shared=1&lang=zh&utm_source=x"
    )

    response = client.get("/zh/report/gp-abc123", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == (
        "/zh/growth-plan.html?job=gp-abc123&shared=1&lang=zh"
    )

    response = client.get("/report/ga-abc", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == "/share/audit/ga-abc"


def test_v2_alias_redirects_even_when_split_backend_marks_row_private(monkeypatch):
    from modules import supabase_client

    class Query:
        def __getattr__(self, name):
            return lambda *a, **k: self

        def execute(self):
            return type("R", (), {"data": [{"user_id": "owner", "is_public": False}]})()

    monkeypatch.setattr(supabase_client, "separate_data_backend", lambda: True)
    monkeypatch.setattr(supabase_client, "get_supabase", lambda: Query())
    client = TestClient(app_module.app)
    response = client.get("/report/qs-abc123", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == "/growth-plan.html?job=qs-abc123&shared=1"
    assert client.get("/api/report/qs-abc123").status_code == 403
