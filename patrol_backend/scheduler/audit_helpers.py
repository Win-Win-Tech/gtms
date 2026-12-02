"""Sparse scheduler audit helpers — ids and action names only (no secrets)."""

from __future__ import annotations

from audit.context import audit_print


def scheduler_audit_context(
    *,
    entity: str,
    action: str,
    actor=None,
    org_id=None,
    site_id=None,
    shift_id=None,
    target_user_id=None,
):
    """Small context only — never passwords, tokens, or large payloads."""
    uid = getattr(actor, "id", None) if actor is not None else None
    return {
        "entity": entity,
        "action": action,
        "user_id": str(uid) if uid not in (None, "") else None,
        "org_id": str(org_id) if org_id not in (None, "") else None,
        "site_id": str(site_id) if site_id not in (None, "") else None,
        "shift_id": str(shift_id) if shift_id not in (None, "") else None,
        "target_user_id": str(target_user_id) if target_user_id not in (None, "") else None,
    }


def audit_scheduler_attempt(entity: str, action: str, *, actor=None, **ids):
    audit_print(
        f"{entity} {action} attempt",
        level="INFO",
        context=scheduler_audit_context(entity=entity, action=action, actor=actor, **ids),
    )


def audit_scheduler_success(entity: str, action: str, *, actor=None, **ids):
    audit_print(
        f"{entity} {action} success",
        level="INFO",
        context=scheduler_audit_context(entity=entity, action=action, actor=actor, **ids),
    )


def audit_scheduler_failed(entity: str, action: str, *, actor=None, **ids):
    audit_print(
        f"{entity} {action} failed",
        level="WARN",
        context=scheduler_audit_context(entity=entity, action=action, actor=actor, **ids),
    )
