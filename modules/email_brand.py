"""AnyRival email look, shared by every email we send to users.

Text and colour only: no images and no web fonts, so the email looks the same with images
blocked and reads like a letter rather than a promotion.
"""
import html
import logging
import os

import httpx

log = logging.getLogger(__name__)

FROM = "Iris at AnyRival <notify@mail.anyrival.com>"
REPLY_TO = "iris.wei@gingiris.com"
SITE = "https://www.anyrival.com"

INK, MUTED, GREEN, SOFT, BLUE = "#000000", "#525950", "#C0D696", "#F3F5EC", "#B0D5DF"
SERIF = "'Josefin Slab',Georgia,'Times New Roman',serif"
SANS = "-apple-system,BlinkMacSystemFont,'Segoe UI',Arial,'PingFang SC','Microsoft YaHei',sans-serif"
_TEXT = f"font:15px/1.7 {SANS};color:#222222"


def esc(s) -> str:
    return html.escape(str(s if s is not None else ""), quote=True)


def postal_address() -> str:
    """CAN-SPAM wants a postal address in emails that sell something; set EMAIL_POSTAL_ADDRESS on the server."""
    return (os.environ.get("EMAIL_POSTAL_ADDRESS") or "").strip()


def para(inner_html: str, *, margin: str = "0 0 14px", style: str = "") -> str:
    return f'<p style="margin:{margin};{style}">{inner_html}</p>'


def link(url: str, label: str, *, color: str = INK) -> str:
    return f'<a href="{esc(url)}" style="color:{color};text-decoration:underline">{esc(label)}</a>'


def button(url: str, label: str) -> str:
    return (f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="margin:8px 0 18px">'
            f'<tr><td style="border-radius:999px;background:{INK}">'
            f'<a href="{esc(url)}" style="display:inline-block;padding:13px 24px;font:700 15px/1 {SANS};'
            f'color:#ffffff;text-decoration:none;border-radius:999px">{esc(label)} &rarr;</a></td></tr></table>')


def callout(label: str, text: str = "", *, inner_html: str = "") -> str:
    """Soft green card with a small caps label: the one thing the reader should see first."""
    return (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
            f'style="background:{SOFT};border-left:4px solid {GREEN};border-radius:12px;margin:0 0 14px">'
            f'<tr><td style="padding:16px 18px">'
            f'<p style="margin:0 0 6px;font:700 12px/1.4 {SANS};letter-spacing:.06em;text-transform:uppercase;'
            f'color:{MUTED}">{esc(label)}</p>'
            + (f'<div style="margin:0;{_TEXT}">{inner_html}</div>' if inner_html else
               f'<p style="margin:0;font:700 19px/1.4 {SERIF};color:{INK}">{esc(text)}</p>')
            + '</td></tr></table>')


def bullets(items: list[str]) -> str:
    rows = "".join(f'<tr><td style="padding:0 10px 8px 0;vertical-align:top;{_TEXT}">&ndash;</td>'
                   f'<td style="padding:0 0 8px;{_TEXT}">{esc(i)}</td></tr>' for i in items)
    return f'<table role="presentation" cellpadding="0" cellspacing="0" border="0">{rows}</table>'


def signature() -> str:
    return para(f'Iris<br><span style="color:{MUTED}">AnyRival</span>', margin="0 0 4px")


def page(*, lang: str, title: str, body_html: str, preheader: str = "", footer_html: str = "") -> str:
    """One bordered card on white, green rule and text wordmark on top, small grey footer below."""
    zh = lang == "zh"
    pre = (f'<div style="display:none;max-height:0;overflow:hidden;opacity:0;color:#ffffff">{esc(preheader)}'
           + "&#8199;&#65279;&#847;" * 12 + "</div>") if preheader else ""
    address = postal_address()
    foot = "<br>".join(x for x in (footer_html, f"Gingiris · {esc(address)}" if address else "",
                                    f'AnyRival · <span style="background:{BLUE};padding:1px 6px;border-radius:999px;'
                                    f'color:{INK}">A Gingiris product</span>') if x)
    return f'''<!doctype html>
<html lang="{"zh-CN" if zh else "en"}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light"><title>{esc(title)}</title>
<style>@media (max-width:480px){{.px{{padding-left:22px!important;padding-right:22px!important}}}}</style></head>
<body style="margin:0;padding:0;background:#ffffff;color:{INK}">{pre}
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:#ffffff"><tr><td align="center" style="padding:24px 12px">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:560px;border:1px solid {INK};border-radius:24px">
<tr><td class="px" style="padding:32px 32px 8px">
<div style="height:4px;line-height:4px;font-size:0;background:{GREEN};border-radius:2px">&nbsp;</div>
<p style="margin:22px 0 0;font:700 26px/1 {SERIF};letter-spacing:-0.5px;color:{INK}">AnyRival</p></td></tr>
<tr><td class="px" style="padding:20px 32px 28px;{_TEXT}">{body_html}</td></tr>
</table>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:560px"><tr>
<td class="px" style="padding:16px 32px;font:12px/1.6 {SANS};color:#666666">{foot}</td></tr></table>
</td></tr></table>
</body></html>'''


async def send(*, to: str, subject: str, html_body: str, text: str = "", campaign: str,
               headers: dict | None = None, reply_to: str | None = REPLY_TO, sender: str = FROM,
               tags: list[dict] | None = None) -> str | None:
    """Send through Resend. Returns the message id, or None. Callers treat email as best-effort."""
    key = (os.environ.get("RESEND_API_KEY") or "").strip()
    if not key or not to:
        return None
    payload = {"from": sender, "to": [to], "subject": subject, "html": html_body,
               "tags": [{"name": "campaign", "value": campaign}, *(tags or [])]}
    if text:
        payload["text"] = text
    if reply_to:
        payload["reply_to"] = reply_to
    if headers:
        payload["headers"] = headers
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            resp = await client.post("https://api.resend.com/emails", json=payload,
                                     headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
        if resp.status_code not in (200, 201):
            log.warning("Resend %s email failed: HTTP %s", campaign, resp.status_code)
            return None
        return (resp.json() or {}).get("id") or "sent"
    except Exception as exc:
        log.warning("Resend %s email failed: %s", campaign, exc)
        return None
