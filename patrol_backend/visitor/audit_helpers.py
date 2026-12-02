"""Sparse visitor audit helpers — ids/action/status only (no photos/OTP/tokens)."""

from __future__ import annotations

from audit.context import audit_print


def visitor_audit_context(
    *,
    action: str,
    actor=None,
    user_id=None,
    entry_id=None,
    site_id=None,
    status=None,
):
    """Small context only — never ID photos, face images, OTP secrets, or tokens."""
    uid = user_id if user_id not in (None, "") else (
        getattr(actor, "id", None) if actor is not None else None
    )
    return {
        "action": action,
        "user_id": str(uid) if uid not in (None, "") else None,
        "entry_id": str(entry_id) if entry_id not in (None, "") else None,
        "site_id": str(site_id) if site_id not in (None, "") else None,
        "status": str(status) if status not in (None, "") else None,
    }


def ids_from_entry(entry, *, actor=None):
    """Pull small ids from a VisitorEntry — never photos/phone/OTP/tokens."""
    if entry is None:
        return {
            "user_id": getattr(actor, "id", None) if actor is not None else None,
            "entry_id": None,
            "site_id": None,
            "status": None,
        }
    return {
        "user_id": getattr(actor, "id", None) if actor is not None else None,
        "entry_id": getattr(entry, "id", None),
        "site_id": getattr(entry, "site_id", None),
        "status": getattr(entry, "status", None),
    }


def ids_from_request_data(data, *, actor=None):
    """Pull small ids from request body — never photos, IC images, or secrets."""
    data = data or {}
    return {
        "user_id": getattr(actor, "id", None) if actor is not None else None,
        "entry_id": data.get("entry_id"),
        "site_id": data.get("site_id"),
        "status": data.get("status"),
    }


def audit_visitor_attempt(action: str, *, actor=None, **ids):
    audit_print(
        f"visitor {action} attempt",
        level="INFO",
        context=visitor_audit_context(action=action, actor=actor, **ids),
    )


def audit_visitor_success(action: str, *, actor=None, **ids):
    audit_print(
        f"visitor {action} success",
        level="INFO",
        context=visitor_audit_context(action=action, actor=actor, **ids),
    )


def audit_visitor_failed(action: str, *, actor=None, reason: str | None = None, **ids):
    msg = f"visitor {action} failed" if not reason else f"visitor {action} failed: {reason}"
    audit_print(
        msg,
        level="WARN",
        context=visitor_audit_context(action=action, actor=actor, **ids),
    )
