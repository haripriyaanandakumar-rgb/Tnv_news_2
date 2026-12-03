"""SMTP email delivery and escaped HTML/plain-text templating for TNV News."""

from __future__ import annotations

import asyncio
import html
import smtplib
from email.message import EmailMessage
from email.utils import formataddr
from typing import Any

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)


class SMTPPermanentError(Exception):
    """Raised when an email address or payload is permanently rejected (do not retry)."""


class SMTPTransientError(Exception):
    """Raised when SMTP encounters a temporary connection, timeout, or 4xx error."""


def mask_email(email: str) -> str:
    """Mask an email address for safe structured logging without exposing full PII."""
    cleaned = (email or "").strip()
    if "@" not in cleaned:
        return "***"
    local, domain = cleaned.split("@", 1)
    prefix = local[:1] if local else "*"
    return f"{prefix}***@{domain}"


def ensure_no_header_injection(value: str, field_name: str) -> str:
    """Reject CR, LF, or NUL bytes that could enable SMTP header injection."""
    if any(ch in value for ch in ("\r", "\n", "\x00")):
        raise SMTPPermanentError(f"Invalid control characters rejected in {field_name}.")
    return value.strip()


def validate_smtp_configuration() -> None:
    """Validate SMTP runtime settings before attempting a connection."""
    settings = get_settings()
    if not settings.SMTP_ENABLED:
        return
    if not settings.SMTP_HOST or not settings.SMTP_HOST.strip():
        raise SMTPPermanentError("SMTP_HOST must be configured when SMTP is enabled.")
    if not (1 <= settings.SMTP_PORT <= 65535):
        raise SMTPPermanentError("SMTP_PORT must be between 1 and 65535.")
    ensure_no_header_injection(settings.SMTP_FROM_EMAIL, "SMTP_FROM_EMAIL")
    ensure_no_header_injection(settings.SMTP_FROM_NAME, "SMTP_FROM_NAME")
    if settings.SMTP_USERNAME and settings.SMTP_PASSWORD is None:
        raise SMTPPermanentError(
            "SMTP_PASSWORD must be configured when SMTP_USERNAME is set."
        )


def _esc(value: Any) -> str:
    """HTML-escape user-generated content before inserting into HTML templates."""
    return html.escape(str(value or ""), quote=True)


def _wrap_html_layout(heading: str, body_html: str, footer_html: str) -> str:
    """Wrap email content in a clean, minimal TNV News HTML shell without external assets."""
    return (
        "<!DOCTYPE html>"
        "<html lang=\"en\">"
        "<body style=\"margin:0;padding:24px;background-color:#f6f7f9;"
        "font-family:Arial,Helvetica,sans-serif;color:#1f2937;\">"
        "<div style=\"max-width:600px;margin:0 auto;background:#ffffff;"
        "border:1px solid #e5e7eb;border-radius:8px;overflow:hidden;\">"
        "<div style=\"background:#111827;color:#ffffff;padding:18px 24px;\">"
        "<strong style=\"font-size:18px;letter-spacing:0.3px;\">TNV News</strong>"
        "<div style=\"font-size:12px;color:#d1d5db;margin-top:2px;\">"
        "Tamil Nadu Volunteers E-Paper &amp; Community Journalism"
        "</div>"
        "</div>"
        f"<div style=\"padding:24px;\"><h2 style=\"margin:0 0 12px 0;font-size:18px;\">{_esc(heading)}</h2>"
        f"{body_html}</div>"
        f"<div style=\"padding:14px 24px;background:#f9fafb;border-top:1px solid #e5e7eb;"
        f"font-size:12px;color:#6b7280;\">{footer_html}</div>"
        "</div></body></html>"
    )


def render_email_template(
    template_name: str,
    context: dict[str, Any],
) -> tuple[str, str, str]:
    """Render (subject, plain_text_body, html_body) with full HTML escaping."""
    title = str(context.get("article_title") or context.get("headline") or "").strip()
    district = str(context.get("district_name") or "").strip()
    reason = str(context.get("reason") or "").strip()
    article_url = str(context.get("article_url") or "").strip()
    confirm_url = str(context.get("confirm_url") or "").strip()
    unsubscribe_url = str(context.get("unsubscribe_url") or "").strip()
    message_text = str(context.get("message") or "").strip()

    unsub_footer_text = (
        f"\n\nTo unsubscribe from these emails: {unsubscribe_url}"
        if unsubscribe_url
        else ""
    )
    unsub_footer_html = (
        f"You are receiving this email from TNV News. "
        f"<a href=\"{_esc(unsubscribe_url)}\" style=\"color:#374151;\">Unsubscribe</a>."
        if unsubscribe_url
        else "This is an automated update from TNV News."
    )

    if template_name == "article_approved":
        subject = f"TNV News: Editorial approval for \"{title[:120]}\""
        text = (
            f"Good news!\n\nYour article \"{title}\" has passed editorial review"
            f"{f' for {district}' if district else ''} and is now queued for final admin publication."
        )
        body_html = (
            f"<p>Good news! Your article <strong>{_esc(title)}</strong> has passed editorial review"
            f"{f' for <strong>{_esc(district)}</strong>' if district else ''} and is now awaiting final admin publication.</p>"
        )
        return subject, text, _wrap_html_layout("Article Approved by Editor", body_html, unsub_footer_html)

    if template_name == "article_rejected":
        subject = f"TNV News: Revision requested for \"{title[:120]}\""
        text = (
            f"Your article \"{title}\" requires revisions before publication.\n\n"
            f"Reviewer note: {reason or 'Please review editorial feedback in your dashboard.'}"
        )
        body_html = (
            f"<p>Your article <strong>{_esc(title)}</strong> requires revisions before publication.</p>"
            f"<p><strong>Reviewer note:</strong> {_esc(reason or 'Please review feedback in your dashboard.')}</p>"
        )
        return subject, text, _wrap_html_layout("Article Revision Requested", body_html, unsub_footer_html)

    if template_name == "article_published":
        subject = f"TNV News: Your article is now live — \"{title[:110]}\""
        text = (
            f"Your article \"{title}\" has been published on TNV News"
            f"{f' ({district})' if district else ''}."
            f"{f'\n\nRead it here: {article_url}' if article_url else ''}"
        )
        link_html = (
            f"<p><a href=\"{_esc(article_url)}\" style=\"color:#1d4ed8;\">Read published article</a></p>"
            if article_url
            else ""
        )
        body_html = (
            f"<p>Congratulations! Your article <strong>{_esc(title)}</strong> is now published on TNV News"
            f"{f' ({_esc(district)})' if district else ''}.</p>{link_html}"
        )
        return subject, text, _wrap_html_layout("Article Published Live", body_html, unsub_footer_html)

    if template_name == "district_digest":
        subject = f"TNV News [{district or 'Tamil Nadu'}]: {title[:120]}"
        summary = str(context.get("description") or "").strip()
        text = (
            f"New published story in {district or 'your subscribed district'}:\n\n"
            f"{title}\n"
            f"{f'{summary}\n' if summary else ''}"
            f"{f'\nRead more: {article_url}' if article_url else ''}"
            f"{unsub_footer_text}"
        )
        link_html = (
            f"<p><a href=\"{_esc(article_url)}\" style=\"color:#1d4ed8;\">Read full story</a></p>"
            if article_url
            else ""
        )
        body_html = (
            f"<p>A new article has been published in <strong>{_esc(district or 'your subscribed district')}</strong>:</p>"
            f"<p style=\"font-size:16px;font-weight:bold;\">{_esc(title)}</p>"
            f"{f'<p>{_esc(summary)}</p>' if summary else ''}"
            f"{link_html}"
        )
        return subject, text, _wrap_html_layout(f"{district or 'District'} News Update", body_html, unsub_footer_html)

    if template_name == "breaking_news":
        scope = district or "Tamil Nadu"
        subject = f"BREAKING NEWS [{scope}]: {title[:120]}"
        text = (
            f"Breaking News ({scope}):\n\n{title}\n"
            f"{f'\nMore details: {article_url}' if article_url else ''}"
            f"{unsub_footer_text}"
        )
        link_html = (
            f"<p><a href=\"{_esc(article_url)}\" style=\"color:#b91c1c;font-weight:bold;\">Read breaking coverage</a></p>"
            if article_url
            else ""
        )
        body_html = (
            f"<p style=\"color:#b91c1c;font-weight:bold;\">Breaking Alert — {_esc(scope)}</p>"
            f"<p style=\"font-size:16px;font-weight:bold;\">{_esc(title)}</p>"
            f"{link_html}"
        )
        return subject, text, _wrap_html_layout("Breaking News Alert", body_html, unsub_footer_html)

    if template_name == "newsletter_confirmation":
        scope_label = f"{district} District" if district else "Tamil Nadu Global"
        subject = "TNV News: Confirm your newsletter subscription"
        text = (
            f"Thank you for requesting the TNV News ({scope_label}) newsletter.\n\n"
            f"Please confirm your email subscription by visiting:\n{confirm_url}\n\n"
            "If you did not request this subscription, you can ignore this message."
            f"{unsub_footer_text}"
        )
        body_html = (
            f"<p>Thank you for subscribing to the <strong>{_esc(scope_label)}</strong> TNV News updates.</p>"
            "<p>Please confirm your email address to activate delivery:</p>"
            f"<p><a href=\"{_esc(confirm_url)}\" style=\"display:inline-block;padding:10px 18px;"
            "background:#111827;color:#ffffff;text-decoration:none;border-radius:6px;\">"
            "Confirm Subscription</a></p>"
            "<p style=\"font-size:12px;color:#6b7280;\">If you did not request this email, you may safely ignore it.</p>"
        )
        return subject, text, _wrap_html_layout("Confirm Your Newsletter Subscription", body_html, unsub_footer_html)

    if template_name == "newsletter_unsubscribed":
        subject = "TNV News: You have been unsubscribed"
        text = "You have been unsubscribed from TNV News email updates."
        body_html = "<p>You have been unsubscribed from TNV News email updates and will no longer receive them.</p>"
        return subject, text, _wrap_html_layout("Unsubscribed from TNV News", body_html, "No further action is required.")

    if template_name == "epaper_published":
        epaper_title = str(context.get("edition_title") or title or "TNV News E-Paper").strip()
        pub_date = str(context.get("publication_date") or "").strip()
        epaper_url = str(context.get("epaper_url") or article_url or "").strip()
        scope = district or "Tamil Nadu"
        subject = f"TNV News E-Paper [{scope}]: {epaper_title[:110]}"
        text = (
            f"A new TNV News E-Paper edition is available ({scope}):\n\n"
            f"{epaper_title}"
            f"{f' ({pub_date})' if pub_date else ''}"
            f"{f'\n\nRead or download: {epaper_url}' if epaper_url else ''}"
            f"{unsub_footer_text}"
        )
        link_html = (
            f"<p><a href=\"{_esc(epaper_url)}\" style=\"color:#1d4ed8;\">View E-Paper Edition</a></p>"
            if epaper_url
            else ""
        )
        body_html = (
            f"<p>A new TNV News E-Paper edition is now published for <strong>{_esc(scope)}</strong>:</p>"
            f"<p style=\"font-size:16px;font-weight:bold;\">{_esc(epaper_title)}</p>"
            f"{f'<p>Publication date: {_esc(pub_date)}</p>' if pub_date else ''}"
            f"{link_html}"
        )
        return subject, text, _wrap_html_layout("New E-Paper Edition Published", body_html, unsub_footer_html)

    # Default / security_alert template
    heading = str(context.get("heading") or "Important Account Notification")
    subject = ensure_no_header_injection(str(context.get("subject") or f"TNV News: {heading}"), "subject")
    text = message_text or heading
    body_html = f"<p>{_esc(text)}</p>"
    return subject, text, _wrap_html_layout(heading, body_html, "This is an essential account notice from TNV News.")


class SmtpEmailSender:
    """Async-friendly wrapper around Python stdlib smtplib with timeouts and safe error classification."""

    def _send_sync(
        self,
        *,
        recipient_email: str,
        subject: str,
        plain_text: str,
        html_body: str,
    ) -> None:
        settings = get_settings()
        validate_smtp_configuration()

        safe_recipient = ensure_no_header_injection(recipient_email, "recipient_email")
        safe_subject = ensure_no_header_injection(subject, "subject")
        safe_from_email = ensure_no_header_injection(settings.SMTP_FROM_EMAIL, "SMTP_FROM_EMAIL")
        safe_from_name = ensure_no_header_injection(settings.SMTP_FROM_NAME, "SMTP_FROM_NAME")

        msg = EmailMessage()
        msg["Subject"] = safe_subject
        msg["From"] = formataddr((safe_from_name, safe_from_email))
        msg["To"] = safe_recipient
        msg.set_content(plain_text)
        msg.add_alternative(html_body, subtype="html")

        try:
            with smtplib.SMTP(
                host=settings.SMTP_HOST or "",
                port=settings.SMTP_PORT,
                timeout=settings.SMTP_TIMEOUT_SECONDS,
            ) as client:
                if settings.SMTP_USE_TLS:
                    client.starttls()
                if settings.SMTP_USERNAME and settings.SMTP_PASSWORD is not None:
                    client.login(
                        settings.SMTP_USERNAME,
                        settings.SMTP_PASSWORD.get_secret_value(),
                    )
                client.send_message(msg)
        except smtplib.SMTPRecipientsRefused as exc:
            raise SMTPPermanentError("Recipient address was rejected by SMTP server.") from exc
        except smtplib.SMTPSenderRefused as exc:
            raise SMTPPermanentError(f"Sender address rejected ({exc.smtp_code}).") from exc
        except smtplib.SMTPAuthenticationError as exc:
            raise SMTPPermanentError("SMTP authentication failed.") from exc
        except smtplib.SMTPDataError as exc:
            if 500 <= exc.smtp_code < 600:
                raise SMTPPermanentError(f"Permanent SMTP data error ({exc.smtp_code}).") from exc
            raise SMTPTransientError(f"Transient SMTP data error ({exc.smtp_code}).") from exc
        except (smtplib.SMTPException, TimeoutError, OSError) as exc:
            raise SMTPTransientError(f"SMTP delivery failed ({type(exc).__name__}).") from exc

    async def send_email(
        self,
        *,
        recipient_email: str,
        template_name: str,
        context: dict[str, Any],
        subject_override: str | None = None,
    ) -> None:
        """Render and transmit an email via SMTP when enabled."""
        settings = get_settings()
        if not settings.SMTP_ENABLED:
            return

        rendered_subject, plain_text, html_body = render_email_template(template_name, context)
        final_subject = ensure_no_header_injection(
            subject_override or rendered_subject,
            "subject",
        )
        await asyncio.to_thread(
            self._send_sync,
            recipient_email=recipient_email,
            subject=final_subject,
            plain_text=plain_text,
            html_body=html_body,
        )


_default_smtp_sender = SmtpEmailSender()


def get_smtp_sender() -> SmtpEmailSender:
    """Return the active SMTP email sender (replaceable cleanly in FastAPI/pytest tests)."""
    return _default_smtp_sender
