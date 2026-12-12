"""Build the pSEO batch-1 pages from data/pseo/companies.json.

  python3 scripts/build_pseo.py          # writes static/reports/{slug}.html, static/lists/{cat}.html, sitemaps
  python3 scripts/build_pseo.py --check  # quality gate only, writes nothing

A company page is indexable only after a person has reviewed its growth observations
(`reviewed_by` set in the data file). Until then it is built with noindex and left out of the sitemaps.
"""
import argparse
import html
import json
import re
import sys
from difflib import SequenceMatcher
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import site_chrome  # noqa: E402

DATA = ROOT / "data/pseo/companies.json"
ANALYSIS = ROOT / "data/pseo/analysis.json"
SITE = "https://www.anyrival.com"
TEARDOWN_SLUGS = ("cursor", "linear", "vercel")
LEGACY_TEARDOWN_SLUGS = ("cursor",)
SAMPLE = "/growth-plan.html?job=gp-a349d6d2a7&amp;shared=1"
CATEGORIES = {
    "ai-coding-tools": ("AI coding tools", "AI app builders and coding assistants"),
    "developer-infrastructure": ("Developer infrastructure", "hosting, databases and auth for developers"),
    "productivity-collaboration": ("Productivity and collaboration tools", "workspace, planning and scheduling tools"),
    "ai-automation": ("AI automation tools", "workflow automation and LLM app builders"),
    "product-analytics": ("Product analytics tools", "product, web and session analytics"),
    "website-builders-design": ("Website builders and design tools", "site builders and design tools"),
}
EXTRA_DOMAINS = {"Calendly": "calendly.com"}
PSEO_HUB_START = "<!-- PSEO-HUB:START -->"
PSEO_HUB_END = "<!-- PSEO-HUB:END -->"
# Current-engine full plans for a company, added once a rerun passes the quality gate.
FULL_PLANS: dict[str, tuple[str, str]] = {}
MIN_WORDS, MAX_SIMILARITY, MIN_UNIQUE = 800, 0.70, 3

e = html.escape


def domain(u: str) -> str:
    return re.sub(r"^https?://(www\.)?", "", u).split("/")[0]


def fmt(n) -> str:
    return f"{n:,.0f}" if isinstance(n, (int, float)) else "n/a"


def pct(a, b):
    return None if not a or b is None else round((b - a) / a * 100)


def signed(p) -> str:
    return "n/a" if p is None else f"{p:+d}%"


def month_name(m: str) -> str:
    y, mo = m.split("-")[:2]
    return ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][int(mo) - 1] + " " + y


def best_ph(c):
    ranked = [p for p in (c.get("product_hunt") or []) if p.get("rank")]
    return min(ranked, key=lambda p: (p["rank"], -p.get("votes", 0))) if ranked else None


def trend(c):
    h = c["traffic"].get("history") or []
    if len(h) < 2:
        return None, None, None
    peak = max(h, key=lambda r: r["etv"])
    return pct(h[0]["etv"], h[-1]["etv"]), pct(h[0].get("keywords"), h[-1].get("keywords")), peak


def load_analysis() -> dict:
    if not ANALYSIS.exists():
        return {}
    return json.loads(ANALYSIS.read_text(encoding="utf-8"))


def _keyword_index_ratios(c):
    history = {r.get("month"): r for r in c["traffic"].get("history") or []}
    march, may = history.get("2026-03"), history.get("2026-05")
    if not march or not may:
        return None
    march_kw, may_kw = march.get("keywords"), may.get("keywords")
    march_etv, may_etv = march.get("etv"), may.get("etv")
    if not march_kw or not march_etv or may_kw is None or may_etv is None:
        return None
    return may_kw / march_kw, may_etv / march_etv


def keyword_index_shift(companies) -> tuple[float | None, float | None, int]:
    ratios = [ratio for c in companies if (ratio := _keyword_index_ratios(c)) is not None]
    if not ratios:
        return None, None, 0
    return median(r[0] for r in ratios), median(r[1] for r in ratios), len(ratios)


def _keyword_index_note(companies, keyword_shift) -> str:
    kw_ratio, etv_ratio, _ = keyword_shift
    if kw_ratio is None or kw_ratio >= 0.6:
        return ""
    affected = sum(
        (ratios := _keyword_index_ratios(company)) is not None and ratios[0] < 0.6
        for company in companies
    )
    keyword_drop = int((1 - kw_ratio) * 100 + 0.5)
    etv_drop = int((1 - etv_ratio) * 100 + 0.5)
    return (f"Treat that keyword change with care: between March and May 2026 the keyword counts of {affected} of the "
            f"{len(companies)} sites we track fell by a median {keyword_drop}% while their estimated visits "
            f"fell a median {etv_drop}%, which points to a change in the data provider's keyword index rather "
            "than lost rankings.")


def unique_fields(c, analysis=None) -> list[str]:
    t = c["traffic"]
    out = []
    if t.get("monthly_visits") is not None and t.get("history"):
        out.append("traffic history")
    if t.get("top_pages"):
        out.append("top pages")
    if c.get("product_hunt") or c.get("product_hunt_profile"):
        out.append("Product Hunt")
    if c.get("github"):
        out.append("GitHub")
    if c["pricing"].get("changes"):
        out.append("pricing changes")
    if len(c.get("competitors") or []) >= 3:
        out.append("competitors")
    if len(c.get("observations") or []) >= 3:
        out.append("observations")
    if analysis is None:
        analysis = load_analysis()
    if len((analysis.get(c["slug"]) or {}).get("paragraphs") or []) >= 3:
        out.append("analysis")
    return out


def cta_form(placement: str, label: str, button: str, note: str) -> str:
    return (f'<form class="seo-cta" action="/workspace.html" method="get" data-seo-cta data-placement="{placement}" data-variant="v1">\n'
            f'<label for="seo-cta-{placement}">{label}</label>\n'
            f'<div class="seo-cta-row"><input id="seo-cta-{placement}" name="url" type="text" inputmode="url" autocomplete="url" required '
            f'placeholder="e.g. competitor.com"><input type="hidden" name="surface" value="{{tpl}}"><button type="submit">{button}</button></div>\n'
            f'<p class="seo-cta-note">{note}</p>\n</form>')


def analyze_link(dom: str, text: str, tpl: str, placement: str) -> str:
    return (f'<a href="/workspace.html?url={e(dom)}&amp;surface={tpl}" data-seo-cta data-placement="{placement}" '
            f'data-variant="v1">{e(text)}</a>')


def ld(obj) -> str:
    return '<script type="application/ld+json">' + json.dumps(obj, ensure_ascii=False).replace("</", "<\\/") + "</script>"


HEAD_CSS = """:root{--bg:#f7f7f0;--card:#ffffff;--border:rgba(53,84,70,.2);--ink:#000;--ink-muted:#525950;--ink-faint:#6b7268}
body{background:var(--bg);color:var(--ink)}
.pseo{max-width:880px;margin:0 auto;padding:32px 24px 96px;font-size:17px;line-height:1.65}
.pseo h1{font-family:"Josefin Slab",Georgia,serif;font-weight:700;font-size:40px;line-height:1.1;margin:8px 0 14px}
.pseo h2{font-family:"Josefin Slab",Georgia,serif;font-weight:700;font-size:28px;line-height:1.2;margin:48px 0 12px}
.pseo h3{font-size:18px;margin:24px 0 6px}
.pseo .eyebrow{font-size:12px;letter-spacing:.18em;text-transform:uppercase;color:var(--ink-muted)}
.pseo .lede{font-size:19px;margin:0 0 18px}
.pseo .meta{font-size:14px;color:var(--ink-muted);margin:0 0 28px}
.pseo table{width:100%;border-collapse:collapse;margin:12px 0 8px;font-size:15px;background:#fff}
.pseo th,.pseo td{border:1px solid var(--border);padding:8px 10px;text-align:left;vertical-align:top}
.pseo th{background:#e9efdc;font-weight:600}
.pseo td.num{text-align:right;font-variant-numeric:tabular-nums}
.pseo .src{font-size:13px;color:var(--ink-muted);margin:4px 0 0}
.pseo .seo-cta-inline{margin:20px 0 40px}
.pseo .src a,.pseo a{color:#000;text-decoration:underline}
.pseo .facts{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px;margin:0 0 28px}
.pseo .fact{background:#fff;border:1px solid var(--border);border-radius:14px;padding:12px 14px}
.pseo .fact b{display:block;font-size:22px;font-family:"Josefin Slab",Georgia,serif}
.pseo .fact span{font-size:13px;color:var(--ink-muted)}
.pseo nav.bc{font-size:14px;color:var(--ink-muted);margin:0 0 12px}
.pseo nav.bc a{color:var(--ink-muted)}
.pseo .notice{background:#e3eff2;border-radius:12px;padding:12px 16px;font-size:15px;margin:0 0 24px}
.pseo ul.related{columns:2;padding-left:18px}
@media(max-width:640px){.pseo h1{font-size:32px}.pseo ul.related{columns:1}.pseo table{font-size:13px}}"""


def page(rel: str, title: str, desc: str, canonical: str, body: str, schemas: list, tpl: str, indexable: bool) -> str:
    robots = "index,follow" if indexable else "noindex,follow"
    footer = site_chrome.footer(False)
    if tpl in ("reports", "lists"):
        for slug in LEGACY_TEARDOWN_SLUGS:
            footer = re.sub(
                rf'<a\b[^>]*\bhref="/reports/{re.escape(slug)}\.html"[^>]*>(.*?)</a>',
                r"\1",
                footer,
                flags=re.S,
            )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<script src="/js/attribution.js?v=20260618"></script>
<meta charset="UTF-8">
<script async src="https://www.googletagmanager.com/gtag/js?id=G-QJDYKDLLVY"></script>
<script>window.dataLayer=window.dataLayer||[];function gtag(){{dataLayer.push(arguments)}}gtag('js',new Date());gtag('config','G-QJDYKDLLVY');</script>
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{e(title)}</title>
<meta name="description" content="{e(desc)}">
<meta name="robots" content="{robots}">
<link rel="canonical" href="{canonical}">
<link rel="icon" type="image/x-icon" href="/favicon.ico?v=20261209">
<meta property="og:type" content="article">
<meta property="og:title" content="{e(title)}">
<meta property="og:description" content="{e(desc)}">
<meta property="og:url" content="{canonical}">
<meta property="og:image" content="{SITE}/assets/og/reports-index.png">
<meta name="twitter:card" content="summary_large_image">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Josefin+Slab:wght@600;700&display=swap" rel="stylesheet">
<style>
{HEAD_CSS}
</style>
{chr(10).join(ld(s) for s in schemas)}
<script src="/js/posthog.js?v=20261210"></script>
<link href="/css/analook-vis.css?v=20261207b" rel="stylesheet"/><link href="/css/site-chrome.css?v=20261212" rel="stylesheet"/>
<link href="/css/seo-cta.css?v=20261212" rel="stylesheet"/>
</head>
<body class="vis-page">
{site_chrome.header("pseo/" + rel, False)}
<main data-seo-template="{tpl}" class="pseo">
{body.replace("{tpl}", tpl)}
</main>
{footer}
<script src="/js/seo-cta.js?v=20261212" defer></script>
</body>
</html>
"""


def by_name(companies):
    return {c["name"]: c for c in companies}


def skipped_company_slugs(companies):
    return [
        c["slug"] for c in companies
        if c["slug"] in TEARDOWN_SLUGS
        or (ROOT / "data/teardowns" / f"{c['slug']}.json").exists()
    ]


def reviewed_company_pages(companies, skipped=()):
    skipped = set(skipped)
    return [c for c in companies if c.get("reviewed_by") and c["slug"] not in skipped]


def category_companies(category, companies):
    return sorted(
        [c for c in companies if c["category"] == category],
        key=lambda c: -(c["traffic"].get("monthly_visits") or 0),
    )


def category_is_indexable(category, companies):
    rows = category_companies(category, companies)
    return bool(rows) and all(
        c.get("reviewed_by") or c["slug"] in TEARDOWN_SLUGS for c in rows
    )


def report_link(company, label=None, css_class=None):
    label = company["name"] if label is None else label
    if company["slug"] in LEGACY_TEARDOWN_SLUGS:
        return e(label)
    class_attr = f' class="{e(css_class)}"' if css_class else ""
    return f'<a href="/reports/{e(company["slug"])}.html"{class_attr}>{e(label)}</a>'


def comp_domain(name: str, names: dict) -> str | None:
    return domain(names[name]["url"]) if name in names else EXTRA_DOMAINS.get(name)


def company_page(c, companies, analysis=None, keyword_shift=None) -> str:
    analysis = load_analysis() if analysis is None else analysis
    keyword_shift = keyword_index_shift(companies) if keyword_shift is None else keyword_shift
    names = by_name(companies)
    t, pr, gh, prof = c["traffic"], c["pricing"], c.get("github"), c.get("product_hunt_profile")
    cat, cat_desc = CATEGORIES[c["category"]]
    dom, date, n = domain(c["url"]), c["collected_at"], e(c["name"])
    yoy, kw_yoy, peak = trend(c)
    hist = t.get("history") or []
    best = best_ph(c)
    peers = [x for x in companies if x["category"] == c["category"] and x["slug"] != c["slug"]][:4]
    month = month_name(t["month"]) if t.get("month") else "the latest month"
    first_comp = c["competitors"][0]["name"]
    first_dom = comp_domain(first_comp, names)

    direction = ("grew" if yoy > 0 else "fell") if yoy is not None else None
    lede = (f"{n} ({e(dom)}) received an estimated {fmt(t.get('monthly_visits'))} visits a month from US Google search in {month}"
            + (f", {abs(yoy)}% {'more' if yoy > 0 else 'less'} than a year earlier" if yoy is not None else "")
            + ". " + (f"Its best Product Hunt day was #{best['rank']} for “{e(best['name'])}” on {best['date']}. " if best else "")
            + (f"Its open-source repo {e(gh['repo'])} has {fmt(gh['stars'])} GitHub stars. " if gh else "")
            + (f"Entry pricing: {e(pr['from'])}." if pr.get("from") else ""))
    facts = [(fmt(t.get("monthly_visits")), f"US organic visits/mo, {month} (est.)"),
             (signed(yoy), "12-month change in organic visits")]
    if t.get("homepage_share") is not None:
        facts.append((f"{round(t['homepage_share'] * 100)}%", "homepage share of organic visits (top-pages snapshot)"))
    if best:
        facts.append((f"#{best['rank']}", f"best Product Hunt daily rank ({best['date'][:4]})"))
    if prof and prof.get("followers") is not None:
        facts.append((fmt(prof["followers"]), "Product Hunt followers"))
    if gh:
        facts.append((fmt(gh["stars"]), f"GitHub stars ({e(gh['repo'])})"))
    facts_html = '<div class="facts">' + "".join(f'<div class="fact"><b>{v}</b><span>{k}</span></div>' for v, k in facts) + "</div>"

    plan = FULL_PLANS.get(c["slug"])
    plan_note = (f'<a href="{plan[0]}">Read the full growth plan: {e(plan[1])} →</a>' if plan
                 else f'<a href="{SAMPLE}">See a full growth plan: Lovable vs Bolt →</a>')
    b = []
    b.append(f'<nav class="bc" aria-label="Breadcrumb"><a href="/">Home</a> / <a href="/reports/">Reports</a> / '
             f'<a href="/lists/{c["category"]}.html">{e(cat)}</a> / <span aria-current="page">{n}</span></nav>')
    b.append(f'<p class="eyebrow">Company growth analysis · {e(cat)}</p>')
    b.append(f"<h1>{n} growth analysis: traffic, launches and pricing</h1>")
    b.append(f'<p class="lede">{lede}</p>')
    b.append(f'<p class="meta">Data collected {date} · Traffic confidence: {e(t.get("confidence") or "n/a")} · '
             f'Sources listed under each section</p>')
    if not c.get("reviewed_by"):
        b.append('<p class="notice">Draft: the growth observations on this page are waiting for editorial review.</p>')
    b.append(cta_form("hero", f"Want this for a competitor of yours? Enter their website: AnyRival shows where their traffic comes from and what to do about it.",
                      "Get the free verdict", f"Free · no card · 30 credits on signup · {plan_note}"))
    b.append("<h2>Key numbers</h2>")
    b.append(facts_html)
    if first_dom:
        b.append(f'<p class="seo-cta-inline">Comparing {n} with {e(first_comp)}? '
                 f'{analyze_link(first_dom, f"Analyze {first_comp} →", "{tpl}", "inline")}</p>')

    # Traffic
    b.append(f"<h2>How much search traffic does {n} get?</h2>")
    p = (f"The figure here is {e(t.get('metric') or 'an organic traffic estimate')}. It estimates visits that {n} gets from unpaid Google results in the US, "
         f"so it is lower than total traffic, which also includes direct, social, referral and paid visits. ")
    if yoy is not None:
        p += (f"Across the last {len(hist)} months the estimate {direction} from {fmt(hist[0]['etv'])} ({month_name(hist[0]['month'])}) to "
              f"{fmt(hist[-1]['etv'])} ({month_name(hist[-1]['month'])}), a change of {signed(yoy)}. ")
        if peak and peak["month"] not in (hist[0]["month"], hist[-1]["month"]):
            p += f"The peak was {fmt(peak['etv'])} in {month_name(peak['month'])}. "
        if kw_yoy is not None:
            p += f"The number of keywords {n} ranks for moved from {fmt(hist[0].get('keywords'))} to {fmt(hist[-1].get('keywords'))} ({signed(kw_yoy)}). "
            kw_ratio = keyword_shift[0]
            if kw_ratio is not None and kw_ratio < 0.6:
                p += _keyword_index_note(companies, keyword_shift) + " "
            else:
                p += "So fewer searches lead to the site than a year ago. " if kw_yoy <= 0 else "So the site is reaching a wider set of searches. "
    if (yoy is None or kw_yoy is None) and keyword_shift[0] is not None and keyword_shift[0] < 0.6:
        p += _keyword_index_note(companies, keyword_shift) + " "
    p += f"Confidence: {e(t.get('confidence') or 'not rated')}."
    b.append(f"<p>{p}</p>")
    if hist:
        rows = "".join(f'<tr><td>{month_name(r["month"])}</td><td class="num">{fmt(r["etv"])}</td><td class="num">{fmt(r.get("keywords"))}</td></tr>' for r in hist)
        b.append(f"<table><thead><tr><th>Month</th><th>US organic visits (est.)</th><th>Ranking keywords</th></tr></thead><tbody>{rows}</tbody></table>")
    b.append(f'<p class="src">Source: {e(t.get("source") or "")}</p>')
    tops = t.get("top_pages") or []
    if tops:
        b.append(f"<h3>Which {n} pages get the most search traffic?</h3>")
        hs = t.get("homepage_share")
        intro = (f"In the provider's top-pages snapshot (a separate estimate from the monthly total above), "
                 f"about {round(hs * 100)}% of organic visits go to the homepage, " if hs is not None else "")
        lead = tops[0]
        intro += (f"and the page with the most search visits is {e(lead['url'])} with about {fmt(lead['etv'])} a month. " if intro
                  else f"The page with the most search visits is {e(lead['url'])} with about {fmt(lead['etv'])} a month. ")
        b.append(f"<p>{intro}</p>")
        rows = "".join(f'<tr><td>{e(r["url"].replace("https://", ""))}</td><td class="num">{fmt(r["etv"])}</td><td class="num">{fmt(r.get("keywords"))}</td></tr>' for r in tops[:15])
        b.append(f"<table><thead><tr><th>Page</th><th>Visits/mo (est.)</th><th>Keywords</th></tr></thead><tbody>{rows}</tbody></table>")
        if t.get("homepage_share_note"):
            b.append(f'<p class="src">Homepage share: {e(t["homepage_share_note"])}.</p>')

    # Product Hunt
    launches = c.get("product_hunt") or []
    if launches or prof:
        b.append(f"<h2>{n} on Product Hunt</h2>")
        p = ""
        if prof:
            p += (f"{n}'s Product Hunt page lists {fmt(prof.get('launches_count'))} launches and {fmt(prof.get('followers'))} followers"
                  + (f", with a {prof['rating']} rating from {fmt(prof.get('reviews'))} reviews" if prof.get("rating") else "") + ". ")
        if launches:
            p += f"The table shows the {len(launches)} launches we found, newest first. "
            if best:
                p += f"The best result was #{best['rank']} of the day for “{e(best['name'])}” with {fmt(best.get('votes'))} upvotes. "
            recent = launches[0]
            p += (f"The most recent was “{e(recent['name'])}” on {recent['date']}"
                  + (f", ranked #{recent['rank']}." if recent.get("rank") else "."))
        b.append(f"<p>{p}</p>")
        if launches:
            rows = "".join(f'<tr><td>{x["date"]}</td><td><a href="{e(x["url"])}" rel="nofollow noopener">{e(x["name"])}</a></td>'
                           f'<td class="num">{("#" + str(x["rank"])) if x.get("rank") else "n/a"}</td><td class="num">{fmt(x.get("votes"))}</td></tr>' for x in launches)
            b.append(f"<table><thead><tr><th>Date</th><th>Launch</th><th>Daily rank</th><th>Upvotes</th></tr></thead><tbody>{rows}</tbody></table>")
        if prof:
            b.append(f'<p class="src">Source: <a href="{e(prof["url"])}" rel="nofollow noopener">{e(prof["url"])}</a>; {e(prof.get("source") or "")}</p>')

    # GitHub
    if gh:
        b.append(f"<h2>{n} on GitHub</h2>")
        p = (f"The main open-source repository is <a href=\"https://github.com/{e(gh['repo'])}\" rel=\"nofollow noopener\">{e(gh['repo'])}</a>, "
             f"created {gh.get('created_at') or 'n/a'}, with {fmt(gh['stars'])} stars. ")
        if gh.get("note"):
            p += e(gh["note"]) + ". "
        gh_hist = gh.get("history") or []
        if gh_hist:
            total = sum(r.get("new_stars", 0) or 0 for r in gh_hist)
            top = max(gh_hist, key=lambda r: r.get("new_stars", 0) or 0)
            p += (f"In the {len(gh_hist)} months we have data for, it gained about {fmt(total)} new stars, "
                  f"most in {month_name(top['month'])} ({fmt(top.get('new_stars'))}). ")
        b.append(f"<p>{p}</p>")
        if gh_hist:
            rows = "".join(f'<tr><td>{month_name(r["month"])}</td><td class="num">{fmt(r.get("new_stars"))}</td></tr>' for r in gh_hist)
            b.append(f"<table><thead><tr><th>Month</th><th>New stars</th></tr></thead><tbody>{rows}</tbody></table>")
        b.append(f'<p class="src">Source: {e(gh.get("source") or "")}' + (f". {e(gh['history_note'])}" if gh.get("history_note") else "") + "</p>")

    # Pricing
    b.append(f"<h2>How much does {n} cost?</h2>")
    p = (f"As listed on the pricing page on {date}: {e(pr['from'])}. " if pr.get("from")
         else f"The pricing page did not list a public price on {date}. ")
    if pr.get("changes"):
        p += f"{n} changed its pricing recently, which matters if you compare it with older reviews:"
        b.append(f"<p>{p}</p><ul>" + "".join(f"<li><b>{e(x['date'])}:</b> {e(x['change'])} <span class=\"src\">({e(x['source'])})</span></li>" for x in pr["changes"]) + "</ul>")
    else:
        p += "We found no pricing change in the last 12 months."
        b.append(f"<p>{p}</p>")
    b.append(f'<p class="src">Source: {e(pr.get("source") or "")}</p>')

    # Competitors
    b.append(f"<h2>{n} competitors and how they differ</h2>")
    rows = []
    for x in c["competitors"]:
        cd = comp_domain(x["name"], names)
        name_cell = report_link(names[x["name"]], x["name"]) if x["name"] in names else e(x["name"])
        action = analyze_link(cd, f"Analyze {x['name']} →", "{tpl}", "table") if cd else ""
        rows.append(f"<tr><td>{name_cell}</td><td>{e(x['difference'])}</td><td>{action}</td></tr>")
    b.append(f"<table><thead><tr><th>Competitor</th><th>How it differs</th><th></th></tr></thead><tbody>{''.join(rows)}</tbody></table>")

    entry = analysis.get(c["slug"]) or {}
    paragraphs = entry.get("paragraphs") or []
    if paragraphs:
        b.append(f"<h2>What the numbers say about {n}</h2>")
        for paragraph in paragraphs:
            sources = "; ".join(
                f'<a href="{e(source)}" rel="nofollow noopener">{e(source)}</a>'
                if source.startswith("http") else e(source)
                for source in paragraph.get("sources") or []
            )
            b.append(f"<h3>{e(paragraph['heading'])}</h3><p>{e(paragraph['text'])}</p>"
                     f'<p class="src">Sources: {sources}</p>')

    # Observations
    b.append(f"<h2>Growth observations</h2>")
    b.append("<ol>" + "".join(f"<li>{e(o['text'])} <span class=\"src\">Source: {e(o['source'])}</span></li>" for o in c["observations"]) + "</ol>")

    # FAQ
    faqs = faq_company(c, month, yoy, best)
    b.append("<h2>FAQ</h2>" + "".join(f"<h3>{e(q)}</h3><p>{e(a)}</p>" for q, a in faqs))

    # Related
    b.append(f"<h2>More {e(cat.lower())}</h2>")
    b.append(f'<p>Compare {n} with the rest of the category in <a href="/lists/{c["category"]}.html">{e(cat)}: traffic and growth compared</a>, '
             f'or browse all <a href="/reports/">sample reports</a>.</p>')
    b.append('<ul class="related">' + "".join(
        f'<li>{report_link(x, x["name"] + " growth analysis")}</li>' for x in peers
    ) + "</ul>")
    b.append("<h2>Sources</h2>")
    b.append(f"<p>All figures were collected on {date} from the sources under each section. Missing data is left out, not guessed.</p>")
    b.append(cta_form("end", f"Run the same analysis on any website: enter a competitor and get its traffic sources, launches, pricing and a growth plan you can act on.",
                      "Analyze a competitor", f"Free · no card · 30 credits on signup · {plan_note}"))

    canonical = f"{SITE}/reports/{c['slug']}.html"
    title = f"{c['name']} Growth Analysis: Traffic, Product Hunt & Pricing ({month_name(date)}) | AnyRival"
    desc = (f"{c['name']} gets ~{fmt(t.get('monthly_visits'))} US organic visits/mo ({signed(yoy)} YoY). Traffic history, top pages, "
            f"Product Hunt launches, pricing and competitors, collected {date}.")[:300]
    schemas = [
        {"@context": "https://schema.org", "@type": "Article", "headline": f"{c['name']} growth analysis: traffic, launches and pricing",
         "description": desc, "datePublished": date, "dateModified": date, "url": canonical, "mainEntityOfPage": canonical,
         "about": {"@type": "Organization", "name": c["name"], "url": c["url"]},
         "author": {"@type": "Organization", "name": "AnyRival", "url": SITE},
         "publisher": {"@type": "Organization", "name": "AnyRival", "url": SITE}},
        {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Home", "item": SITE + "/"},
            {"@type": "ListItem", "position": 2, "name": "Reports", "item": SITE + "/reports/"},
            {"@type": "ListItem", "position": 3, "name": cat, "item": f"{SITE}/lists/{c['category']}.html"},
            {"@type": "ListItem", "position": 4, "name": c["name"], "item": canonical}]},
        {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [
            {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faqs]},
    ]
    return page(f"reports/{c['slug']}.html", title, desc, canonical, "\n".join(b), schemas, "reports", bool(c.get("reviewed_by")))


def faq_company(c, month, yoy, best):
    n, t, pr, gh = c["name"], c["traffic"], c["pricing"], c.get("github")
    out = [(f"How much traffic does {n} get?",
            f"About {fmt(t.get('monthly_visits'))} visits a month from US Google search in {month}, according to DataForSEO Labs. "
            "This counts unpaid search visits only, not total traffic.")]
    if yoy is not None:
        out.append((f"Is {n} growing?", f"US organic search visits changed {signed(yoy)} over the last 12 months of data, collected {c['collected_at']}."))
    out.append((f"Who are {n}'s main competitors?", ", ".join(x["name"] for x in c["competitors"]) + "."))
    if pr.get("from"):
        out.append((f"How much does {n} cost?", f"{pr['from']} (pricing page, {c['collected_at']})."))
    if best:
        out.append((f"Has {n} launched on Product Hunt?",
                    f"Yes. The best result we found was #{best['rank']} of the day for “{best['name']}” on {best['date']}."))
    if gh:
        out.append((f"Is {n} open source?", f"Its main public repository is {gh['repo']} with {fmt(gh['stars'])} GitHub stars."
                    + (f" {gh['note']}." if gh.get("note") else "")))
    return out


def list_page(cat_slug, companies) -> str:
    cat, cat_desc = CATEGORIES[cat_slug]
    rows_c = category_companies(cat_slug, companies)
    date = max(c["collected_at"] for c in rows_c)
    trends = {c["slug"]: trend(c)[0] for c in rows_c}
    growers = [c for c in rows_c if trends[c["slug"]] is not None]

    def low_confidence(c):
        return (c["traffic"].get("confidence") or "").lower() == "low"

    non_low_rows = [c for c in rows_c if not low_confidence(c)]
    non_low_growers = [c for c in growers if not low_confidence(c)]
    fastest_pool = non_low_growers or growers
    fastest = max(fastest_pool, key=lambda c: abs(trends[c["slug"]])) if fastest_pool else None
    leader_pool = non_low_rows or rows_c
    leader = max(leader_pool, key=lambda c: c["traffic"].get("monthly_visits") or 0)
    low_rows = [c for c in rows_c if low_confidence(c)]
    low_growers = [c for c in growers if low_confidence(c)]
    names = by_name(companies)
    b = [f'<nav class="bc" aria-label="Breadcrumb"><a href="/">Home</a> / <a href="/reports/">Reports</a> / <span aria-current="page">{e(cat)}</span></nav>',
         f'<p class="eyebrow">Category comparison</p>',
         f"<h1>{e(cat)}: {len(rows_c)} companies compared by traffic and growth</h1>"]
    lede = f"We compared {len(rows_c)} {e(cat_desc)} on US search traffic, Product Hunt launches, GitHub stars and entry price. "
    if non_low_rows:
        scope = ("Among companies without low traffic confidence, "
                 if any((c["traffic"].get("monthly_visits") or 0) >
                        (leader["traffic"].get("monthly_visits") or 0) for c in low_rows) else "")
        lede += (f"{scope}{e(leader['name'])} gets the most US organic search visits "
                 f"(about {fmt(leader['traffic'].get('monthly_visits'))} a month). ")
    else:
        lede += (f"{e(leader['name'])} gets the most US organic search visits "
                 f"(about {fmt(leader['traffic'].get('monthly_visits'))} a month) (low confidence). ")
    if fastest:
        marker = " (low confidence)" if low_confidence(fastest) else ""
        scope = ("Among companies without low traffic confidence, "
                 if non_low_growers and any(
                     abs(trends[c["slug"]]) > abs(trends[fastest["slug"]]) for c in low_growers
                 ) else "")
        lede += f"{scope}{e(fastest['name'])} changed the most over 12 months ({signed(trends[fastest['slug']])}){marker}. "
    b.append(f'<p class="lede">{lede}</p><p class="meta">Data collected {date} · Sources under the table</p>')
    b.append(cta_form("hero", "Enter any company in this category to get its traffic sources, launches and a growth plan you can act on.",
                      "Get the free verdict", f'Free · no card · 30 credits on signup · <a href="{SAMPLE}">See a full growth plan: Lovable vs Bolt →</a>'))
    b.append("<h2>Comparison table</h2>")
    rows = []
    for c in rows_c:
        best, gh = best_ph(c), c.get("github")
        rows.append(f'<tr><td>{report_link(c)}</td>'
                    f'<td class="num">{fmt(c["traffic"].get("monthly_visits"))}</td><td class="num">{signed(trends[c["slug"]])}</td>'
                    f'<td class="num">{("#" + str(best["rank"])) if best else "n/a"}</td><td class="num">{fmt(gh["stars"]) if gh else "n/a"}</td>'
                    f'<td>{e(c["pricing"]["from"] or "n/a")}</td><td>{analyze_link(domain(c["url"]), "Analyze →", "{tpl}", "table")}</td></tr>')
    b.append("<table><thead><tr><th>Company</th><th>US organic visits/mo (est.)</th><th>12-mo change</th><th>Best PH daily rank</th>"
             f"<th>GitHub stars</th><th>Price from</th><th></th></tr></thead><tbody>{''.join(rows)}</tbody></table>")
    b.append('<p class="src">Main channel shown is US Google organic search (DataForSEO Labs estimate, not total visits). '
             'Product Hunt ranks from producthunt.com; GitHub stars from the GitHub API; prices from each pricing page. '
             '“n/a” means the company has no public data for that column.</p>')
    b.append(f'<p class="seo-cta-inline">Not on the list? {analyze_link(domain(leader["url"]), "Start with " + leader["name"] + " and swap in any site →", "{tpl}", "inline")}</p>')
    b.append("<h2>Company by company</h2>")
    for c in rows_c:
        t = c["traffic"]
        yoy = trends[c["slug"]]
        best = best_ph(c)
        comp = c["competitors"][0]
        p = (f"{e(c['name'])} gets about {fmt(t.get('monthly_visits'))} US organic search visits a month"
             + (f" ({signed(yoy)} over 12 months)" if yoy is not None else "") + ". ")
        if t.get("homepage_share") is not None:
            p += (f"In the provider's top-pages snapshot, about {round(t['homepage_share'] * 100)}% "
                  "of organic search traffic went to the homepage. ")
        if best:
            p += f"Its best Product Hunt day was #{best['rank']} on {best['date']}. "
        if c['pricing'].get('from'):
            p += f"Pricing starts at {e(c['pricing']['from'])}. "
        p += f"Compared with {e(comp['name'])}: {e(comp['difference'][0].lower() + comp['difference'][1:])}. "
        if c["slug"] in LEGACY_TEARDOWN_SLUGS:
            b.append(f'<h3>{e(c["name"])}</h3><p>{p}</p>')
        else:
            b.append(f'<h3>{report_link(c)}</h3><p>{p}<a href="/reports/{c["slug"]}.html">Full {e(c["name"])} analysis →</a></p>')
    others = [k for k in CATEGORIES if k != cat_slug]
    b.append("<h2>Other categories</h2><ul class=\"related\">" + "".join(f'<li><a href="/lists/{k}.html">{e(CATEGORIES[k][0])}</a></li>' for k in others) + "</ul>")
    b.append(cta_form("end", "Run the same analysis on any competitor: traffic sources, launches, pricing and what to do next.",
                      "Analyze a competitor", f'Free · no card · 30 credits on signup · <a href="{SAMPLE}">See a full growth plan →</a>'))
    canonical = f"{SITE}/lists/{cat_slug}.html"
    title = f"{cat}: {len(rows_c)} Companies Compared by Traffic & Growth ({month_name(date)}) | AnyRival"
    desc = f"{cat} compared: US organic traffic, 12-month change, Product Hunt rank, GitHub stars and entry price for {', '.join(c['name'] for c in rows_c)}. Collected {date}."[:300]
    schemas = [
        {"@context": "https://schema.org", "@type": "ItemList", "name": title, "itemListElement": [
            {"@type": "ListItem", "position": i + 1, "name": c["name"],
             **({"url": f"{SITE}/reports/{c['slug']}.html"}
                if c["slug"] not in LEGACY_TEARDOWN_SLUGS else {})}
            for i, c in enumerate(rows_c)]},
        {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Home", "item": SITE + "/"},
            {"@type": "ListItem", "position": 2, "name": "Reports", "item": SITE + "/reports/"},
            {"@type": "ListItem", "position": 3, "name": cat, "item": canonical}]},
    ]
    indexable = category_is_indexable(cat_slug, companies)
    return page(f"lists/{cat_slug}.html", title, desc, canonical, "\n".join(b), schemas, "lists", indexable)


def visible_text(doc: str) -> str:
    m = re.search(r"<main[^>]*>(.*)</main>", doc, re.S)
    s = re.sub(r"<(script|style|form)[^>]*>.*?</\1>", " ", m.group(1) if m else doc, flags=re.S)
    return html.unescape(re.sub(r"<[^>]+>", " ", s))


def words(doc: str) -> list[str]:
    return re.findall(r"[A-Za-z0-9][\w'’.%#,-]*", visible_text(doc))


def template_text(doc: str) -> list[str]:
    """Words with numbers masked, so similarity measures the template, not the figures."""
    return [re.sub(r"\d", "0", w) for w in words(doc)]


def similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, template_text(a), template_text(b), autojunk=False).ratio()


def validate(companies, analysis=None) -> list[str]:
    analysis = load_analysis() if analysis is None else analysis
    problems = []
    for c in companies:
        slug = c.get("slug")
        for f in ("slug", "name", "url", "category", "collected_at", "traffic", "pricing", "competitors", "observations"):
            if c.get(f) in (None, "", []):
                problems.append(f"{slug}: missing {f}")
        if c.get("category") not in CATEGORIES:
            problems.append(f"{slug}: unknown category {c.get('category')}")
        if not (3 <= len(c.get("competitors") or []) <= 5):
            problems.append(f"{slug}: needs 3-5 competitors")
        if not (3 <= len(c.get("observations") or []) <= 5):
            problems.append(f"{slug}: needs 3-5 observations")
        if any(not o.get("source") for o in c.get("observations") or []):
            problems.append(f"{slug}: observation without source")
        for key in ("traffic", "pricing"):
            if not (c.get(key) or {}).get("source"):
                problems.append(f"{slug}: {key} without source")
        entry = analysis.get(slug)
        if entry is None:
            problems.append(f"{slug}: missing analysis")
        else:
            paragraphs = entry.get("paragraphs") or []
            if len(paragraphs) < 3:
                problems.append(f"{slug}: analysis needs 3+ paragraphs")
            if any(not any(paragraph.get("sources") or []) for paragraph in paragraphs):
                problems.append(f"{slug}: analysis paragraph without source")
        fields = unique_fields(c, analysis)
        if len(fields) < MIN_UNIQUE:
            problems.append(f"{slug}: only {len(fields)} unique fields")
    return problems


def render_pseo_hub_block(companies, skipped):
    reviewed = reviewed_company_pages(companies, skipped)
    rows = [
        PSEO_HUB_START,
        '  <section class="mb-16" aria-labelledby="pseo-hub-title">',
        '    <div class="mb-6">',
        '      <span class="section-eyebrow block mb-3">Evidence-led research</span>',
        '      <h2 class="font-serif text-3xl text-[color:var(--ink)] mb-3" id="pseo-hub-title">Growth teardowns by category</h2>',
        f'      <p class="text-sm text-[color:var(--ink-muted)] max-w-3xl leading-relaxed">Search traffic, keyword footprint, Product Hunt and GitHub signals for {len(reviewed)} SaaS products, with sources on every page.</p>',
        '    </div>',
        '    <div class="grid sm:grid-cols-2 lg:grid-cols-3 gap-3">',
    ]
    for category, (name, _) in CATEGORIES.items():
        heading = (
            f'<a href="/lists/{e(category)}.html" class="hover:underline">{e(name)}</a>'
            if category_is_indexable(category, companies) else e(name)
        )
        rows.append('      <div class="card p-4">')
        rows.append(f'        <h3 class="font-serif text-lg text-[color:var(--ink)] mb-3">{heading}</h3>')
        rows.append('        <ul class="space-y-2">')
        for company in category_companies(category, reviewed):
            rows.append(
                '          <li class="flex flex-wrap items-baseline justify-between gap-x-3">'
                f'{report_link(company, css_class="text-sm text-[color:var(--ink)] hover:underline")}'
                f'<small class="text-xs font-mono text-[color:var(--ink-muted)]">{e(domain(company["url"]))}</small>'
                '</li>'
            )
        rows.append('        </ul>')
        rows.append('      </div>')
    rows.extend([
        '    </div>',
        '  </section>',
        f'  {PSEO_HUB_END}',
    ])
    return "\n".join(rows)


def update_pseo_hub(index_html, companies, skipped):
    block = render_pseo_hub_block(companies, skipped)
    starts = index_html.count(PSEO_HUB_START)
    ends = index_html.count(PSEO_HUB_END)
    if starts != ends or starts > 1:
        raise ValueError("reports index must contain at most one complete pSEO hub block")
    if starts:
        start = index_html.index(PSEO_HUB_START)
        end = index_html.index(PSEO_HUB_END, start) + len(PSEO_HUB_END)
        return index_html[:start] + block + index_html[end:]

    anchor = "<!-- FAQ -->"
    if index_html.count(anchor) != 1:
        raise ValueError("reports index must contain one FAQ section marker for pSEO hub insertion")
    return index_html.replace(anchor, f"{block}\n\n  {anchor}", 1)


def build(write: bool = True) -> dict:
    companies = json.loads(DATA.read_text(encoding="utf-8"))
    analysis = load_analysis()
    skipped = skipped_company_slugs(companies)
    page_companies = [c for c in companies if c["slug"] not in skipped]
    keyword_shift = keyword_index_shift(companies)
    problems = validate(page_companies, analysis)
    pages = {
        f"reports/{c['slug']}.html": company_page(c, companies, analysis, keyword_shift)
        for c in page_companies
    }
    lists = {f"lists/{k}.html": list_page(k, companies) for k in CATEGORIES}
    for rel, doc in pages.items():
        n = len(words(doc))
        if n < MIN_WORDS:
            problems.append(f"{rel}: {n} words < {MIN_WORDS}")
    rels = list(pages)
    worst = (0.0, "", "")
    for i, a in enumerate(rels):
        for b in rels[i + 1:]:
            s = similarity(pages[a], pages[b])
            if s > worst[0]:
                worst = (s, a, b)
            if s > MAX_SIMILARITY:
                problems.append(f"{a} vs {b}: similarity {s:.2f} > {MAX_SIMILARITY}")
    if write and not problems:
        hub_path = ROOT / "static/reports/index.html"
        hub = update_pseo_hub(hub_path.read_text(encoding="utf-8"), companies, skipped)
        for rel, doc in {**pages, **lists}.items():
            (ROOT / "static" / rel).write_text(doc)
        hub_path.write_text(hub, encoding="utf-8")
        write_sitemaps(companies, skipped)
    return {"problems": problems, "pages": len(pages), "lists": len(lists), "worst_similarity": worst,
            "min_words": min((len(words(d)) for d in pages.values()), default=0),
            "indexable": sum(bool(c.get("reviewed_by")) for c in page_companies), "skipped": skipped}


def write_sitemaps(companies, skipped=()):
    def urlset(urls):
        body = "".join(f"  <url><loc>{u}</loc><lastmod>{d}</lastmod></url>\n" for u, d in urls)
        return f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n{body}</urlset>\n'
    skipped = set(skipped)
    reviewed = reviewed_company_pages(companies, skipped)
    (ROOT / "static/sitemap-reports.xml").write_text(urlset([(f"{SITE}/reports/{c['slug']}.html", c["collected_at"]) for c in reviewed]))
    lists = []
    for k in CATEGORIES:
        if category_is_indexable(k, companies):
            cs = category_companies(k, companies)
            lists.append((f"{SITE}/lists/{k}.html", max(c["collected_at"] for c in cs)))
    (ROOT / "static/sitemap-lists.xml").write_text(urlset(lists))
    latest = max((c["collected_at"] for c in companies), default="")
    children = (f"{SITE}/sitemap.xml", f"{SITE}/sitemap-reports.xml", f"{SITE}/sitemap-lists.xml")
    body = "".join(
        f"  <sitemap><loc>{url}</loc><lastmod>{latest}</lastmod></sitemap>\n"
        for url in children
    )
    index = (f'<?xml version="1.0" encoding="UTF-8"?>\n'
             f'<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n{body}</sitemapindex>\n')
    (ROOT / "static/sitemap_index.xml").write_text(index)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    r = build(write=not ap.parse_args().check)
    print(json.dumps(r, indent=1, default=str))
    sys.exit(1 if r["problems"] else 0)
