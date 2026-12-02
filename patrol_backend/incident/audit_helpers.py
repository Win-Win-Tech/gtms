"""Sparse incident audit helpers — ids/action/status only (no photos/video/audio)."""

from __future__ import annotations

from audit.context import audit_print


def incident_audit_context(
    *,
    action: str,
    actor=None,
    user_id=None,
    incident_id=None,
    site_id=None,
    status=None,
):
    """Small context only — never photos, videos, base64, tokens, or descriptions."""
    uid = user_id if user_id not in (None, "") else (
        getattr(actor, "id", None) if actor is not None else None
    )
    return {
        "action": action,
        "user_id": str(uid) if uid not in (None, "") else None,
        "incident_id": str(incident_id) if incident_id not in (None, "") else None,
        "site_id": str(site_id) if site_id not in (None, "") else None,
        "status": str(status) if status not in (None, "") else None,
    }


def ids_from_incident(incident, *, actor=None):
    """Pull small ids from an incidentreport — never media or description fields."""
    if incident is None:
        return {
            "user_id": getattr(actor, "id", None) if actor is not None else None,
            "incident_id": None,
            "site_id": None,
            "status": None,
        }
    return {
        "user_id": getattr(actor, "id", None) if actor is not None else None,
        "incident_id": getattr(incident, "id", None),
        "site_id": getattr(incident, "site_id", None),
        "status": getattr(incident, "status", None),
    }


def ids_from_request_data(data, *, actor=None):
    """Pull small ids from request body — never photo/video/audio/base64/tokens."""
    data = data or {}
    return {
        "user_id": getattr(actor, "id", None) if actor is not None else None,
        "incident_id": data.get("incident_id") or data.get("id"),
        "site_id": data.get("site_id"),
        "status": data.get("status"),
    }


def audit_incident_attempt(action: str, *, actor=None, **ids):
    audit_print(
        f"incident {action} attempt",
        level="INFO",
        context=incident_audit_context(action=action, actor=actor, **ids),
    )


def audit_incident_success(action: str, *, actor=None, **ids):
    audit_print(
        f"incident {action} success",
        level="INFO",
        context=incident_audit_context(action=action, actor=actor, **ids),
    )


def audit_incident_failed(action: str, *, actor=None, reason: str | None = None, **ids):
    msg = f"incident {action} failed" if not reason else f"incident {action} failed: {reason}"
    audit_print(
        msg,
        level="WARN",
        context=incident_audit_context(action=action, actor=actor, **ids),
    )
