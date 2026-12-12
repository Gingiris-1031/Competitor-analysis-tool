"""Transactional notification for completed Growth Audits."""
from . import email_brand as eb


def _copy(product_name: str, report_url: str, lang: str) -> tuple[str, str]:
    product = product_name or ("你的产品" if lang == "zh" else "your product")
    if lang == "zh":
        subject = f"你的 AnyRival 增长诊断报告已完成：{product_name}"
        title = "你的增长诊断报告已准备好"
        body = f"{product} 的执行摘要、完整诊断和 30 天行动计划现已生成。"
        cta = "查看完整报告"
        reply = "报告里有哪里不对，直接回这封邮件，我每封都看。"
    else:
        subject = f"Your AnyRival Growth Audit is ready: {product_name}"
        title = "Your Growth Audit is ready"
        body = f"The executive summary, full diagnosis, and 30-day action plan for {product} are ready to review."
        cta = "Open your report"
        reply = "If something in the report looks off, just reply. I read every email."
    inner = (eb.para(f'<strong style="font:700 22px/1.3 {eb.SERIF};color:{eb.INK}">{eb.esc(title)}</strong>')
             + eb.para(eb.esc(body)) + eb.button(report_url, cta) + eb.para(eb.esc(reply)) + eb.signature())
    return subject, eb.page(lang=lang, title=subject, preheader=body, body_html=inner)


async def send_growth_audit_ready_email(
    *, to_email: str, product_name: str, job_id: str, lang: str = "zh", report_url: str = ""
) -> bool:
    """Best-effort only: report delivery must never depend on email delivery."""
    report_url = report_url or f"{eb.SITE}/share/audit/{job_id}"
    subject, email_html = _copy(product_name, report_url, lang)
    return bool(await eb.send(to=to_email, subject=subject, html_body=email_html, campaign="growth_audit_complete",
                              tags=[{"name": "audit_id", "value": job_id}]))
