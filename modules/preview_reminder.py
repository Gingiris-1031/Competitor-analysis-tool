"""One email, about 30 minutes after a growth-plan preview is ready, if it is still locked.

Rules (docs/decisions.md D14): registered users only, at most one email per preview and one per
user every 7 days, none after an unlock, a refund, an opt-out, or when the user already owns the
full plan. Off unless PREVIEW_REMINDER_SINCE (previews created before it are skipped) and
EMAIL_POSTAL_ADDRESS are set.
"""
import asyncio
import hashlib
import hmac
import logging
import os
import random
from datetime import datetime, timedelta, timezone

from . import email_brand as eb

log = logging.getLogger(__name__)

CAMPAIGN = "preview_reminder"
DELAY = timedelta(minutes=30)
WINDOW = timedelta(hours=24)
USER_GAP_S = 7 * 86400
INTERVAL_S = 300
SAMPLE_JOB = "gp-a349d6d2a7"
SAMPLE_DOMAINS = {"lovable.dev", "bolt.new"}
_FOREVER_S = 10 * 365 * 86400


def since() -> datetime | None:
    raw = (os.environ.get("PREVIEW_REMINDER_SINCE") or "").strip()
    if not raw:
        return None
    try:
        at = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def enabled() -> bool:
    return bool(since() and eb.postal_address() and _secret() and os.environ.get("RESEND_API_KEY"))


def _secret() -> bytes:
    from . import insforge_client
    raw = (os.environ.get("EMAIL_LINK_SECRET") or "").strip() or (insforge_client._key() or "")
    return hashlib.sha256(b"anyrival-email-unsubscribe:" + raw.encode()).digest() if raw else b""


def unsubscribe_token(user_id: str) -> str:
    sig = hmac.new(_secret(), str(user_id).encode(), hashlib.sha256).hexdigest()[:32]
    return f"{user_id}.{sig}"


def verify_token(token: str) -> str | None:
    user_id, _, sig = (token or "").rpartition(".")
    if not user_id or not sig or not _secret():
        return None
    return user_id if hmac.compare_digest(unsubscribe_token(user_id).rpartition(".")[2], sig) else None


async def opted_out(user_id: str) -> bool:
    from . import insforge_client
    return bool(await insforge_client.get_internal_cache(f"email_optout:{user_id}"))


async def opt_out(user_id: str) -> bool:
    from . import insforge_client
    return await insforge_client.set_internal_cache(
        f"email_optout:{user_id}", {"at": datetime.now(timezone.utc).isoformat()}, _FOREVER_S)


def _domain(url: str | None) -> str:
    d = (url or "").lower().split("//")[-1].split("/")[0]
    return d[4:] if d.startswith("www.") else d


_COPY = {
    "en": {
        "subject": "{p} vs {c}: your full plan", "subject_short": "Your {c} growth plan",
        "preheader": "The verdict is in. Channel budgets and a 30-day schedule are in the full plan.",
        "hi": "Hi,", "intro": "Your free preview of {p} vs {c} is ready. Here is the verdict:", "verdict": "Verdict",
        "adds": "The full plan adds:",
        "bullets": ["where {c}'s traffic comes from, channel by channel;",
                    "a $1,000 cold-start plan with a budget per channel;",
                    "a 30-day schedule, plus 13 more chapters. Every claim has a source."],
        "sample": "See what a full plan looks like (Lovable vs Bolt) →",
        "price_credits": "<strong>Unlock it with {u} credits</strong> (you have {b}), or pay $15 once. "
                         "No subscription needed. Unlocked reports stay in your account.",
        "price_once": "<strong>Unlock just this report for $15</strong>, one time, no subscription. "
                      "Unlocked reports stay in your account.",
        "cta": "Open the preview",
        "reply": "If something in the verdict looks off, just reply. I read every email.",
        "ps": "P.S. Run an agency or consult for startups?", "partners": "Refer clients and earn 30% →",
        "why": "You got this because you created this preview on AnyRival.", "unsub": "Unsubscribe",
    },
    "zh": {
        "subject": "{p} vs {c}：完整方案还差一步", "subject_short": "你的 {c} 增长方案还差一步",
        "preheader": "结论已经出来了，渠道预算和 30 天排期在完整方案里。",
        "hi": "你好，", "intro": "你生成的 {p} vs {c} 免费预览已经好了。结论是：", "verdict": "结论",
        "adds": "完整方案还包括：",
        "bullets": ["{c} 的流量从哪些渠道来，逐个渠道拆开；", "$1,000 冷启动方案，写清楚每个渠道花多少；",
                    "30 天排期，另外还有 13 章，每条结论都带来源。"],
        "sample": "先看一份完整方案长什么样（Lovable vs Bolt）→",
        "price_credits": "<strong>用 {u} 积分解锁</strong>（你现在有 {b}），也可以单买 $15，不用订阅。解锁后的报告一直留在你的账户里。",
        "price_once": "<strong>单买这份报告 $15</strong>，一次付清，不用订阅。解锁后的报告一直留在你的账户里。",
        "cta": "打开预览",
        "reply": "结论里有哪里不对，直接回这封邮件，我每封都看。",
        "ps": "P.S. 你在做代理或给创业公司做咨询？", "partners": "推荐客户可拿 30% 分成 →",
        "why": "你收到这封邮件，是因为你在 AnyRival 生成了这份预览。", "unsub": "退订",
    },
}


def render(job_id: str, view: dict, *, balance: int | None, unsubscribe_url: str) -> tuple[str, str, str]:
    """(subject, html, text) in the report's language."""
    lang = "zh" if view.get("lang") == "zh" else "en"
    c, base = _COPY[lang], eb.SITE + ("/zh" if lang == "zh" else "")
    product = (view.get("product") or {}).get("name") or _domain((view.get("product") or {}).get("url"))
    rivals = [r.get("name") or _domain(r.get("url")) for r in view.get("competitors") or []]
    rival = ", ".join(rivals[:3]) or "your competitor"
    subject = c["subject"].format(p=product, c=rival)
    if len(subject) > (24 if lang == "zh" else 40):
        subject = c["subject_short"].format(c=rivals[0] if rivals else rival)
    verdict = ((view.get("card") or {}).get("verdict") or "").strip()
    unlock = int(view.get("unlock_credits") or 0)
    price = (c["price_credits"].format(u=unlock, b=balance) if balance is not None and unlock and balance >= unlock
             else c["price_once"])
    preview_url = f"{base}/growth-plan.html?job={job_id}&src={CAMPAIGN}"
    domains = {_domain((view.get("product") or {}).get("url"))} | {_domain(r.get("url")) for r in view.get("competitors") or []}
    sample_url = (f"{base}/growth-plan.html?job={SAMPLE_JOB}&shared=1" + ("&lang=zh" if lang == "zh" else "")
                  if not SAMPLE_DOMAINS <= domains else "")
    partners_url = f"{base}/partners.html"
    items = [b.format(c=rivals[0] if rivals else rival) for b in c["bullets"]]

    body = (eb.para(eb.esc(c["hi"])) + eb.para(eb.esc(c["intro"].format(p=product, c=rival)))
            + (eb.callout(c["verdict"], verdict) if verdict else "")
            + eb.para(eb.esc(c["adds"]), margin="6px 0 10px") + eb.bullets(items)
            + (eb.para(eb.link(sample_url, c["sample"]), margin="6px 0 14px") if sample_url else "")
            + eb.para(price) + eb.button(preview_url, c["cta"]) + eb.para(eb.esc(c["reply"]))
            + eb.signature()
            + eb.para(f'{eb.esc(c["ps"])} {eb.link(partners_url, c["partners"])}', margin="18px 0 0",
                      style=f"font-size:14px;color:{eb.MUTED}"))
    footer = f'{eb.esc(c["why"])} {eb.link(unsubscribe_url, c["unsub"], color="#666666")}'
    html_body = eb.page(lang=lang, title=subject, preheader=c["preheader"], body_html=body, footer_html=footer)

    plain_price = price.replace("<strong>", "").replace("</strong>", "")
    text = "\n\n".join(x for x in (
        c["hi"], c["intro"].format(p=product, c=rival), f"“{verdict}”" if verdict else "",
        c["adds"] + "\n" + "\n".join("- " + i for i in items) + (f"\n{c['sample']} {sample_url}" if sample_url else ""),
        plain_price, f"{c['cta']}: {preview_url}", c["reply"], "Iris\nAnyRival",
        f"{c['ps']} {c['partners']} {partners_url}",
        f"{c['why']} {c['unsub']}: {unsubscribe_url}" + (f"\nGingiris · {eb.postal_address()}" if eb.postal_address() else ""),
    ) if x)
    return subject, html_body, text


def _owns_full_plan(view: dict, rows: list[dict]) -> bool:
    from .report_v2.service import _norm_url
    want = sorted(_norm_url(r.get("url")) for r in view.get("competitors") or [])
    for row in rows:
        v = (row.get("report") or {}).get("report_v2") or {}
        if (not v.get("preview") and v.get("status") == "completed" and (v.get("kind") or "plan") == "plan"
                and v.get("lang") == view.get("lang")
                and sorted(_norm_url(r.get("url")) for r in v.get("competitors") or []) == want):
            return True
    return False


async def _user_email(user_id: str) -> str | None:
    from .autopilot_worker import _user_email
    return await asyncio.to_thread(_user_email, user_id)


async def _remind(row: dict) -> bool:
    from . import credit_service, insforge_client, posthog_track

    job_id, user_id = row.get("id"), str(row.get("user_id") or "")
    view = (row.get("report") or {}).get("report_v2") or {}
    if (not job_id or not user_id or view.get("status") != "locked" or not view.get("preview")
            or view.get("converted") or view.get("refunded") or not (view.get("card") or {}).get("verdict")):
        return False
    if await insforge_client.get_internal_cache(f"preview_reminder_user:{user_id}") or await opted_out(user_id):
        return False
    url = (view.get("product") or {}).get("url") or ""
    if _owns_full_plan(view, await insforge_client.find_report_v2(url, "2026-01-01T00:00:00", [user_id])):
        return False
    email = await _user_email(user_id)
    if not email:
        return False
    # Insert-only claim: whichever machine writes it first sends; a failed write means nobody sends.
    if not await insforge_client.claim_internal_cache(
            f"preview_reminder:{job_id}", {"at": datetime.now(timezone.utc).isoformat()}, _FOREVER_S):
        return False
    try:
        balance = (await credit_service.get_balance({"id": user_id, "email": email})).get("credits_balance")
    except Exception:
        balance = None
    unsub = f"{eb.SITE}/api/email/unsubscribe?t={unsubscribe_token(user_id)}"
    subject, html_body, text = render(job_id, view, balance=balance, unsubscribe_url=unsub)
    sent = await eb.send(to=email, subject=subject, html_body=html_body, text=text, campaign=CAMPAIGN,
                         headers={"List-Unsubscribe": f"<{unsub}>",
                                  "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"})
    if not sent:
        return False
    await insforge_client.set_internal_cache(f"preview_reminder_user:{user_id}", {"job_id": job_id}, USER_GAP_S)
    posthog_track.track_server_event(user_id, "preview_reminder_sent", {"report_lang": view.get("lang") or "en"},
                                     event_id=f"preview_reminder:{job_id}", email=email)
    return True


async def tick(now: datetime | None = None) -> int:
    """Send every reminder that is due. Returns how many went out."""
    start = since()
    if not enabled() or not start:
        return 0
    from . import insforge_client
    now = now or datetime.now(timezone.utc)
    oldest = max(start, now - WINDOW)
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    rows = await insforge_client.list_locked_previews(oldest.astimezone(timezone.utc).strftime(fmt),
                                                      (now - DELAY).astimezone(timezone.utc).strftime(fmt))
    sent = 0
    for row in rows:
        try:
            sent += bool(await _remind(row))
        except Exception:
            log.warning("preview reminder failed for %s", row.get("id"), exc_info=True)
    return sent


async def loop() -> None:
    await asyncio.sleep(random.uniform(20, 60))
    while True:
        try:
            n = await tick()
            if n:
                log.info("preview reminders sent: %s", n)
        except Exception:
            log.warning("preview reminder loop failed", exc_info=True)
        await asyncio.sleep(INTERVAL_S)
