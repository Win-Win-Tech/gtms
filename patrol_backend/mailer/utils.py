"""Hostinger-safe outbound helpers. From mailbox must equal SMTP login."""

from __future__ import annotations

import logging
from email.utils import parseaddr

from django.conf import settings
from django.core.mail import EmailMultiAlternatives

from .spam import extract_email, filter_recipients

logger = logging.getLogger(__name__)


def outbound_from_address() -> str:
    """Return a From value whose mailbox matches EMAIL_HOST_USER."""
    smtp_user = extract_email(getattr(settings, "EMAIL_HOST_USER", "") or "")
    configured = (getattr(settings, "DEFAULT_FROM_EMAIL", "") or "").strip()
    configured_addr = extract_email(configured) if configured else ""

    if smtp_user and configured_addr and configured_addr != smtp_user:
        logger.warning(
            "DEFAULT_FROM_EMAIL (%s) != EMAIL_HOST_USER (%s); "
            "using SMTP login for From so Hostinger/MailChannels delivers.",
            configured_addr,
            smtp_user,
        )
        name, _ = parseaddr(configured)
        display = name or "CloudGen Technologies"
        return f"{display} <{smtp_user}>"

    if configured:
        return configured
    if smtp_user:
        return f"CloudGen Technologies <{smtp_user}>"
    return "CloudGen Technologies <sales@cloudgentechnologies.com>"


def mail_config_status() -> dict:
    smtp = extract_email(getattr(settings, "EMAIL_HOST_USER", "") or "")
    from_addr = extract_email(outbound_from_address())
    founder = "ravit@cloudgentechnologies.com"
    return {
        "email_host": getattr(settings, "EMAIL_HOST", None),
        "smtp_user": smtp or None,
        "from": from_addr or None,
        "from_matches_smtp": bool(smtp) and smtp == from_addr,
        "using_founder_mailbox": smtp == founder or from_addr == founder,
        "reply_to": getattr(settings, "EMAIL_REPLY_TO", None),
        "password_configured": bool(getattr(settings, "EMAIL_HOST_PASSWORD", "")),
        "recommendation": (
            "Outbound as ravit@ is allowed only when Hostinger has unlocked that "
            "mailbox and DKIM is enabled. Prefer EMAIL_HOST_USER=sales@ for "
            "Celery automation; set EMAIL_REPLY_TO=ravit@… for personal replies."
            if smtp == founder
            else "Using sales@ SMTP (recommended). Replies go to EMAIL_REPLY_TO."
        ),
    }


def send_outbound_email(
    *,
    subject: str,
    body: str,
    to: list[str] | str,
    html: str | None = None,
    reply_to: list[str] | str | None = None,
    fail_silently: bool = False,
) -> int:
    """
    Send one email with Hostinger-safe From and spam-trap filtering.

    Returns the number of successfully delivered messages (0 or 1).
    """
    recipients = filter_recipients(to)
    if not recipients:
        logger.warning("Outbound skipped — no safe recipients for %r", subject)
        return 0

    if not getattr(settings, "EMAIL_HOST_PASSWORD", ""):
        logger.error(
            "EMAIL_HOST_PASSWORD is empty — cannot send via Hostinger SMTP."
        )
        if fail_silently:
            return 0
        raise RuntimeError("EMAIL_HOST_PASSWORD is not configured")

    reply_list: list[str] = []
    if reply_to is not None:
        reply_list = filter_recipients(reply_to)
    else:
        configured_reply = getattr(settings, "EMAIL_REPLY_TO", None)
        if configured_reply:
            reply_list = filter_recipients([configured_reply])

    message = EmailMultiAlternatives(
        subject=subject,
        body=body,
        from_email=outbound_from_address(),
        to=recipients,
        reply_to=reply_list or None,
    )
    if html:
        message.attach_alternative(html, "text/html")

    sent = message.send(fail_silently=fail_silently)
    logger.info(
        "Outbound mail subject=%r from=%s to=%s sent=%s",
        subject,
        extract_email(outbound_from_address()),
        recipients,
        sent,
    )
    return sent
