"""Build the reviewed-gated competitor-alternatives sample pages.

  python3 scripts/build_competitor_pages.py          # write static/competitors/{slug}.html
  python3 scripts/build_competitor_pages.py --check  # quality gate only, writes nothing
"""
import argparse
import html
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts.build_pseo import (  # noqa: E402
    MAX_SIMILARITY,
    MIN_WORDS,
    SAMPLE,
    SITE,
    cta_form,
    fmt,
    ld,
    month_name,
    page,
    similarity,
    words,
)

DATA = ROOT / "data/pseo/competitor_pages.json"
OUTPUT = ROOT / "static/competitors"
REQUIRED_COMPETITOR_FIELDS = (
    "how_it_differs",
    "starting_price",
    "pricing_url",
    "checked_at",
)
CTA_NOTE = (
    f'Free · no card · 30 credits on signup · '
    f'<a href="{SAMPLE}">See a full growth plan →</a>'
)
e = html.escape


def _percent_change(current, previous):
    if not previous:
        return None
    return round((current - previous) / previous * 100)


def _signed_percent(value):
    return "n/a" if value is None else f"{value:+d}%"


def _path(url):
    return urlsplit(url).path or "/"


def _valid_url(value):
    parsed = urlsplit(value or "")
    return parsed.scheme == "https" and bool(parsed.netloc)


def validate(entries):
    problems = []
    if not isinstance(entries, list):
        return ["competitor data must be a list"]

    for entry in entries:
        slug = entry.get("slug", "<unknown>")
        for field in ("slug", "name", "domain", "collected_at", "overview", "history"):
            if entry.get(field) in (None, "", []):
                problems.append(f"{slug}: missing {field}")
        competitors = entry.get("competitors") or []
        if not 3 <= len(competitors) <= 5:
            problems.append(f"{slug}: needs 3-5 competitors")
        if not entry.get("history"):
            problems.append(f"{slug}: missing history rows")

        for index, competitor in enumerate(competitors, start=1):
            label = competitor.get("name") or f"competitor {index}"
            for field in REQUIRED_COMPETITOR_FIELDS:
                if competitor.get(field) in (None, ""):
                    problems.append(f"{slug}/{label}: missing {field}")
            difference = competitor.get("how_it_differs") or ""
            if len(re.findall(r"\b[\w’'-]+\b", difference)) > 25:
                problems.append(f"{slug}/{label}: how_it_differs exceeds 25 words")
            if competitor.get("checked_at") != "2026-12-12":
                problems.append(f"{slug}/{label}: checked_at must be 2026-12-12")
            if competitor.get("pricing_url") and not _valid_url(competitor["pricing_url"]):
                problems.append(f"{slug}/{label}: pricing_url must be an https URL")

    return problems


def competitor_page(product):
    slug = product["slug"]
    name = product["name"]
    canonical = f"{SITE}/competitors/{slug}.html"
    title = f"{name} alternatives & competitors (December 2026)"
    desc = (
        f"Compare {name} alternatives using official pricing and US Google "
        "traffic estimates collected by DataForSEO Labs."
    )
    competitors = product.get("competitors") or []
    history = product.get("history") or []
    top_pages = product.get("top_pages") or []
    serp_competitors = product.get("serp_competitors") or []
    closest = max(competitors, key=lambda row: row.get("shared_keywords") or 0, default={})
    most_traffic = max(competitors, key=lambda row: row.get("etv") or 0, default={})
    latest = history[0] if history else {}
    prior = history[-1] if history else {}
    category_label = product.get("category", "product category").replace("-", " ")
    search_leader = max(
        serp_competitors,
        key=lambda row: row.get("intersections") or 0,
        default={},
    )
    top_page = top_pages[0] if top_pages else {}
    closest_query = (closest.get("top_shared") or [{}])[0].get("keyword", "—")
    query_names = [
        sample.get("keyword")
        for competitor in competitors
        for sample in (competitor.get("top_shared") or [])[:1]
        if sample.get("keyword")
    ]
    alternative_names = ", ".join(competitor.get("name", "") for competitor in competitors)

    findings = [
        (
            f'Closest alternative by shared Google keywords: '
            f'<strong>{e(closest.get("name", "Not listed"))}</strong> '
            f'({fmt(closest.get("shared_keywords"))}).'
        ),
        (
            f'The alternative with the most US organic traffic is '
            f'<strong>{e(most_traffic.get("name", "Not listed"))}</strong> '
            f'({fmt(most_traffic.get("etv"))} estimated visits/month).'
            + (
                f' {e(most_traffic["note"])}'
                if most_traffic.get("note")
                else ""
            )
        ),
        (
            f"{e(name)} received {fmt(latest.get('etv'))} estimated US organic "
            f"visits in Nov 2026 versus {fmt(prior.get('etv'))} in Nov 2025 "
            f"({_signed_percent(_percent_change(latest.get('etv', 0), prior.get('etv', 0)))})."
        ),
    ]

    body = [
        f"<h1>{e(title)}</h1>",
        (
            f'<p class="lede">DataForSEO Labs estimates for {e(name)} on Google US in English, '
            f'collected {e(product["collected_at"])}.</p>'
        ),
        '<section class="notice" aria-labelledby="key-findings">',
        '<h2 id="key-findings" style="margin:0 0 8px">Key findings</h2>',
        "<ul>",
        *(f"<li>{item}</li>" for item in findings),
        "</ul>",
        "</section>",
        cta_form(
            "hero",
            f"Compare {e(name)} with your product: enter your website.",
            "Analyze a competitor",
            CTA_NOTE,
        ),
        (
            '<p>These five products were selected by AnyRival editors from the same '
            'product category. Shared Google keywords show ranking overlap, not feature '
            'equivalence; use each product description to assess how its workflow differs. '
            'A domain-level traffic estimate can include pages beyond the core product, '
            'so read any note shown with an alternative.</p>'
        ),
        f"<h2>{e(name)} alternatives compared</h2>",
        '<div style="overflow-x:auto"><table class="alternatives-table" style="min-width:760px">',
        (
            "<thead><tr><th>Alternative</th><th>How it differs</th><th>Starting price</th>"
            f"<th>US organic traffic / mo</th><th>Keywords shared with {e(name)}</th>"
            "<th>Top shared keyword</th></tr></thead><tbody>"
        ),
    ]

    for competitor in competitors:
        domain = competitor.get("domain", "")
        price_url = competitor.get("pricing_url", "")
        top_shared = competitor.get("top_shared") or []
        keyword = top_shared[0].get("keyword") if top_shared else "—"
        body.append(
            "<tr>"
            f'<th scope="row"><a href="https://{e(domain)}" target="_blank" rel="noopener">{e(competitor.get("name", ""))}</a></th>'
            f"<td>{e(competitor.get('how_it_differs', ''))}</td>"
            f'<td><a href="{e(price_url)}" target="_blank" rel="noopener">{e(competitor.get("starting_price", "Not listed"))}</a>'
            f'<small class="src">Checked {e(competitor.get("checked_at", ""))}</small></td>'
            f'<td class="num">{fmt(competitor.get("etv"))}</td>'
            f'<td class="num">{fmt(competitor.get("shared_keywords"))}</td>'
            f"<td>{e(keyword)}</td></tr>"
        )
        if top_shared:
            examples = " · ".join(
                (
                    f'“{e(query.get("keyword", "—"))}” '
                    f'({fmt(query.get("volume"))} searches/mo; source position pair '
                    f'{fmt(query.get("pos_a"))}/{fmt(query.get("pos_b"))})'
                )
                for query in top_shared
            )
            body.append(
                f'<tr><td colspan="6"><small class="src">Supplied shared-query examples '
                f'for {e(competitor.get("name", ""))}: {examples}. The provider’s position '
                'pair is shown as supplied; it is not a product-fit score.</small></td></tr>'
            )
        if competitor.get("note"):
            body.append(
                f'<tr><td colspan="6"><small class="src">Note: {e(competitor["note"])}</small></td></tr>'
            )
    body.extend([
        "</tbody></table></div>",
        "<h3>Alternative profiles from the supplied snapshot</h3>",
    ])
    for competitor in competitors:
        samples = competitor.get("top_shared") or []
        volumes = [sample.get("volume") for sample in samples if sample.get("volume") is not None]
        volume_range = (
            f'{fmt(min(volumes))}–{fmt(max(volumes))} monthly searches'
            if volumes
            else "no query-volume range listed"
        )
        sample_terms = ", ".join(
            f'“{e(sample.get("keyword", "—"))}”'
            for sample in samples[:3]
        ) or "no shared-query sample listed"
        body.append(
            f'<p><strong>{e(competitor.get("name", ""))}</strong> has '
            f'{fmt(competitor.get("etv"))} estimated US visits per month and '
            f'{fmt(competitor.get("keywords"))} ranking keywords in the supplied '
            f'domain snapshot; {fmt(competitor.get("shared_keywords"))} are shared '
            f'with {e(name)}. Its {len(samples)} query examples span {volume_range}, '
            f'including {sample_terms}. Officially, the product focuses on '
            f'{e(competitor.get("how_it_differs", ""))} These figures describe search '
            'overlap and product scope separately; they do not show that the tools are '
            'interchangeable or rank for the same reasons.</p>'
        )
    body.extend([
        (
            '<p>The traffic and keyword columns describe each alternative’s domain in '
            'the US Google index, while the starting price is copied from official '
            'pricing information and may use a different billing unit, such as a seat, '
            'ticket allowance, or usage. These figures help frame a comparison; they do '
            'not establish which product is the best fit for a particular team.</p>'
        ),
        f"<h2>{e(name)}'s Google traffic, last 13 months</h2>",
        "<table><thead><tr><th>Month</th><th>Est. visits</th><th>Ranking keywords</th></tr></thead><tbody>",
    ])
    for row in reversed(history):
        body.append(
            f'<tr><td>{e(month_name(row["month"]))}</td>'
            f'<td class="num">{fmt(row.get("etv"))}</td>'
            f'<td class="num">{fmt(row.get("keywords"))}</td></tr>'
        )
    body.extend([
        "</tbody></table>",
        (
            f'<p>From Nov 2025 to Nov 2026, estimated visits changed '
            f'{_signed_percent(_percent_change(latest.get("etv", 0), prior.get("etv", 0)))} '
            f'({fmt(prior.get("etv"))} to {fmt(latest.get("etv"))}), while ranking '
            f'keywords changed {_signed_percent(_percent_change(latest.get("keywords", 0), prior.get("keywords", 0)))} '
            f'({fmt(prior.get("keywords"))} to {fmt(latest.get("keywords"))}).</p>'
        ),
        (
            (
                f'<p>Across this interval, {e(name)} gained estimated visits while its '
                'ranking-keyword count fell; the traffic estimate and keyword footprint '
                'therefore moved in opposite directions.</p>'
            )
            if latest.get("etv", 0) > prior.get("etv", 0)
            and latest.get("keywords", 0) < prior.get("keywords", 0)
            else (
                f'<p>Across this interval, both the estimated visits and the ranking-keyword '
                f'count for {e(name)} were lower in Nov 2026 than in Nov 2025.</p>'
                if latest.get("etv", 0) < prior.get("etv", 0)
                and latest.get("keywords", 0) < prior.get("keywords", 0)
                else (
                    f'<p>The two Nov-to-Nov measures for {e(name)} did not move in the same '
                    'direction; review both columns rather than treating one as a substitute '
                    'for the other.</p>'
                )
            )
        ),
        f"<h2>Where {e(name)}'s Google traffic lands</h2>",
        (
            f'<p>The supplied top URLs for {e(name)} are listed by path and host; '
            f'the first entry is <code>{e(_path(top_pages[0]["url"]))}</code> on '
            f'{e(urlsplit(top_pages[0]["url"]).netloc)}.</p>'
            if top_pages
            else f"<p>No top-page URLs were supplied for {e(name)}.</p>"
        ),
        "<table><thead><tr><th>URL path</th><th>Est. visits</th><th>Keywords</th></tr></thead><tbody>",
    ])
    for row in top_pages:
        body.append(
            f'<tr><td><code>{e(_path(row["url"]))}</code>'
            f'<small class="src">{e(urlsplit(row["url"]).netloc)}</small></td>'
            f'<td class="num">{fmt(row.get("etv"))}</td>'
            f'<td class="num">{fmt(row.get("keywords"))}</td></tr>'
        )
    body.append("</tbody></table>")
    if top_pages:
        total_etv = sum(row.get("etv") or 0 for row in top_pages)
        first_etv = top_pages[0].get("etv") or 0
        share = f"{first_etv / total_etv * 100:.1f}%" if total_etv else "n/a"
        body.append(
            f'<p>The top listed page, <code>{e(_path(top_pages[0]["url"]))}</code>, '
            f'accounts for {share} of the combined ETV across {len(top_pages)} listed '
            f'pages ({fmt(first_etv)} of {fmt(total_etv)} estimated visits).</p>'
        )
    else:
        body.append("<p>No top-page rows were supplied for this domain.</p>")
    body.extend([
        f"<h2>Who {e(name)} actually competes with on Google</h2>",
        (
            '<p>These domains rank for some of the same Google queries as the target. '
            'Many are content publishers or tutorial sites rather than product alternatives, '
            'so this search overlap should not be read as a product-market map.</p>'
        ),
        "<table><thead><tr><th>Domain</th><th>Shared keywords (intersections)</th><th>Average position</th></tr></thead><tbody>",
    ])
    for row in serp_competitors:
        body.append(
            f'<tr><td>{e(row.get("domain", ""))}</td>'
            f'<td class="num">{fmt(row.get("intersections"))}</td>'
            f'<td class="num">{round(row.get("avg_position") or 0)}</td></tr>'
        )
    body.extend([
        "</tbody></table>",
        (
            (
                f'<p>The largest shared-query intersection in this sample is '
                f'{e(max(serp_competitors, key=lambda row: row.get("intersections") or 0)["domain"])} '
                f'({fmt(max(serp_competitors, key=lambda row: row.get("intersections") or 0).get("intersections"))} '
                'queries). The strongest average position belongs to '
                f'{e(min(serp_competitors, key=lambda row: row.get("avg_position") or float("inf"))["domain"])} '
                f'({round(min(serp_competitors, key=lambda row: row.get("avg_position") or float("inf")).get("avg_position") or 0)}). '
                'These are search-result relationships, not evidence of equivalent products.</p>'
            )
            if serp_competitors else
            "<p>No SERP competitor rows were supplied for this domain.</p>"
        ),
        "<h2>Methodology</h2>",
        (
            f'<p>Source: DataForSEO Labs, Google US, English, collected 2026-12-12. '
            f'The {e(name)} record spans {len(history)} monthly rows and includes '
            f'{len(top_pages)} listed URLs plus {len(serp_competitors)} SERP domains; '
            f'the largest listed intersection is {e(search_leader.get("domain", "not listed"))}.</p>'
        ),
        (
            '<p>ETV means estimated monthly organic visits based on ranking position × '
            'search volume. It is a third-party estimate, not analytics.</p>'
        ),
        (
            f'<p>AnyRival editors selected {e(alternative_names)} from the same '
            f'{e(category_label)} category. Their search overlap is separate from '
            f'product fit: {e(closest.get("name", "the closest alternative"))} shares '
            f'the most keywords with {e(name)}, while the first shared term is '
            f'“{e(closest_query)}”.</p>'
        ),
        (
            f'<p>Starting prices link to official pricing information, with each '
            f'competitor’s <code>checked_at</code> date shown in the table (2026-12-12 '
            f'for this sample). Prices may be seat-based, ticket-based, or usage-based. '
            f'The supplied first shared-query examples for {e(name)} include '
            f'{", ".join(f"“{e(query)}”" for query in query_names)}.</p>'
        ),
        "<h2>Frequently asked questions</h2>",
    ])

    note = most_traffic.get("note")
    faq = [
        (
            f"What are the best {name} alternatives?",
            (
                f"{closest.get('name', 'Not listed')} is closest by shared Google keywords "
                f"({fmt(closest.get('shared_keywords'))}); one supplied query is "
                f"“{closest_query}”. The editor-picked alternatives are {alternative_names}. "
                "Query overlap is not a feature ranking; compare official product descriptions "
                "and pricing for workflow fit."
            ),
        ),
        (
            f"Which {name} competitor gets the most Google traffic?",
            (
                f"{most_traffic.get('name', 'Not listed')} has the highest estimated US "
                f"organic traffic at {fmt(most_traffic.get('etv'))} visits per month, "
                f"with {fmt(most_traffic.get('keywords'))} ranking keywords. "
                f"{name}'s top listed page is {_path(top_page['url']) if top_page else 'not listed'}; "
                "domain estimates can include pages beyond the core product."
                + (f" Supplied note: {note}" if note else "")
            ),
        ),
        (
            "How was this data collected?",
            (
                "DataForSEO Labs estimates were collected for Google US in English on "
                f"2026-12-12. For {name}, estimated visits changed "
                f"{_signed_percent(_percent_change(latest.get('etv', 0), prior.get('etv', 0)))} "
                f"and ranking keywords changed "
                f"{_signed_percent(_percent_change(latest.get('keywords', 0), prior.get('keywords', 0)))}. "
                f"ETV uses ranking position and search volume, not analytics. "
                f"The closest alternative is {closest.get('name', 'not listed')} and "
                f"the strongest SERP intersection is {search_leader.get('domain', 'not listed')}. "
                "Prices link to official information checked on the recorded date."
            ),
        ),
    ]
    for question, answer in faq:
        body.extend([
            f"<h3>{e(question)}</h3>",
            f"<p>{e(answer)}</p>",
        ])
    body.append(
        cta_form(
            "end",
            f"Compare {e(name)} with your product: enter your website.",
            "Analyze a competitor",
            CTA_NOTE,
        )
    )

    schemas = [
        {
            "@context": "https://schema.org",
            "@type": "Article",
            "headline": title,
            "datePublished": product["collected_at"],
            "dateModified": product["collected_at"],
            "author": {"@type": "Organization", "name": "AnyRival", "url": SITE},
            "publisher": {"@type": "Organization", "name": "AnyRival", "url": SITE},
            "mainEntityOfPage": canonical,
        },
        {
            "@context": "https://schema.org",
            "@type": "ItemList",
            "itemListElement": [
                {
                    "@type": "ListItem",
                    "position": index,
                    "name": competitor["name"],
                    "url": f"https://{competitor['domain']}",
                }
                for index, competitor in enumerate(competitors, start=1)
            ],
        },
        {
            "@context": "https://schema.org",
            "@type": "FAQPage",
            "mainEntity": [
                {
                    "@type": "Question",
                    "name": question,
                    "acceptedAnswer": {"@type": "Answer", "text": answer},
                }
                for question, answer in faq
            ],
        },
        {
            "@context": "https://schema.org",
            "@type": "BreadcrumbList",
            "itemListElement": [
                {"@type": "ListItem", "position": 1, "name": "Home", "item": f"{SITE}/"},
                {"@type": "ListItem", "position": 2, "name": "Reports", "item": f"{SITE}/reports/"},
                {"@type": "ListItem", "position": 3, "name": title, "item": canonical},
            ],
        },
    ]
    return page(
        f"competitors/{slug}.html",
        title,
        desc,
        canonical,
        "\n".join(body),
        schemas,
        "competitors",
        bool(product.get("reviewed_by")),
    )


def build_pages(entries):
    problems = validate(entries)
    documents = {}
    word_counts = {}

    for product in entries if isinstance(entries, list) else []:
        if not all(product.get(field) for field in ("slug", "name", "domain", "collected_at")):
            continue
        rel = f"competitors/{product['slug']}.html"
        document = competitor_page(product)
        documents[rel] = document
        count = len(words(document))
        word_counts[product["slug"]] = count
        if count < MIN_WORDS:
            problems.append(f"static/{rel}: {count} words < {MIN_WORDS}")

    worst = (0.0, "", "")
    rels = list(documents)
    for index, first in enumerate(rels):
        for second in rels[index + 1:]:
            score = similarity(documents[first], documents[second])
            if score > worst[0]:
                worst = (score, first, second)
            if score > MAX_SIMILARITY:
                problems.append(
                    f"static/{first} vs static/{second}: similarity {score:.2f} > {MAX_SIMILARITY}"
                )
    return documents, problems, word_counts, worst


def build(write=True):
    entries = json.loads(DATA.read_text(encoding="utf-8"))
    documents, problems, word_counts, worst = build_pages(entries)
    if write and not problems:
        OUTPUT.mkdir(parents=True, exist_ok=True)
        for rel, document in documents.items():
            (ROOT / "static" / rel).write_text(document, encoding="utf-8")
    return {
        "problems": problems,
        "pages": len(documents),
        "word_counts": word_counts,
        "min_words": min(word_counts.values(), default=0),
        "worst_similarity": worst,
        "indexable": sum(bool(product.get("reviewed_by")) for product in entries),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    result = build(write=not parser.parse_args().check)
    print(json.dumps(result, indent=2, default=str))
    sys.exit(1 if result["problems"] else 0)
