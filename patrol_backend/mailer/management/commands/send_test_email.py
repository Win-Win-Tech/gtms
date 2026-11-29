"""Send a one-off test message through the Hostinger-safe mailer."""

from django.core.management.base import BaseCommand, CommandError

from mailer.tasks import send_email_task
from mailer.utils import mail_config_status, send_outbound_email


class Command(BaseCommand):
    help = (
        "Send a test email using EMAIL_HOST_USER as From. "
        "Use --async to queue via Celery."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--to",
            required=True,
            help="Recipient address (comma-separated allowed).",
        )
        parser.add_argument(
            "--subject",
            default="GTMS mailer test",
            help="Subject line.",
        )
        parser.add_argument(
            "--async",
            dest="use_async",
            action="store_true",
            help="Queue via Celery instead of sending inline.",
        )
        parser.add_argument(
            "--status-only",
            action="store_true",
            help="Print mail config status and exit (no send).",
        )

    def handle(self, *args, **options):
        status = mail_config_status()
        self.stdout.write(self.style.NOTICE(f"Mail config: {status}"))

        if options["status_only"]:
            return

        if not status["password_configured"]:
            raise CommandError(
                "EMAIL_HOST_PASSWORD is empty. Set it in the environment "
                "(Hostinger mailbox password for EMAIL_HOST_USER)."
            )

        if not status["from_matches_smtp"]:
            raise CommandError(
                "From does not match EMAIL_HOST_USER — Hostinger will reject. "
                f"smtp={status['smtp_user']} from={status['from']}"
            )

        to = options["to"]
        subject = options["subject"]
        body = (
            "GTMS Celery/Django mailer test.\n\n"
            f"SMTP user: {status['smtp_user']}\n"
            f"From: {status['from']}\n"
            f"Reply-To: {status['reply_to']}\n"
        )

        if options["use_async"]:
            result = send_email_task.delay(subject=subject, body=body, to=to)
            self.stdout.write(self.style.SUCCESS(f"Queued Celery task id={result.id}"))
            return

        sent = send_outbound_email(subject=subject, body=body, to=to)
        if sent:
            self.stdout.write(self.style.SUCCESS(f"Sent test mail to {to}"))
        else:
            raise CommandError("Send returned 0 — check recipients / SMTP logs.")
