from pathlib import Path

from modules.report_v2 import service


def test_public_view_retains_scoped_product_pages():
    spec, error = service.validate({
        "own_url": "https://github.com/features/copilot",
        "own_name": "GitHub (incl. Copilot)",
        "competitor_urls": [{
            "url": "https://www.atlassian.com/software/jira",
            "name": "Atlassian (incl. Jira)",
        }],
        "lang": "en",
    })
    assert error is None
    job = {
        "status": "locked",
        "stage": "done",
        "spec": spec,
        "preview": True,
        "card": {},
        "resumes": 0,
    }

    view = service.public_view("gp-preview", job)

    assert view["product"]["page"] == "https://github.com/features/copilot"
    assert view["competitors"][0]["page"] == "https://www.atlassian.com/software/jira"


def test_growth_plan_unlock_specs_preserve_product_pages():
    root = Path(__file__).resolve().parents[1]
    for path in (root / "static/growth-plan.html", root / "static/zh/growth-plan.html"):
        text = path.read_text(encoding="utf-8")
        assert "own_url: d.product.page || d.product.url" in text
        assert "map(c => c.page || c.url).join(',')" in text
