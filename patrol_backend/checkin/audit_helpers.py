"""Sparse checkin/scan audit helpers — ids and action names only (no QR/secrets)."""

from __future__ import annotations

from audit.context import audit_print


def checkin_audit_context(
    *,
    action: str,
    actor=None,
    user_id=None,
    assignment_id=None,
    checkpoint_id=None,
    site_id=None,
    shift_id=None,
):
    """Small context only — never passwords, tokens, face blobs, or QR payloads."""
    uid = user_id if user_id not in (None, "") else (
        getattr(actor, "id", None) if actor is not None else None
    )
    return {
        "action": action,
        "user_id": str(uid) if uid not in (None, "") else None,
        "assignment_id": str(assignment_id) if assignment_id not in (None, "") else None,
        "checkpoint_id": str(checkpoint_id) if checkpoint_id not in (None, "") else None,
        "site_id": str(site_id) if site_id not in (None, "") else None,
        "shift_id": str(shift_id) if shift_id not in (None, "") else None,
    }


def scan_ids_from_request(data, *, actor=None):
    """Pull small ids from scan request body — never include QR `data`."""
    data = data or {}
    guard = data.get("guard")
    return {
        "user_id": guard if guard not in (None, "") else getattr(actor, "id", None),
        "assignment_id": data.get("assign_id"),
        "checkpoint_id": data.get("checkpoint") or data.get("checkpoint_id"),
        "shift_id": data.get("shift"),
    }


def audit_checkin_attempt(action: str, *, actor=None, **ids):
    audit_print(
        f"{action} attempt",
        level="INFO",
        context=checkin_audit_context(action=action, actor=actor, **ids),
    )


def audit_checkin_success(action: str, *, actor=None, **ids):
    audit_print(
        f"{action} success",
        level="INFO",
        context=checkin_audit_context(action=action, actor=actor, **ids),
    )


def audit_checkin_failed(action: str, *, actor=None, reason: str | None = None, **ids):
    msg = f"{action} failed" if not reason else f"{action} failed: {reason}"
    audit_print(
        msg,
        level="WARN",
        context=checkin_audit_context(action=action, actor=actor, **ids),
    )
