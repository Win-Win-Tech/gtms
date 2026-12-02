"""Sparse rollcall audit helpers — ids/action/status only (no photos/tokens)."""

from __future__ import annotations

from audit.context import audit_print


def rollcall_audit_context(
    *,
    action: str,
    actor=None,
    user_id=None,
    session_id=None,
    site_id=None,
    shift_id=None,
    status=None,
):
    """Small context only — never start/end photos, base64, or tokens."""
    uid = user_id if user_id not in (None, "") else (
        getattr(actor, "id", None) if actor is not None else None
    )
    return {
        "action": action,
        "user_id": str(uid) if uid not in (None, "") else None,
        "session_id": str(session_id) if session_id not in (None, "") else None,
        "site_id": str(site_id) if site_id not in (None, "") else None,
        "shift_id": str(shift_id) if shift_id not in (None, "") else None,
        "status": str(status) if status not in (None, "") else None,
    }


def ids_from_session(session, *, actor=None):
    """Pull small ids from a RollCallSession — never photo fields."""
    if session is None:
        return {
            "user_id": getattr(actor, "id", None) if actor is not None else None,
            "session_id": None,
            "site_id": None,
            "shift_id": None,
            "status": None,
        }
    return {
        "user_id": getattr(actor, "id", None) if actor is not None else None,
        "session_id": getattr(session, "id", None),
        "site_id": getattr(session, "site_id", None),
        "shift_id": getattr(session, "shift_id", None),
        "status": getattr(session, "status", None),
    }


def ids_from_request_data(data, *, actor=None, session_id=None):
    """Pull small ids from request body — never photos/base64/tokens."""
    data = data or {}
    return {
        "user_id": getattr(actor, "id", None) if actor is not None else None,
        "session_id": session_id or data.get("session_id") or data.get("id"),
        "site_id": data.get("site_id"),
        "shift_id": data.get("shift_id"),
        "status": data.get("status"),
    }


def audit_rollcall_attempt(action: str, *, actor=None, **ids):
    audit_print(
        f"rollcall {action} attempt",
        level="INFO",
        context=rollcall_audit_context(action=action, actor=actor, **ids),
    )


def audit_rollcall_success(action: str, *, actor=None, **ids):
    audit_print(
        f"rollcall {action} success",
        level="INFO",
        context=rollcall_audit_context(action=action, actor=actor, **ids),
    )


def audit_rollcall_failed(action: str, *, actor=None, reason: str | None = None, **ids):
    msg = f"rollcall {action} failed" if not reason else f"rollcall {action} failed: {reason}"
    audit_print(
        msg,
        level="WARN",
        context=rollcall_audit_context(action=action, actor=actor, **ids),
    )
