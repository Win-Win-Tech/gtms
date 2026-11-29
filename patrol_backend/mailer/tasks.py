"""Celery tasks for outbound email."""

from __future__ import annotations

import logging

from celery import shared_task

from .utils import mail_config_status, send_outbound_email

logger = logging.getLogger(__name__)


@shared_task(
    bind=True,
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_kwargs={"max_retries": 3},
    name="mailer.send_email",
)
def send_email_task(
    self,
    subject: str,
    body: str,
    to: list[str] | str,
    html: str | None = None,
    reply_to: list[str] | str | None = None,
) -> dict:
    """
    Async send. Uses EMAIL_HOST_USER as From (Hostinger requirement).

    Prefer EMAIL_HOST_USER=sales@cloudgentechnologies.com while ravit@ is
    spam-locked by MailChannels. Set EMAIL_REPLY_TO=ravit@… for replies.
    """
    status = mail_config_status()
    if not status["from_matches_smtp"]:
        logger.error("Refusing send — From does not match SMTP login: %s", status)
        raise RuntimeError("From mailbox must equal EMAIL_HOST_USER for Hostinger")

    sent = send_outbound_email(
        subject=subject,
        body=body,
        to=to,
        html=html,
        reply_to=reply_to,
        fail_silently=False,
    )
    return {
        "sent": int(sent),
        "subject": subject,
        "smtp_user": status["smtp_user"],
        "from": status["from"],
    }
