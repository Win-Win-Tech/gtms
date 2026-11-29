# gtms

Guard Management System (Django API + React frontends).

## Outbound email (Celery + Hostinger)

Hostinger/MailChannels **rejects** mail when `From` ≠ SMTP login. After spam locks on `ravit@`, keep Celery on **`sales@`**:

```bash
# on the VPS — see patrol_backend/.env.example
export EMAIL_HOST_USER=sales@cloudgentechnologies.com
export EMAIL_HOST_PASSWORD='…sales mailbox password…'
export DEFAULT_FROM_EMAIL='CloudGen Technologies <sales@cloudgentechnologies.com>'
export EMAIL_REPLY_TO=ravit@cloudgentechnologies.com
export CELERY_BROKER_URL=redis://127.0.0.1:6379/0
```

```bash
cd patrol_backend
pip install -r requirements.txt
# Redis must be running
celery -A patrol_backend worker -l info
# health (no secrets)
curl http://127.0.0.1:8001/mail/health/
# test send
python manage.py send_test_email --to you@example.com
# or queue via Celery
python manage.py send_test_email --to you@example.com --async
```

From code:

```python
from mailer.tasks import send_email_task
send_email_task.delay("Subject", "Body text", to="customer@acme.in")
```

Only switch `EMAIL_HOST_USER` / `DEFAULT_FROM_EMAIL` to `ravit@…` after Hostinger unlocks that mailbox and DKIM is enabled — both must match.
