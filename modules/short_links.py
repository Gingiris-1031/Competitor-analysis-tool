"""First-party short links: /go/{code} → a same-site URL with full UTM tags.

Add a row per channel/creative. Codes are lowercase letters, digits and
hyphens; targets must be site-relative so /go/ can never become an open redirect.
"""
import re
from urllib.parse import urlencode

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


def resolve(code: str) -> str | None:
    if not _CODE.match(code or ""):
        return None
    target = LINKS.get(code)
    if not target or not target.startswith("/") or target.startswith("//"):
        return None
    return target
