"""Rebuild /reports/{slug}.html from a current-engine (v2) report snapshot in data/teardowns/{slug}.json.

The page keeps its URL, head styles and site chrome; title, schema and <main> come from the report's verdict card,
actions and evidence list. The full report stays at the shared growth-plan link.
"""
import html
import json
import os
import re
import sys
from urllib.parse import urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE = "https://www.anyrival.com"
KIND = {"keywords": "Search keywords", "posts": "X posts", "social_x": "X profile", "seo": "Search traffic",
        "site_current": "Live website", "pricing": "Pricing page", "social_links": "Social links",
        "web_reviews": "User reviews", "web_launch": "Launch coverage", "seo_competitors": "Search competitors",
        "web_alternatives": "Alternatives lists", "archive": "Website archive", "github": "GitHub",
        "product_hunt": "Product Hunt"}
MONTH = {"01": "January", "02": "February", "03": "March", "04": "April", "05": "May", "06": "June", "07": "July",
         "08": "August", "09": "September", "10": "October", "11": "November", "12": "December"}

e = html.escape


def source_date(raw, collected: str) -> str:
    """Normalise the many date shapes sources return to YYYY-MM-DD; relative ones count back from collection."""
    from datetime import date, timedelta
    from dateutil import parser
    raw = str(raw or "").strip()
    if not raw:
        return ""
    m = re.fullmatch(r"(\d+|an?|one) (day|week|month|year)s? ago", raw, flags=re.I)
    if m:
        n = 1 if m.group(1).lower() in ("a", "an", "one") else int(m.group(1))
        days = {"day": 1, "week": 7, "month": 30, "year": 365}[m.group(2).lower()] * n
        return "~" + (date.fromisoformat(collected) - timedelta(days=days)).isoformat()
    try:
        return parser.parse(raw, default=parser.parse(collected)).date().isoformat()
    except (ValueError, OverflowError):
        return raw


def domain(url: str) -> str:
    host = urlparse(url or "").netloc.lower()
    return host[4:] if host.startswith("www.") else host


def tags(ids) -> str:
    return " ".join(f'<a class="ev-tag" href="#{e(i)}">{e(i)}</a>' for i in ids or [])


def conf(level: str) -> str:
    return f'<span class="badge">{e((level or "n/a").capitalize())} confidence</span>'


def cta_form(placement: str, label: str, value: str, button: str) -> str:
    return (f'<form class="seo-cta" action="/workspace.html" method="get" data-seo-cta data-placement="{placement}" '
            f'data-variant="v1"><label for="seo-cta-{placement}">{e(label)}</label><div class="seo-cta-row">'
            f'<input id="seo-cta-{placement}" name="url" type="text" inputmode="url" autocomplete="url" required '
            f'value="{e(value)}" placeholder="e.g. {e(value or "yourcompetitor.com")}">'
            f'<input type="hidden" name="surface" value="report"><button type="submit">{e(button)}</button></div>'
            f'<p class="seo-cta-note">Free verdict · no card · 30 credits on signup</p></form>')


def page(d: dict, slug: str) -> tuple[str, str, str, str]:
    me, rivals = d["product"]["name"], [c["name"] for c in d["competitors"]]
    rival, rival_dom = rivals[0], domain(d["competitors"][0]["url"])
    vs = f"{me} vs {', '.join(rivals)}"
    y, m, _ = d["collected_at"].split("-")
    when = f"{MONTH[m]} {y}"
    card = d["card"]
    share = f"/growth-plan.html?job={d['job_id']}&shared=1"
    n_src = len(d["evidence"])
    title = f"{vs}: Competitor Analysis and Growth Plan ({when}) | AnyRival"
    desc = (f"{card['verdict']} {n_src} cited sources, quality score {d['score']:g}/100, collected "
            f"{d['collected_at']}.")[:300]

    borrow = "".join(f"<li><p>{e(b['text'])}</p><p class=\"meta\">{conf(b.get('confidence'))} {tags(b.get('evidence'))}</p>"
                     + (f"<p class=\"basis\">How to verify: {e(b['basis'])}</p>" if b.get("basis") else "") + "</li>"
                     for b in card.get("borrow") or [])
    avoid = "".join(f"<li><p>{e(a['text'])}</p><p class=\"meta\">{conf(a.get('confidence'))} {tags(a.get('evidence'))}</p></li>"
                    for a in card.get("avoid") or [])
    actions = "".join(
        f"<tr><td><strong>{e(a['action'])}</strong><p class=\"why\">{e(a.get('why') or '')}</p></td>"
        f"<td>{e(a.get('metric') or '')}</td><td>{e(a.get('stop_rule') or '')}</td>"
        f"<td>{e(a.get('owner') or '')}<br><span class=\"faint\">{e(a.get('budget') or '')}</span></td>"
        f"<td>{conf(a.get('confidence'))}<br>{tags(a.get('evidence'))}</td></tr>"
        for a in card.get("actions") or [])
    chapters = "".join(f"<li>{e(c)}</li>" for c in d["chapters"])
    sources = "".join(
        f"<tr id=\"{e(s['id'])}\"><td class=\"font-mono\">{e(s['id'])}</td><td>{e(s.get('entity') or '')}</td>"
        f"<td>{e(KIND.get(s.get('kind'), (s.get('kind') or '').replace('_', ' ')))}</td>"
        f"<td><a href=\"{e(s.get('url') or '#')}\" rel=\"nofollow noopener\" target=\"_blank\">{e(domain(s.get('url')) or 'source')}</a></td>"
        f"<td class=\"font-mono\">{e(source_date(s.get('date'), d['collected_at']))}</td></tr>"
        for s in d["evidence"])
    pivots = card.get("pivots") or {}
    channel = card.get("best_channel") or {}

    main = f"""<main class="max-w-5xl mx-auto px-6 pt-10 pb-24 v2-teardown" data-seo-template="report">
  <div class="vis-hero mb-10">
    <span class="section-eyebrow">AnyRival report · current engine</span>
    <h1 class="font-serif text-4xl md:text-6xl leading-[0.95] tracking-tight text-[color:var(--ink)] mt-4 mb-5">{e(vs)}: competitor analysis and growth plan ({e(when)})</h1>
    <p class="text-lg text-[color:var(--ink-muted)] max-w-3xl leading-relaxed mb-6">We ran <a href="{e(d['product']['url'])}" rel="nofollow noopener" class="underline">{e(domain(d['product']['url']))}</a> against <a href="{e(d['competitors'][0]['url'])}" rel="nofollow noopener" class="underline">{e(rival_dom)}</a> through AnyRival. Every finding below links to a dated public source; the full report has {len(d['chapters'])} chapters.</p>
    <div class="flex items-center gap-3 flex-wrap mb-6">
      <span class="badge">Quality score {d['score']:g}/100</span>
      <span class="badge">{d['unresolved_redlines']} unresolved redlines</span>
      <span class="badge">{n_src} cited sources</span>
      <span class="badge font-mono">Collected {e(d['collected_at'])}</span>
    </div>
    <a class="btn-primary inline-block rounded-full px-6 py-3 font-medium" href="{share}" data-seo-cta data-placement="hero" data-variant="v1">Read the full report, free →</a>
  </div>

  <section class="card p-6 md:p-8 mb-10">
    <span class="section-eyebrow">Verdict</span>
    <p class="font-serif text-2xl md:text-3xl leading-snug mt-3 mb-4">{e(card['verdict'])}</p>
    <p class="meta">{conf(card.get('verdict_confidence'))} {tags(card.get('verdict_evidence'))}</p>
    <div class="grid md:grid-cols-2 gap-6 mt-6">
      <div><h2 class="font-serif text-xl mb-2">Best acquisition channel for {e(me)}</h2><p>{e(channel.get('text') or 'Not determined.')}</p><p class="meta">{conf(channel.get('confidence'))} {tags(channel.get('evidence'))}</p></div>
      <div><h2 class="font-serif text-xl mb-2">How {e(rival)} has repositioned</h2><p>{e(pivots.get('text') or 'Not determined.')}</p><p class="meta">{conf(pivots.get('confidence'))} {tags(pivots.get('evidence'))}</p></div>
    </div>
  </section>

  <section class="grid md:grid-cols-2 gap-6 mb-10">
    <div class="card-subtle p-6"><h2 class="font-serif text-2xl mb-4">What {e(me)} should borrow from {e(rival)}</h2><ol class="v2-list">{borrow}</ol></div>
    <div class="card-subtle p-6"><h2 class="font-serif text-2xl mb-4">What {e(me)} should not copy</h2><ol class="v2-list">{avoid}</ol></div>
  </section>

  {cta_form("inline", f"Run the same analysis on {rival} or any other competitor: where their traffic comes from and what to do about it.", rival_dom, f"Analyze {rival} →")}

  <section class="mb-10">
    <h2 class="font-serif text-3xl mb-2">Do this month</h2>
    <p class="text-[color:var(--ink-muted)] mb-4">Each action has a success metric and a stop rule, so you know when to drop it.</p>
    <div class="overflow-x-auto card"><table><thead><tr><th>Action</th><th>Success metric</th><th>Stop rule</th><th>Owner and budget</th><th>Evidence</th></tr></thead><tbody>{actions}</tbody></table></div>
  </section>

  <section class="card-subtle p-6 mb-10">
    <h2 class="font-serif text-2xl mb-3">What the full report covers</h2>
    <ol class="v2-chapters">{chapters}</ol>
    <a class="btn-primary inline-block rounded-full px-6 py-3 font-medium mt-4" href="{share}" data-seo-cta data-placement="body" data-variant="v1">Open the full {e(vs)} report →</a>
  </section>

  <section class="mb-10">
    <h2 class="font-serif text-3xl mb-2">Sources</h2>
    <p class="text-[color:var(--ink-muted)] mb-4">Third-party traffic and keyword figures are estimates. Evidence IDs in the text point to these rows.</p>
    <div class="overflow-x-auto card"><table><thead><tr><th>ID</th><th>Company</th><th>Type</th><th>Source</th><th>Collected</th></tr></thead><tbody>{sources}</tbody></table></div>
  </section>

  <section class="card-subtle p-6 mb-10">
    <h2 class="font-serif text-2xl mb-3">How this report was checked</h2>
    <p>The report went through {d['review_rounds']} review round{'s' if d['review_rounds'] != 1 else ''} and scored {d['score']:g}/100 with {d['unresolved_redlines']} unresolved redlines. AnyRival only delivers reports that score at least 70 with no unresolved redlines (unsourced numbers, conclusions that contradict the data, or mixed-up companies); reports below that line are refunded.</p>
  </section>

  {cta_form("end", "Get the same verdict for your own market.", "", "Get the free verdict")}
  <p class="text-xs text-[color:var(--ink-faint)] mt-8">Generated by <a href="/" class="underline">AnyRival</a> · Report {e(d['job_id'])} · Data collected {e(d['collected_at'])}</p>
</main>"""

    schema = [
        {"@context": "https://schema.org", "@type": "Article", "headline": f"{vs}: competitor analysis and growth plan ({when})",
         "description": desc, "datePublished": d["collected_at"], "dateModified": d["collected_at"],
         "mainEntityOfPage": f"{SITE}/reports/{slug}.html",
         "author": {"@type": "Organization", "name": "AnyRival", "url": SITE + "/"},
         "publisher": {"@type": "Organization", "name": "AnyRival", "alternateName": "Analook", "url": SITE + "/",
                       "logo": {"@type": "ImageObject", "url": SITE + "/assets/og/homepage.png"}},
         "about": [{"@type": "Organization", "name": me, "url": d["product"]["url"]}]
                  + [{"@type": "Organization", "name": c["name"], "url": c["url"]} for c in d["competitors"]]},
        {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "AnyRival", "item": SITE + "/"},
            {"@type": "ListItem", "position": 2, "name": "Reports", "item": SITE + "/reports/"},
            {"@type": "ListItem", "position": 3, "name": vs, "item": f"{SITE}/reports/{slug}.html"}]},
    ]
    ld = "".join(f'<script type="application/ld+json">{json.dumps(s, ensure_ascii=False)}</script>' for s in schema)
    return title, desc, ld, main


def extract_teardown(view: dict) -> dict:
    markdown = view.get("markdown") or ""
    collected = re.search(r"(?m)^Collected on:\s*(\d{4}-\d{2}-\d{2})\b", markdown)
    if not collected:
        raise ValueError("report markdown is missing its collection date")
    quality = view.get("quality") or []
    if not quality:
        raise ValueError("report is missing quality review rounds")
    evidence = view.get("evidence") or []
    chapters = re.findall(r"(?m)^## ((?:A|B)\d+\.\s+.+?)\s*$", markdown)
    return {
        "job_id": view["job_id"],
        "product": {"name": view["product"]["name"], "url": view["product"]["url"]},
        "competitors": [
            {"name": rival["name"], "url": rival["url"]}
            for rival in view["competitors"]
        ],
        "collected_at": collected.group(1),
        "score": view["score"],
        "unresolved_redlines": len(quality[-1]["redlines"]),
        "review_rounds": len(quality),
        "card": view["card"],
        "evidence": [
            {key: source[key] for key in ("id", "entity", "kind", "url", "date")}
            for source in evidence
        ],
        "chapters": chapters,
    }


STYLE = """<style>
.v2-teardown .meta{margin-top:.5rem;font-size:12px;color:var(--ink-muted)}
.v2-teardown .ev-tag{font-family:"JetBrains Mono",Menlo,monospace;font-size:11px;padding:1px 6px;border:1px solid var(--border);border-radius:6px;color:var(--ink-muted);text-decoration:none;margin-left:2px}
.v2-teardown .v2-list{list-style:decimal;padding-left:1.2rem;display:grid;gap:1rem}
.v2-teardown .v2-chapters{columns:2;list-style:none;padding:0;color:var(--ink-muted);font-size:14px;line-height:1.9}
.v2-teardown .basis{font-size:12px;color:var(--ink-faint);margin-top:.35rem}
.v2-teardown .why{font-size:13px;color:var(--ink-muted);margin-top:.35rem}
.v2-teardown .faint{font-size:12px;color:var(--ink-faint)}
.v2-teardown tr:target{background:rgba(127,167,127,.14)}
.v2-teardown .seo-cta{margin:0 0 2.5rem}
@media(max-width:640px){.v2-teardown .v2-chapters{columns:1}}
</style>"""


def build(slug: str) -> None:
    d = json.load(open(os.path.join(ROOT, "data", "teardowns", f"{slug}.json"), encoding="utf-8"))
    path = os.path.join(ROOT, "static", "reports", f"{slug}.html")
    doc = open(path, encoding="utf-8").read()
    title, desc, ld, main = page(d, slug)
    t, de = e(title, quote=False), e(desc)
    doc = re.sub(r"<title>.*?</title>", lambda _: f"<title>{t}</title>", doc, count=1, flags=re.S)
    doc = re.sub(r'<meta name="description" content="[^"]*">', lambda _: f'<meta name="description" content="{de}">', doc, count=1)
    doc = re.sub(r'<meta property="og:title" content="[^"]*">', lambda _: f'<meta property="og:title" content="{t}">', doc, count=1)
    doc = re.sub(r'<meta property="og:description" content="[^"]*">', lambda _: f'<meta property="og:description" content="{de}">', doc, count=1)
    doc = re.sub(r'\s*<script type="application/ld\+json">.*?</script>', "", doc, flags=re.S)
    doc = re.sub(r'\s*<style id="v2-teardown">.*?</style>', "", doc, flags=re.S)
    if "/css/seo-cta.css" not in doc:
        doc = doc.replace("</head>", '<link href="/css/seo-cta.css?v=20261212" rel="stylesheet"/>\n</head>', 1)
    doc = doc.replace("</head>", ld + "\n" + STYLE.replace("<style>", '<style id="v2-teardown">', 1) + "\n</head>", 1)
    doc = re.sub(r'(<nav class="ac-crumbs".*?<span aria-current="page">).*?(</span>)',
                 lambda m: m.group(1) + e(f"{d['product']['name']} vs {d['competitors'][0]['name']}") + m.group(2), doc, count=1, flags=re.S)
    doc = re.sub(r"<main\b.*?</main>", lambda _: main, doc, count=1, flags=re.S)
    if "/js/seo-cta.js" not in doc:
        doc = doc.replace("</body>", '<script src="/js/seo-cta.js?v=20261212" defer></script>\n</body>', 1)
    open(path, "w", encoding="utf-8").write(doc)
    print("built", path)


if __name__ == "__main__":
    for s in sys.argv[1:] or [f[:-5] for f in sorted(os.listdir(os.path.join(ROOT, "data", "teardowns")))]:
        build(s)
