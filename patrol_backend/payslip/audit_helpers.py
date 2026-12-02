"""Sparse payslip audit helpers — ids/action/counts only (no salary/PDF binaries)."""

from __future__ import annotations

from audit.context import audit_print


def payslip_audit_context(
    *,
    action: str,
    actor=None,
    user_id=None,
    employee_id=None,
    record_id=None,
    template_id=None,
    org_id=None,
    month=None,
    status=None,
    generated_count=None,
    skipped_count=None,
    has_logo=None,
):
    """Small context only — never PDF bytes, logos, net_pay, or field_values."""
    uid = user_id if user_id not in (None, "") else (
        getattr(actor, "id", None) if actor is not None else None
    )
    ctx = {
        "action": action,
        "user_id": str(uid) if uid not in (None, "") else None,
        "employee_id": str(employee_id) if employee_id not in (None, "") else None,
        "record_id": str(record_id) if record_id not in (None, "") else None,
        "template_id": str(template_id) if template_id not in (None, "") else None,
        "org_id": str(org_id) if org_id not in (None, "") else None,
        "month": str(month) if month not in (None, "") else None,
        "status": str(status) if status not in (None, "") else None,
    }
    if generated_count is not None:
        ctx["generated_count"] = int(generated_count)
    if skipped_count is not None:
        ctx["skipped_count"] = int(skipped_count)
    if has_logo is not None:
        ctx["has_logo"] = bool(has_logo)
    return ctx


def ids_from_record(record, *, actor=None):
    """Pull small ids from a PayslipRecord — never salary or PDF fields."""
    if record is None:
        return {
            "user_id": getattr(actor, "id", None) if actor is not None else None,
            "employee_id": None,
            "record_id": None,
            "org_id": None,
            "month": None,
            "status": None,
        }
    return {
        "user_id": getattr(actor, "id", None) if actor is not None else None,
        "employee_id": getattr(record, "user_id", None),
        "record_id": getattr(record, "id", None),
        "org_id": getattr(record, "location_id", None),
        "month": getattr(record, "month", None),
        "status": getattr(record, "status", None),
    }


def ids_from_request_data(data, *, actor=None):
    """Pull small ids from request body — never salary figures or file binaries."""
    data = data or {}
    return {
        "user_id": getattr(actor, "id", None) if actor is not None else None,
        "employee_id": data.get("user_id") or data.get("employee_id"),
        "record_id": data.get("record_id") or data.get("id"),
        "template_id": data.get("template_id"),
        "org_id": data.get("location_id") or data.get("org_id"),
        "month": data.get("month"),
        "status": data.get("status"),
    }


def short_failure_reason(err_payload) -> str:
    """Map error payloads to short labels — never echo salary amounts."""
    if isinstance(err_payload, dict):
        msg = err_payload.get("error")
        if not isinstance(msg, str):
            return "validation"
    elif isinstance(err_payload, str):
        msg = err_payload
    else:
        return "validation"

    lowered = msg.lower()
    if "already marked as paid" in lowered or "cannot regenerate" in lowered:
        return "already paid"
    if "cannot be edited" in lowered:
        return "locked"
    if "payroll profile not found" in lowered:
        return "no profile"
    if "template not found" in lowered:
        return "no template"
    if "field config not found" in lowered:
        return "no field config"
    if "employee not found" in lowered:
        return "employee not found"
    if "already paid" in lowered:
        return "already paid"
    if "only approved" in lowered:
        return "not approved"
    if "already approved" in lowered:
        return "already approved"
    if "cannot be reopened" in lowered:
        return "cannot reopen"
    if "already in draft" in lowered:
        return "already draft"
    if "advance" in lowered or "recovery" in lowered:
        return "advance recovery"
    return "validation"


def audit_payslip_attempt(action: str, *, actor=None, **ids):
    audit_print(
        f"payslip {action} attempt",
        level="INFO",
        context=payslip_audit_context(action=action, actor=actor, **ids),
    )


def audit_payslip_success(action: str, *, actor=None, **ids):
    audit_print(
        f"payslip {action} success",
        level="INFO",
        context=payslip_audit_context(action=action, actor=actor, **ids),
    )


def audit_payslip_failed(action: str, *, actor=None, reason: str | None = None, **ids):
    msg = f"payslip {action} failed" if not reason else f"payslip {action} failed: {reason}"
    audit_print(
        msg,
        level="WARN",
        context=payslip_audit_context(action=action, actor=actor, **ids),
    )
