"""Sparse reports audit helpers — ids/action/counts only (no payloads/emails)."""

from __future__ import annotations

from audit.context import audit_print


def report_audit_context(
    *,
    action: str,
    actor=None,
    user_id=None,
    org_id=None,
    site_id=None,
    report_type=None,
    attachment_count=None,
    recipient_count=None,
    row_count=None,
    orgs_count=None,
    sent_count=None,
    skipped_count=None,
):
    """Small context only — never email addresses, subjects, bodies, or binaries."""
    uid = user_id if user_id not in (None, "") else (
        getattr(actor, "id", None) if actor is not None else None
    )
    ctx = {
        "action": action,
        "user_id": str(uid) if uid not in (None, "") else None,
        "org_id": str(org_id) if org_id not in (None, "") else None,
        "site_id": str(site_id) if site_id not in (None, "") else None,
        "report_type": str(report_type) if report_type not in (None, "") else None,
    }
    if attachment_count is not None:
        ctx["attachment_count"] = int(attachment_count)
    if recipient_count is not None:
        ctx["recipient_count"] = int(recipient_count)
    if row_count is not None:
        ctx["row_count"] = int(row_count)
    if orgs_count is not None:
        ctx["orgs_count"] = int(orgs_count)
    if sent_count is not None:
        ctx["sent_count"] = int(sent_count)
    if skipped_count is not None:
        ctx["skipped_count"] = int(skipped_count)
    return ctx


def short_failure_reason(err_payload) -> str:
    """Map errors to short labels — never echo emails or report payloads."""
    if isinstance(err_payload, dict):
        msg = err_payload.get("error") or err_payload.get("reason") or ""
        if not isinstance(msg, str):
            return "error"
    elif isinstance(err_payload, BaseException):
        msg = str(err_payload) or type(err_payload).__name__
    elif isinstance(err_payload, str):
        msg = err_payload
    else:
        return "error"

    lowered = msg.lower()
    if "no_recipients" in lowered or "no valid recipients" in lowered or "no recipients" in lowered:
        return "no recipients"
    if "no_attachments" in lowered or "no attachments" in lowered:
        return "no attachments"
    if "no_admin" in lowered or "no admin" in lowered:
        return "no admin"
    if "no_data" in lowered or "no data" in lowered:
        return "no data"
    if "config_not_found" in lowered or "not found" in lowered:
        return "not found"
    if "time_mismatch" in lowered:
        return "time mismatch"
    if "no_items" in lowered:
        return "no items"
    if "smtp" in lowered or "email" in lowered or "send" in lowered:
        return "send failed"
    if "generate" in lowered:
        return "generate failed"
    return "error"


def audit_report_attempt(action: str, *, actor=None, **ids):
    audit_print(
        f"report {action} attempt",
        level="INFO",
        context=report_audit_context(action=action, actor=actor, **ids),
    )


def audit_report_success(action: str, *, actor=None, **ids):
    audit_print(
        f"report {action} success",
        level="INFO",
        context=report_audit_context(action=action, actor=actor, **ids),
    )


def audit_report_failed(action: str, *, actor=None, reason: str | None = None, **ids):
    msg = f"report {action} failed" if not reason else f"report {action} failed: {reason}"
    audit_print(
        msg,
        level="WARN",
        context=report_audit_context(action=action, actor=actor, **ids),
    )
