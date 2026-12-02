"""Sparse tourlog audit helpers — ids and action names only (no notes/media)."""

from __future__ import annotations

from audit.context import audit_print


def tourlog_audit_context(
    *,
    entity: str,
    action: str,
    actor=None,
    tour_log_id=None,
    missed_checkpoint_id=None,
    incident_id=None,
    guard_id=None,
    shift_id=None,
    checkpoint_id=None,
):
    """Small context only — never notes, photos, tokens, or large payloads."""
    uid = getattr(actor, "id", None) if actor is not None else None
    return {
        "entity": entity,
        "action": action,
        "user_id": str(uid) if uid not in (None, "") else None,
        "tour_log_id": str(tour_log_id) if tour_log_id not in (None, "") else None,
        "missed_checkpoint_id": (
            str(missed_checkpoint_id) if missed_checkpoint_id not in (None, "") else None
        ),
        "incident_id": str(incident_id) if incident_id not in (None, "") else None,
        "guard_id": str(guard_id) if guard_id not in (None, "") else None,
        "shift_id": str(shift_id) if shift_id not in (None, "") else None,
        "checkpoint_id": str(checkpoint_id) if checkpoint_id not in (None, "") else None,
    }


def ids_from_request_data(data):
    """Pull small ids from request body — never notes/photo/media fields."""
    data = data or {}
    return {
        "guard_id": data.get("guard"),
        "shift_id": data.get("shift"),
        "checkpoint_id": data.get("checkpoint"),
    }


def audit_tourlog_attempt(entity: str, action: str, *, actor=None, **ids):
    audit_print(
        f"{entity} {action} attempt",
        level="INFO",
        context=tourlog_audit_context(entity=entity, action=action, actor=actor, **ids),
    )


def audit_tourlog_success(entity: str, action: str, *, actor=None, **ids):
    audit_print(
        f"{entity} {action} success",
        level="INFO",
        context=tourlog_audit_context(entity=entity, action=action, actor=actor, **ids),
    )


def audit_tourlog_failed(entity: str, action: str, *, actor=None, **ids):
    audit_print(
        f"{entity} {action} failed",
        level="WARN",
        context=tourlog_audit_context(entity=entity, action=action, actor=actor, **ids),
    )
