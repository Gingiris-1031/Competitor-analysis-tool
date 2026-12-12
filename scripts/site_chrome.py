"""Write the shared AnyRival header and footer into every static page.

Re-run after adding a page: python3 scripts/site_chrome.py
Pages whose header carries the sign-in widget (id="auth-btn") keep their own header.
"""
import html
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "static"
SKIP = {"auth-canary.html", "unsubscribe.html", "growth-plan.html", "zh/growth-plan.html"}
# App pages that keep their own layout but take the shared header.
HEADER_ONLY = {"growth-plan.html", "zh/growth-plan.html"}
PAIRS = {
    "index.html": "zh/index.html", "workspace.html": "zh/workspace.html", "growth-audit.html": "zh/growth-audit.html",
    "open-source-growth-attribution.html": "zh/open-source-growth-attribution.html", "pricing.html": "zh/pricing.html",
    "contact.html": "zh/contact.html", "partners.html": "zh/partners.html", "reports/index.html": "zh/reports/index.html",
    "docs/mcp.html": "zh/docs/mcp.html", "privacy.html": "zh/privacy.html", "terms.html": "zh/terms.html",
    "comparison.html": "zh/comparison.html", "autopilot.html": "zh/autopilot.html", "blog/index.html": "zh/blog/index.html",
    "growth-plan.html": "zh/growth-plan.html", "docs/mcp-guide.html": "zh/docs/mcp-guide.html",
    "account.html": "zh/account.html",
    # One file, served in Chinese by the /zh/scorecard and /zh/timeline routes.
    "scorecard.html": "zh/scorecard", "timeline.html": "zh/timeline",
}
# The language link keeps the query and hash, so ?job=, ?url= and anchors survive a switch.
KEEP = ' onclick="location.href=this.pathname+location.search+location.hash;return false"'
ZH_OF = {k: v for k, v in PAIRS.items()}
EN_OF = {v: k for k, v in PAIRS.items()}
APP_HEADERS = {"index.html", "zh/index.html", "workspace.html", "zh/workspace.html", "growth-audit.html", "zh/growth-audit.html",
               "account.html", "zh/account.html"}
CSS = '<link href="/css/site-chrome.css?v=20261212" rel="stylesheet"/>'


def url(rel: str) -> str:
    rel = rel.removesuffix("index.html")
    return "/" + rel


def L(zh: bool, path_en: str) -> str:
    rel = path_en.lstrip("/")
    rel = rel + "index.html" if rel.endswith("/") or rel == "" else rel
    return url(ZH_OF[rel]) if zh and rel in ZH_OF else path_en


T = {
    "products": ("Products", "产品"), "reports": ("Sample reports", "样例报告"), "compare": ("Compare", "对比"),
    "mcp": ("MCP & API", "MCP 与 API"), "blog": ("Blog", "博客"), "pricing": ("Pricing", "定价"), "partners": ("Partners", "合作伙伴"), "cta": ("Open app", "进入工作台"),
    "lang": ("中文", "EN"), "nav": ("Main", "主导航"), "home": ("Home", "首页"),
}
PRODUCTS = [
    ("/workspace.html", "Competitor report", "竞品研究报告", "Traffic, keywords, pricing and positioning", "流量、关键词、定价与定位"),
    ("/growth-audit.html", "Growth Audit", "产品增长诊断", "Your product against the market", "你的产品对比市场"),
    ("/open-source-growth-attribution.html", "Open-source diagnosis", "开源项目诊断", "Stars, community and launch plan", "星标、社区与发布计划"),
    ("/autopilot.html", "Growth Autopilot", "增长自动巡检", "Weekly competitor monitoring", "每周竞品监控"),
    ("/docs/mcp.html", "MCP & API", "MCP 与 API", "Run AnyRival inside Claude or Cursor", "在 Claude、Cursor 里调用"),
]
SECTIONS = {"blog": ("Blog", "博客", "/blog/"), "compare": ("Compare", "对比", "/comparison.html"),
            "alternatives": ("Alternatives", "替代方案", "/alternatives/"), "reports": ("Sample reports", "样例报告", "/reports/"),
            "research": ("Research", "研究", "/research/")}

FOOTER = [
    (("Product", "产品"), [("/workspace.html", "Competitor report", "竞品研究报告"), ("/growth-audit.html", "Growth Audit", "产品增长诊断"),
        ("/open-source-growth-attribution.html", "Open-source diagnosis", "开源项目诊断"), ("/autopilot.html", "Growth Autopilot", "增长自动巡检"),
        ("/timeline.html", "Website timeline", "官网演进时间线"), ("/scorecard.html", "Growth scorecard", "增长记分卡"),
        ("/docs/mcp.html", "MCP & API", "MCP 与 API"), ("/pricing.html", "Pricing", "定价")]),
    (("Reports & research", "报告与研究"), [("/reports/", "All sample reports", "全部样例报告"), ("/reports/cursor.html", "Cursor teardown", "Cursor 拆解"),
        ("/reports/linear.html", "Linear teardown", "Linear 拆解"), ("/reports/vercel.html", "Vercel teardown", "Vercel 拆解"),
        ("/research/", "Research", "研究"), ("/research/competitive-intelligence-market-2026.html", "CI market map 2026", "2026 竞品情报市场地图")]),
    (("Compare", "对比"), [("/compare/similarweb.html", "AnyRival vs SimilarWeb", "AnyRival 对比 SimilarWeb"), ("/compare/semrush.html", "AnyRival vs Semrush", "AnyRival 对比 Semrush"),
        ("/compare/ahrefs.html", "AnyRival vs Ahrefs", "AnyRival 对比 Ahrefs"), ("/compare/crayon.html", "AnyRival vs Crayon", "AnyRival 对比 Crayon"),
        ("/compare/klue.html", "AnyRival vs Klue", "AnyRival 对比 Klue"), ("/compare/visualping.html", "AnyRival vs Visualping", "AnyRival 对比 Visualping"),
        ("/compare/owler.html", "AnyRival vs Owler", "AnyRival 对比 Owler"), ("/comparison.html", "All comparisons", "全部对比")]),
    (("Alternatives", "替代方案"), [("/alternatives/similarweb.html", "SimilarWeb alternatives", "SimilarWeb 替代方案"), ("/alternatives/semrush.html", "Semrush alternatives", "Semrush 替代方案"),
        ("/alternatives/ahrefs.html", "Ahrefs alternatives", "Ahrefs 替代方案"), ("/alternatives/klue.html", "Klue alternatives", "Klue 替代方案"),
        ("/alternatives/crayon.html", "Crayon alternatives", "Crayon 替代方案"), ("/alternatives/moz.html", "Moz alternatives", "Moz 替代方案"),
        ("/alternatives/spyfu.html", "SpyFu alternatives", "SpyFu 替代方案"), ("/alternatives/", "All alternatives", "全部替代方案")]),
    (("Resources", "资源"), [("/blog/", "Blog", "博客"), ("/blog/competitive-analysis-guide-2026.html", "Competitive analysis guide", "竞品分析指南"),
        ("/blog/competitive-analysis-template-2026.html", "Competitive analysis template", "竞品分析模板"),
        ("/blog/how-to-find-competitor-traffic-sources.html", "Find competitor traffic sources", "查竞品流量来源"),
        ("/blog/product-hunt-launch-strategy.html", "Product Hunt launch strategy", "Product Hunt 发布策略"),
        ("https://gingiris.tools/", "Gingiris growth playbooks", "Gingiris 增长手册"), ("/llms.txt", "llms.txt", "llms.txt")]),
    (("Company", "公司"), [("https://gingiris.com/", "Gingiris", "Gingiris"), ("/contact.html", "Contact", "联系我们"), ("/partners.html", "Partners", "合作伙伴"),
        ("/terms.html", "Terms", "服务条款"), ("/privacy.html", "Privacy", "隐私政策")]),
]
ABOUT = ("AnyRival (formerly Analook) is an evidence-led competitor research and growth diagnosis tool by Gingiris, the growth team behind "
         "30+ Product Hunt #1 launches. Every finding links to a public source and states its gaps instead of guessing.",
         "AnyRival（原 Analook）是 Gingiris 出品的竞品研究与增长诊断工具。Gingiris 团队操盘过 30+ 次 Product Hunt 日榜第一。"
         "每条结论都对应公开来源，缺的数据如实说明，不靠猜。")


def ext(href: str) -> str:
    return ' rel="noopener" target="_blank"' if href.startswith("http") else ""


def _div_at(s: str, i: int) -> str:
    depth, j = 0, i
    for m in re.finditer(r"<div\b|</div>", s[i:]):
        depth += 1 if m.group(0) != "</div>" else -1
        if depth == 0:
            return s[i:i + m.end()]
    raise ValueError("unbalanced div")


def app_actions(old: str, rel: str) -> str:
    """Carry the page's working sign-in widget and language switch into the shared header."""
    lang = (re.search(r'<a\b[^>]*id="lang-switch-btn".*?</a>(\s*<script>.*?</script>)?', old, re.S)
            or re.search(r'<a\b[^>]*hreflang=[^>]*>.*?</a>', old, re.S)
            or re.search(r'<a\b[^>]*>\s*(?:EN|English|ZH|中文)\s*</a>', old))
    btn = re.search(r'<button\b[^>]*id="auth-btn".*?</button>', old, re.S)
    area = _div_at(old, re.search(r'<div\b[^>]*id="auth-user-area"', old).start())
    zh = rel.startswith("zh/")
    lang_html = (re.sub(r'class="[^"]*"', 'class="ac-lang"', lang.group(0), count=1) if lang else
                 f'<a class="ac-lang" href="{url(EN_OF[rel] if zh else ZH_OF[rel])}" hreflang="{"en" if zh else "zh"}"{KEEP}>{T["lang"][int(zh)]}</a>')
    return f'<div class="ac-actions">{lang_html}{btn.group(0)}{area}</div>'


def header(rel: str, zh: bool, actions: str = "") -> str:
    i = 1 if zh else 0
    other = EN_OF.get(rel) if zh else ZH_OF.get(rel)
    lang_href = url(other) if other else ("/" if zh else "/zh/")
    drop = "".join(f'<a href="{L(zh, h)}"><b>{(cn if zh else en)}</b><small>{(dcn if zh else den)}</small></a>'
                   for h, en, cn, den, dcn in PRODUCTS)
    links = "".join(f'<a href="{L(zh, h)}">{T[k][i]}</a>' for k, h in
                    (("reports", "/reports/"), ("compare", "/comparison.html"), ("mcp", "/docs/mcp.html"),
                     ("blog", "/blog/"), ("pricing", "/pricing.html"), ("partners", "/partners.html")))
    return (f'<!-- ac:header --><header class="ac-header"><div class="ac-bar">'
            f'<a class="ac-brand" href="{"/zh/" if zh else "/"}" aria-label="AnyRival {T["home"][i]}">AnyRival</a>'
            f'<a class="ac-by" href="https://gingiris.com/" rel="noopener" target="_blank"><img alt="Gingiris" height="24" src="/assets/brand-vnext/gingiris-logo.svg" width="76"/></a>'
            f'<nav class="ac-nav" aria-label="{T["nav"][i]}"><details class="ac-menu"><summary>{T["products"][i]}</summary>'
            f'<div class="ac-drop">{drop}</div></details>{links}</nav>'
            + (actions or f'<div class="ac-actions"><a class="ac-lang" href="{lang_href}" hreflang="{"en" if zh else "zh"}"{KEEP}>{T["lang"][i]}</a>'
               f'<a class="ac-cta" href="{L(zh, "/workspace.html")}">{T["cta"][i]} ↗</a></div>') + '</div>'
            f'{crumbs(rel, zh)}</header><!-- /ac:header -->')


def crumbs(rel: str, zh: bool) -> str:
    parts = rel.removeprefix("zh/").split("/")
    if len(parts) != 2 or parts[0] not in SECTIONS or parts[1] == "index.html":
        return ""
    en, cn, href = SECTIONS[parts[0]]
    s = re.sub(r"<!-- ac:header -->.*?<!-- /ac:header -->", "", (ROOT / rel).read_text(errors="ignore"), flags=re.S)
    if re.search(r'aria-label="[Bb]readcrumb"|class="[^"]*\bbreadcrumb', s):
        return ""
    m = re.search(r"<h1[^>]*>(.*?)</h1>", s, re.S) or re.search(r"<title>(.*?)</title>", s, re.S)
    title = html.unescape(re.sub(r"<[^>]+>|\s+", " ", m.group(1))).strip() if m else ""
    if len(title) > 110:
        title = title[:110].rsplit(" ", 1)[0] + "…"
    i = 1 if zh else 0
    return (f'<nav class="ac-crumbs" aria-label="Breadcrumb"><a href="{"/zh/" if zh else "/"}">{T["home"][i]}</a><span>/</span>'
            f'<a href="{href}">{cn if zh else en}</a><span>/</span><span aria-current="page">{html.escape(title)}</span></nav>')


def footer(zh: bool) -> str:
    i = 1 if zh else 0
    cols = "".join(
        f'<div><h2>{title[i]}</h2><ul>' + "".join(f'<li><a href="{L(zh, h)}"{ext(h)}>{(cn if zh else en)}</a></li>' for h, en, cn in items) + "</ul></div>"
        for title, items in FOOTER)
    legal = ("© 2026 Gingiris. 保留所有权利。", "© 2026 Gingiris. All rights reserved.")[0 if zh else 1]
    return (f'<!-- ac:footer --><footer class="ac-footer"><div class="ac-wrap"><div class="ac-about">'
            f'<a class="ac-brand" href="{"/zh/" if zh else "/"}">AnyRival</a><p>{ABOUT[i]}</p>'
            f'<a class="ac-gingiris" href="https://gingiris.com/" rel="noopener" target="_blank">{("A Gingiris product ↗", "Gingiris 出品 ↗")[i]}</a></div>'
            f'<div class="ac-cols">{cols}</div><div class="ac-legal"><span>{legal}</span><span>anyrival.com</span></div></div></footer><!-- /ac:footer -->')


NOTE = re.compile(r"written by|updated|reviewed|estimate|source|disclaim|作者|更新|来源|估算", re.I)


def _keep_note(m) -> str:
    """Short old footers holding bylines, dates or data caveats stay as a note; link-list site footers go."""
    text = re.sub(r"<[^>]+>", " ", m.group(1))
    keep = NOTE.search(text) and m.group(1).count("<a ") <= 5
    return f'<div class="ac-page-note">{m.group(1)}</div>' if keep else ""


def alternates(rel: str, s: str) -> str:
    """Paired pages declare both language versions to search engines."""
    en = EN_OF.get(rel, rel)
    if en not in ZH_OF or 'hreflang="zh' in s.split("</head>", 1)[0]:
        return s
    base = "https://www.anyrival.com"
    links = "".join(f'<link rel="alternate" hreflang="{h}" href="{base}{url(r)}"/>\n'
                    for h, r in (("en", en), ("zh", ZH_OF[en]), ("x-default", en)))
    return s.replace("</head>", links + "</head>", 1)


CONTENT_CSS = '<link href="/css/vis-content.css?v=20261209" rel="stylesheet"/>'
TOOL_PAGES = {"comparison.html", "zh/comparison.html", "timeline.html", "scorecard.html", "autopilot.html", "zh/autopilot.html"}
EMOJI = re.compile("(?:[\U0001F300-\U0001FAFF\u2600-\u2712\u2719-\u27BF\u2B50\u2B06\u2194-\u21AA\u231A-\u23FF][\uFE0F\u200D]?)+\\s*")


def _hero(s: str) -> str:
    """Mark the page title block so vis-content.css can give it the full-width green band used on the homepage."""
    m = re.search(r"<h1\b", s)
    if not m or "vis-hero" in s:
        return s
    main = s.rfind("<main", 0, m.start())
    for o in re.finditer(r"<div\b([^>]*)>", s[main:m.start()] if main >= 0 else ""):
        start = main + o.start()
        block = _div_at(s, start)
        if start + len(block) > m.start() and len(block) < 3000 and "card" not in o.group(1):
            cls = re.search(r'class="([^"]*)"', o.group(0))
            tag = (o.group(0).replace(cls.group(0), f'class="vis-hero {cls.group(1)}"') if cls
                   else o.group(0).replace("<div", '<div class="vis-hero"', 1))
            return s[:start] + tag + s[start + len(o.group(0)):]
    before = re.search(r"(<p\b[^>]*>(?:(?!</p>).){0,400}</p>\s*)$", s[:m.start()], re.S)
    a = before.start(1) if before else m.start()
    end = s.index("</h1>", m.start()) + 5
    after = re.match(r"\s*<p\b[^>]*>(.*?)</p>", s[end:], re.S)
    if after and len(re.sub(r"<[^>]+>", "", after.group(1))) <= 260:
        end += after.end()
    return s[:a] + '<div class="vis-hero">' + s[a:end] + "</div>" + s[end:]


def content_page(rel: str, s: str) -> str:
    """Brand layer for reading pages (docs, reports, blog, compare, alternatives, research, legal)."""
    if rel in APP_HEADERS or "<main" not in s:
        return s
    if "vis-content.css" not in s:
        s = s.replace("</head>", CONTENT_CSS + "\n</head>", 1)
    if "vis-page" not in s:
        s = re.sub(r"<body\b([^>]*?)class=\"", r'<body\1class="vis-page ', s, count=1) if re.search(r"<body\b[^>]*class=\"", s) \
            else s.replace("<body", '<body class="vis-page"', 1)
    if rel not in TOOL_PAGES:
        s = _hero(s)
    a, b = s.find("<main"), s.find("</main>")
    if a >= 0 and b > a:
        body = re.sub(r"(<(?:h[1-6]|li|div|span|summary|strong|b|p|a|td|th|button)\b[^>]*>\s*)" + EMOJI.pattern, r"\1", s[a:b])
        s = s[:a] + body + s[b:]
    return s


def apply(rel: str) -> bool:
    p = ROOT / rel
    s = orig = p.read_text()
    zh = rel.startswith("zh/")
    hm = re.search(r"<!-- ac:header -->.*?<!-- /ac:header -->", s, re.S) or re.search(r"<header\b.*?</header>", s, re.S)
    if hm and not hm.group(0).startswith("<!-- ac:") and rel in APP_HEADERS:
        new = header(rel, zh, app_actions(hm.group(0), rel))
        if 'id="workspace-home"' in hm.group(0):
            new = new.replace('<a class="ac-brand"', '<a class="ac-brand" id="workspace-home"', 1)
        s = s[:hm.start()] + new + s[hm.end():]
    elif hm and 'id="auth-btn"' not in hm.group(0) and "<script" not in hm.group(0):
        s = s[:hm.start()] + header(rel, zh) + s[hm.end():]
    s = re.sub(r"<!-- ac:footer -->.*?<!-- /ac:footer -->\n?", "", s, flags=re.S)
    s = re.sub(r"[ \t]*<footer\b[^>]*>(.*?)</footer>", _keep_note, s, flags=re.S)
    s = s.replace("</body>", footer(zh) + "\n</body>", 1)
    s = alternates(rel, s)
    if "site-chrome.css" not in s:
        s = s.replace("</head>", CSS + "\n</head>", 1)
    s = content_page(rel, s)
    if s != orig:
        p.write_text(s)
    return s != orig


def header_only(rel: str) -> bool:
    p = ROOT / rel
    s = orig = p.read_text()
    s = re.sub(r"<!-- ac:header -->.*?<!-- /ac:header -->", lambda _: header(rel, rel.startswith("zh/")), s, count=1, flags=re.S)
    if "site-chrome.css" not in s:
        s = s.replace("</head>", CSS + "\n</head>", 1)
    if s != orig:
        p.write_text(s)
    return s != orig


def zh_chrome(doc: str, rel: str) -> str:
    """Chinese header and footer for a page whose Chinese version is a route over the English file."""
    doc = re.sub(r"<!-- ac:header -->.*?<!-- /ac:header -->", lambda _: header(rel, True), doc, count=1, flags=re.S)
    return re.sub(r"<!-- ac:footer -->.*?<!-- /ac:footer -->", lambda _: footer(True).strip(), doc, count=1, flags=re.S)


if __name__ == "__main__":
    changed = [str(p.relative_to(ROOT)) for p in sorted(ROOT.rglob("*.html"))
               if str(p.relative_to(ROOT)) not in SKIP and apply(str(p.relative_to(ROOT)))]
    changed += [rel for rel in sorted(HEADER_ONLY) if header_only(rel)]
    print(f"{len(changed)} pages updated")
