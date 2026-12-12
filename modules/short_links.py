"""First-party short links: /go/{code} → a same-site URL with full UTM tags.

Add a row per channel/creative. Codes are lowercase letters, digits and
hyphens; targets must be site-relative so /go/ can never become an open redirect.
"""
import re
from urllib.parse import parse_qsl, urlencode, urlsplit

_CODE = re.compile(r"^[a-z0-9-]{1,40}$")


def _utm(source: str, medium: str, campaign: str, content: str = "", path: str = "/") -> str:
    q = {"utm_source": source, "utm_medium": medium, "utm_campaign": campaign}
    if content:
        q["utm_content"] = content
    return f"{path}?{urlencode(q)}"


LINKS: dict[str, str] = {
    "li-dm-w1": _utm("linkedin", "dm", "coldstart_w1", "dm_w1"),
    "li-dm-w2": _utm("linkedin", "dm", "coldstart_w2", "dm_w2"),
    "hn": _utm("hackernews", "show_hn", "coldstart_w1"),
    "ih": _utm("indiehackers", "organic_post", "coldstart_w1"),
    "x-bio": _utm("x", "organic_post", "coldstart_w1", "bio"),
    "x-pin": _utm("x", "organic_post", "coldstart_w1", "pinned"),
    "x-zh": _utm("x", "organic_post", "coldstart_w1", "account_zh", "/zh/"),
    "x-en": _utm("x", "organic_post", "coldstart_w1", "account_en"),
    "li-bio": _utm("linkedin", "organic_post", "coldstart_w1", "bio"),
    "li-pin": _utm("linkedin", "organic_post", "coldstart_w1", "pinned"),
    "threads-bio": _utm("threads", "organic_post", "coldstart_w1", "bio"),
    "devto-sw": _utm("devto", "organic_post", "coldstart_w1", "article_similarweb_alternative",
                     "/compare/similarweb.html"),
}


def resolve(code: str, report: str | None = None, tag: str | None = None) -> str | None:
    if not _CODE.match(code or ""):
        return None
    target = LINKS.get(code)
    if not target:
        return None
    parsed = urlsplit(target)
    if (parsed.scheme or parsed.netloc or not parsed.path.startswith("/")
            or parsed.path.startswith("//")):
        return None
    if not report and not tag:
        return target

    query = parse_qsl(parsed.query, keep_blank_values=True)
    normalized_tag = (tag or "").lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", normalized_tag):
        normalized_tag = ""

    path = parsed.path
    normalized_report = (report or "").lower()
    if re.fullmatch(r"(gp|qs|oa|ga)-[a-z0-9]{6,32}", normalized_report):
        if normalized_report.startswith("ga-"):
            path = f"/share/audit/{normalized_report}"
        else:
            zh = parsed.path.startswith("/zh/")
            path = "/zh/growth-plan.html" if zh else "/growth-plan.html"
            report_query = [("job", normalized_report), ("shared", "1")]
            if zh:
                report_query.append(("lang", "zh"))
            query = report_query + query
    if normalized_tag:
        query.append(("utm_term", normalized_tag))

    return f"{path}?{urlencode(query)}" if query else path
