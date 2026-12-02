"""Sparse livetracking HTTP audit helpers — ids/action/counts only (no GPS floods)."""

from __future__ import annotations

from audit.context import audit_print


def livetracking_audit_context(
    *,
    action: str,
    actor=None,
    user_id=None,
    site_id=None,
    subject_user_id=None,
    result_count=None,
    alert_id=None,
):
    """Small context only — never lat/lng, history point dumps, or WS payloads."""
    uid = user_id if user_id not in (None, "") else (
        getattr(actor, "id", None) if actor is not None else None
    )
    ctx = {
        "action": action,
        "user_id": str(uid) if uid not in (None, "") else None,
        "site_id": str(site_id) if site_id not in (None, "") else None,
    }
    if subject_user_id not in (None, ""):
        ctx["subject_user_id"] = str(subject_user_id)
    if result_count is not None:
        ctx["result_count"] = int(result_count)
    if alert_id not in (None, ""):
        ctx["alert_id"] = str(alert_id)
    return ctx


def audit_livetracking_attempt(action: str, *, actor=None, **ids):
    audit_print(
        f"livetracking {action} attempt",
        level="INFO",
        context=livetracking_audit_context(action=action, actor=actor, **ids),
    )


def audit_livetracking_success(action: str, *, actor=None, **ids):
    audit_print(
        f"livetracking {action} success",
        level="INFO",
        context=livetracking_audit_context(action=action, actor=actor, **ids),
    )


def audit_livetracking_failed(action: str, *, actor=None, reason: str | None = None, **ids):
    msg = (
        f"livetracking {action} failed"
        if not reason
        else f"livetracking {action} failed: {reason}"
    )
    audit_print(
        msg,
        level="WARN",
        context=livetracking_audit_context(action=action, actor=actor, **ids),
    )
