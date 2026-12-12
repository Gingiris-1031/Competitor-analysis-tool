from modules.report_v2 import service


def _spec():
    return {
        "kind": "plan",
        "lang": "en",
        "brand": {
            "name": "GitHub (incl. Copilot)",
            "url": "https://github.com",
            "page": "https://github.com/features/copilot",
        },
        "competitors": [{
            "name": "Atlassian (incl. Jira)",
            "url": "https://www.atlassian.com",
            "page": "https://www.atlassian.com/software/jira",
        }],
    }


def _view(spec, *, status="completed", preview=False):
    return {
        "kind": "plan",
        "lang": "en",
        "sellable": status == "completed",
        "markdown": "# Report",
        "status": status,
        "preview": preview,
        "product": dict(spec["brand"]),
        "competitors": [dict(c) for c in spec["competitors"]],
    }


def test_same_report_requires_the_same_brand_and_competitor_pages():
    spec = _spec()
    view = _view(spec)

    assert service.same_report(view, spec)
    other_brand_page = {
        **spec,
        "brand": {**spec["brand"], "page": "https://github.com/features/issues"},
    }
    other_competitor_page = {
        **spec,
        "competitors": [{**spec["competitors"][0], "page": "https://www.atlassian.com/jira"}],
    }
    assert not service.same_report(view, other_brand_page)
    assert not service.same_report(view, other_competitor_page)


def test_unlockable_requires_the_same_brand_and_competitor_pages():
    spec = _spec()
    view = _view(spec, status="locked", preview=True)

    assert service.unlockable(view, spec)
    other_brand_page = {
        **spec,
        "brand": {**spec["brand"], "page": "https://github.com/features/issues"},
    }
    other_competitor_page = {
        **spec,
        "competitors": [{**spec["competitors"][0], "page": "https://www.atlassian.com/jira"}],
    }
    assert not service.unlockable(view, other_brand_page)
    assert not service.unlockable(view, other_competitor_page)


def test_page_less_legacy_views_match_page_less_specs():
    spec = _spec()
    spec["brand"].pop("page")
    spec["competitors"][0].pop("page")
    view = _view(spec)

    assert service.same_report(view, spec)
    view.update(status="locked", preview=True, sellable=False)
    assert service.unlockable(view, spec)
