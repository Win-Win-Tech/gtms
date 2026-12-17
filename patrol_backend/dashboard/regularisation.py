"""Shared regularisation validation and edit-reason history helpers."""

from __future__ import annotations

from collections.abc import Mapping

from django.utils import timezone
from rest_framework.exceptions import ValidationError

from patrol_backend.utils.timezone_utils import get_user_timezone_from_request


ACTION_LABELS = {
    "force_checkout": "Manual Check-Out",
    "edit_boundary": "Edit Check-In / Check-Out",
    "add_punch": "Add Punch",
    "edit_punch": "Edit Punch",
    "delete_punch": "Delete Punch",
    "bulk_entry": "Bulk Attendance Entry",
    "bulk_weekoff": "Bulk Week Off",
    "monthly_mark_present": "Mark Present (Monthly)",
    "monthly_mark_weekoff": "Mark Week Off (Monthly)",
    "monthly_mark_empty": "Mark Empty (Monthly)",
    "create_assignment": "Create Shift Assignment",
    "edit_assignment": "Edit Shift Assignment",
    "delete_assignment": "Delete Shift Assignment",
    "edit_user": "Edit User",
    "toggle_user_active": "Toggle User Status",
}


def resolve_org_timezone(request=None, location_id=None):
    """Resolve the organisation's timezone for display, defaulting to Asia/Kolkata."""
    return get_user_timezone_from_request(request, location_id=location_id)


def require_reason(data, min_length=1, field_names=("reason", "edit_reason")):
    """Extract and validate a non-empty reason string from request data."""
    raw = None
    if isinstance(data, Mapping):
        for field in field_names:
            val = data.get(field)
            if isinstance(val, str):
                trimmed = val.strip()
                if trimmed:
                    raw = trimmed
                    break
    if not raw or len(raw) < min_length:
        raise ValidationError({"reason": ["Reason is required."]})
    return raw


def _safe_actor(actor):
    if actor is not None and getattr(actor, "is_authenticated", False):
        return actor
    return None


def record_edit_reason(
    *,
    entity_type: str,
    target_id,
    action: str,
    reason: str,
    performed_by=None,
    performed_on=None,
    attendance_checkin=None,
    assignment_id=None,
    target_user=None,
    target_user_id=None,
    org_location=None,
    org_location_id=None,
    site=None,
    site_id=None,
    target_date=None,
):
    """Append an immutable chronological edit-reason entry for audit popovers."""
    trimmed = (reason or "").strip() if isinstance(reason, str) else ""
    if not trimmed:
        return None

    from dashboard.models import EditReasonHistory

    actor = _safe_actor(performed_by)
    att_id = getattr(attendance_checkin, "id", attendance_checkin)
    resolved_target_user_id = target_user_id or (
        getattr(target_user, "id", None) if target_user is not None else None
    )
    resolved_org_id = org_location_id or (
        getattr(org_location, "id", None) if org_location is not None else None
    )
    resolved_site_id = site_id or (
        getattr(site, "id", None) if site is not None else None
    )

    return EditReasonHistory.objects.create(
        entity_type=entity_type,
        target_id=str(target_id),
        attendance_checkin_id=att_id,
        assignment_id=assignment_id,
        target_user_id=resolved_target_user_id,
        org_location_id=resolved_org_id,
        site_id=resolved_site_id,
        action=action,
        target_date=target_date,
        reason=trimmed,
        performed_by=actor,
        performed_on=performed_on or timezone.now(),
    )
