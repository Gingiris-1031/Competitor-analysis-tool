import html
import json
import re
from pathlib import Path

from scripts import build_competitor_pages, build_pseo


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data/pseo/competitor_pages.json"


def _products():
    return json.loads(DATA.read_text(encoding="utf-8"))


def _schemas(document):
    blocks = re.findall(
        r'<script type="application/ld\+json">(.*?)</script>',
        document,
        flags=re.S,
    )
    return [json.loads(block) for block in blocks]


def _table_rows(table):
    rows = re.findall(r"<tr>(.*?)</tr>", table, flags=re.S)
    return [
        re.findall(r"<t[hd]\b[^>]*>(.*?)</t[hd]>", row, flags=re.S)
        for row in rows
        if 'colspan="6"' not in row
    ]


def _cell_text(cell):
    return html.unescape(re.sub(r"<[^>]+>", "", cell))


def test_build_quality_gate_has_no_problems():
    result = build_competitor_pages.build(write=False)

    assert result["problems"] == []
    assert result["pages"] == 5
    assert result["indexable"] == 0
    assert result["min_words"] >= build_competitor_pages.MIN_WORDS
    assert result["worst_similarity"][0] <= build_competitor_pages.MAX_SIMILARITY


def test_sample_pages_are_noindex_and_excluded_from_sitemaps():
    sitemap_text = "\n".join(
        path.read_text(encoding="utf-8")
        for path in (ROOT / "static").glob("sitemap*.xml")
    )

    for product in _products():
        document = (ROOT / "static/competitors" / f"{product['slug']}.html").read_text(
            encoding="utf-8"
        )
        assert '<meta name="robots" content="noindex,follow">' in document
        assert f"/competitors/{product['slug']}.html" not in sitemap_text


def test_faq_json_ld_answers_are_visible_verbatim():
    for product in _products():
        document = (ROOT / "static/competitors" / f"{product['slug']}.html").read_text(
            encoding="utf-8"
        )
        visible = build_pseo.visible_text(document)
        faq = next(schema for schema in _schemas(document) if schema["@type"] == "FAQPage")

        assert len(faq["mainEntity"]) == 3
        for item in faq["mainEntity"]:
            answer = item["acceptedAnswer"]["text"]
            assert answer in visible


def test_alternative_table_traffic_and_shared_keyword_counts_match_source():
    for product in _products():
        document = (ROOT / "static/competitors" / f"{product['slug']}.html").read_text(
            encoding="utf-8"
        )
        table = re.search(
            r'<table class="alternatives-table"[^>]*>(.*?)</table>',
            document,
            flags=re.S,
        ).group(1)
        rows = _table_rows(table)[1:]

        assert len(rows) == len(product["competitors"])
        for row, competitor in zip(rows, product["competitors"]):
            cells = [_cell_text(cell) for cell in row]
            assert build_competitor_pages.fmt(competitor["etv"]) == cells[3]
            assert build_competitor_pages.fmt(competitor["shared_keywords"]) == cells[4]
