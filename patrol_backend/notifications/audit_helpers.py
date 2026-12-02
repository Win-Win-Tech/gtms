"""Sparse notifications audit helpers — ids/type/counts only (no FCM tokens / body PII)."""

from __future__ import annotations

from audit.context import audit_print, get_request_id


def redact_fcm_token(token: str | None) -> str | None:
    """Never log full FCM tokens — truncate to a short fingerprint."""
    if not token:
        return None
    raw = str(token).strip()
    if not raw:
        return None
    if len(raw) <= 8:
        return "***"
    return f"{raw[:4]}…{raw[-4:]}(len={len(raw)})"


def capture_parent_request_id() -> str | None:
    """
    Capture the active HTTP request_id for Celery task kwargs when enqueueing
    notify work from a request thread. Beat/background jobs should omit this.
    """
    rid = get_request_id()
    return str(rid) if rid is not None else None


def resolve_parent_request_id(explicit: str | None = None) -> str | None:
    """
    Stamp parent_request_id on async/worker debug context.
    Sync HTTP paths already share request_id — leave parent null there unless
    the caller passes an explicit value.
    """
    if explicit not in (None, ""):
        return str(explicit)
    return None


def notify_audit_context(
    *,
    action: str,
    actor=None,
    user_id=None,
    notif_type=None,
    notification_id=None,
    entry_id=None,
    token_count=None,
    device_type=None,
    device_token_id=None,
    token_fingerprint=None,
    delivery_status=None,
    parent_request_id=None,
    result_count=None,
):
    """Small context only — never full FCM tokens or notification body/title dumps."""
    uid = user_id if user_id not in (None, "") else (
        getattr(actor, "id", None) if actor is not None else None
    )
    ctx = {
        "action": action,
        "user_id": str(uid) if uid not in (None, "") else None,
    }
    if notif_type not in (None, ""):
        ctx["notif_type"] = str(notif_type)[:64]
    if notification_id not in (None, ""):
        ctx["notification_id"] = str(notification_id)
    if entry_id not in (None, ""):
        ctx["entry_id"] = str(entry_id)
    if token_count is not None:
        ctx["token_count"] = int(token_count)
    if device_type not in (None, ""):
        ctx["device_type"] = str(device_type)[:16]
    if device_token_id not in (None, ""):
        ctx["device_token_id"] = str(device_token_id)
    if token_fingerprint not in (None, ""):
        ctx["token_fingerprint"] = str(token_fingerprint)[:64]
    if delivery_status not in (None, ""):
        ctx["delivery_status"] = str(delivery_status)[:32]
    pid = resolve_parent_request_id(parent_request_id)
    if pid:
        ctx["parent_request_id"] = pid
    if result_count is not None:
        ctx["result_count"] = int(result_count)
    return ctx


def audit_notify_attempt(action: str, *, actor=None, **ids):
    audit_print(
        f"notify {action} attempt",
        level="INFO",
        context=notify_audit_context(action=action, actor=actor, **ids),
    )


def audit_notify_success(action: str, *, actor=None, **ids):
    audit_print(
        f"notify {action} success",
        level="INFO",
        context=notify_audit_context(action=action, actor=actor, **ids),
    )


def audit_notify_failed(action: str, *, actor=None, reason: str | None = None, **ids):
    msg = f"notify {action} failed" if not reason else f"notify {action} failed: {reason}"
    audit_print(
        msg,
        level="WARN",
        context=notify_audit_context(action=action, actor=actor, **ids),
    )
