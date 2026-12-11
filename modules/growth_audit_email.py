"""Transactional notification for completed Growth Audits."""
import html
import logging
import os

import httpx

log = logging.getLogger(__name__)

# The verified Resend sending domain is mail.analook.com. Keep the sender
# aligned with that domain so completion notifications are accepted by Resend.
_FROM = "AnyRival <notify@mail.analook.com>"


def _copy(product_name: str, report_url: str, lang: str) -> tuple[str, str]:
    product = html.escape(product_name or "your product")
    url = html.escape(report_url, quote=True)
    if lang == "zh":
        subject = f"你的 AnyRival 增长诊断报告已完成：{product_name}"
        title = "你的增长诊断报告已准备好"
        body = f"{product} 的执行摘要、完整诊断和 30 天行动计划现已生成。"
        cta = "查看完整报告"
    else:
        subject = f"Your AnyRival Growth Audit is ready: {product_name}"
        title = "Your Growth Audit is ready"
        body = f"The executive summary, full diagnosis, and 30-day action plan for {product} are ready to review."
        cta = "Open your report"
    email_html = f"""<!doctype html><html><body style=\"margin:0;background:#ffffff;font-family:-apple-system,'PingFang SC',Arial,sans-serif;color:#000000\">
<main style=\"max-width:560px;margin:32px auto;padding:36px;background:#ffffff;border:1px solid #000000;border-radius:24px\">
  <div style=\"height:4px;background:#C0D696;border-radius:2px;margin:0 0 24px\"></div>
  <p style=\"margin:0 0 24px;font:700 28px 'Josefin Slab',Georgia,serif;letter-spacing:-0.5px\">AnyRival</p>
  <h1 style=\"font-size:24px;margin:0 0 12px;font-weight:700\">{title}</h1>
  <p style=\"color:#333333;line-height:1.7\">{body}</p>
  <a href=\"{url}\" style=\"display:inline-block;margin-top:14px;padding:13px 24px;background:#000000;border-radius:999px;color:#ffffff;text-decoration:none;font-weight:700\">{cta} →</a>
  <p style=\"margin:28px 0 0;color:#666666;font-size:12px\">AnyRival · <span style=\"background:#B0D5DF;padding:1px 6px;border-radius:999px\">A Gingiris product</span></p>
</main></body></html>"""
    return subject, email_html


async def send_growth_audit_ready_email(
    *, to_email: str, product_name: str, job_id: str, lang: str = "zh", report_url: str = ""
) -> bool:
    """Best-effort only: report delivery must never depend on email delivery."""
    key = (os.environ.get("RESEND_API_KEY") or "").strip()
    if not key or not to_email:
        return False
    report_url = report_url or f"https://www.anyrival.com/share/audit/{job_id}"
    subject, email_html = _copy(product_name, report_url, lang)
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.post(
                "https://api.resend.com/emails",
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                json={
                    "from": _FROM,
                    "to": [to_email],
                    "subject": subject,
                    "html": email_html,
                    "tags": [
                        {"name": "campaign", "value": "growth_audit_complete"},
                        {"name": "audit_id", "value": job_id},
                    ],
                },
            )
        if response.status_code not in (200, 201):
            log.warning("Growth audit email failed: HTTP %s", response.status_code)
            return False
        return True
    except Exception as exc:
        log.warning("Growth audit email failed: %s", exc)
        return False
