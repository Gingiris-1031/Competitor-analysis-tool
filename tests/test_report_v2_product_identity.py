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


def test_target_ignores_utm_only_query_params():
    tracked = service._entity("https://x.com/pricing?utm_source=a")
    bare = service._entity("https://x.com/pricing")

    assert tracked["page"] == bare["page"] == "https://x.com/pricing"
    assert service._target(tracked) == service._target(bare)


def test_entity_drops_known_tracking_params_but_keeps_other_params():
    entity = service._entity(
        "https://x.com/pricing?UTM_source=a&ref=home&gclid=click&fbclid=social&product=jira"
    )

    assert entity["page"] == "https://x.com/pricing?product=jira"


def test_entity_keeps_nontracking_query_params():
    entity = service._entity("https://x.com/pricing?product=jira")

    assert entity["page"] == "https://x.com/pricing?product=jira"
