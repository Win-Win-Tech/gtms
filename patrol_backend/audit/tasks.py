"""Celery tasks: persist audit batches + retention cleanup."""

from __future__ import annotations

import logging
from datetime import timedelta
from uuid import UUID

from celery import shared_task
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

logger = logging.getLogger(__name__)


def _parse_dt(value):
    if value is None:
        return timezone.now()
    if hasattr(value, "isoformat") and not isinstance(value, str):
        return value
    parsed = parse_datetime(str(value))
    if parsed is None:
        return timezone.now()
    if timezone.is_naive(parsed):
        return timezone.make_aware(parsed, timezone.get_current_timezone())
    return parsed


@shared_task(name="audit.tasks.persist_audit_batch", ignore_result=True)
def persist_audit_batch(payload: dict) -> None:
    """
    Upsert optional device, insert ApiAuditLog, bulk_create ExecutionDebugLog.
    Never raises to the worker in a way that retries forever on bad data —
    log and return.
    """
    try:
        from .models import ApiAuditLog, ExecutionDebugLog, UserDevice

        request_id = payload.get("request_id")
        if not request_id:
            return
        rid = UUID(str(request_id))

        user_id = payload.get("user_id") or None
        device_info = payload.get("device") or {}
        user_device_id = None

        device_id = (device_info.get("device_id") or "").strip()
        if device_id:
            app_version = (device_info.get("app_version") or "")[:64]
            defaults = {
                "client_type": (device_info.get("client_type") or "")[:16],
                "platform": (device_info.get("platform") or "")[:16],
                "os_version": (device_info.get("os_version") or "")[:64],
                "browser_name": (device_info.get("browser_name") or "")[:64],
                "browser_version": (device_info.get("browser_version") or "")[:64],
                "last_seen_at": timezone.now(),
            }
            # Unique on (user, device_id, app_version). user may be null for anonymous.
            lookup = {
                "device_id": device_id[:255],
                "app_version": app_version,
                "user_id": user_id,
            }
            with transaction.atomic():
                device, created = UserDevice.objects.get_or_create(
                    **lookup,
                    defaults={
                        **defaults,
                        "first_seen_at": timezone.now(),
                    },
                )
                if not created:
                    for k, v in defaults.items():
                        setattr(device, k, v)
                    device.save(update_fields=list(defaults.keys()))
                user_device_id = device.id

        created_at = _parse_dt(payload.get("created_at"))
        ApiAuditLog.objects.update_or_create(
            request_id=rid,
            defaults={
                "user_device_id": user_device_id,
                "user_id": user_id,
                "endpoint": (payload.get("endpoint") or "")[:512],
                "http_method": (payload.get("http_method") or "")[:16],
                "request_payload": payload.get("request_payload"),
                "response_payload": payload.get("response_payload"),
                "status_code": payload.get("status_code"),
                "duration_ms": payload.get("duration_ms"),
                "ip_address": payload.get("ip_address") or None,
                "created_at": created_at,
            },
        )

        steps = payload.get("debug_steps") or []
        if steps:
            rows = []
            for step in steps:
                rows.append(
                    ExecutionDebugLog(
                        request_id=rid,
                        step_order=int(step.get("step_order") or 0),
                        module_name=(step.get("module_name") or "")[:255],
                        function_name=(step.get("function_name") or "")[:255],
                        log_level=(step.get("log_level") or "INFO")[:16],
                        message=step.get("message") or "",
                        context_data=step.get("context_data"),
                        created_at=_parse_dt(step.get("created_at")),
                    )
                )
            ExecutionDebugLog.objects.bulk_create(rows, batch_size=200)
    except Exception:
        logger.exception("persist_audit_batch failed for payload request_id=%s", payload.get("request_id"))


@shared_task(name="audit.tasks.cleanup_old_audit_logs", ignore_result=True)
def cleanup_old_audit_logs() -> dict:
    """Retention: API logs 180d; debug 30–60d; ERROR debug keep longer."""
    from .models import ApiAuditLog, ExecutionDebugLog

    api_days = int(getattr(settings, "AUDIT_API_LOG_RETENTION_DAYS", 180))
    debug_days = int(getattr(settings, "AUDIT_DEBUG_LOG_RETENTION_DAYS", 45))
    error_days = int(getattr(settings, "AUDIT_DEBUG_ERROR_RETENTION_DAYS", 90))

    now = timezone.now()
    api_cutoff = now - timedelta(days=api_days)
    debug_cutoff = now - timedelta(days=debug_days)
    error_cutoff = now - timedelta(days=error_days)

    deleted_api, _ = ApiAuditLog.objects.filter(created_at__lt=api_cutoff).delete()

    # Non-ERROR debug older than debug_days
    deleted_debug, _ = (
        ExecutionDebugLog.objects.filter(created_at__lt=debug_cutoff)
        .exclude(log_level=ExecutionDebugLog.LEVEL_ERROR)
        .delete()
    )
    # ERROR debug older than error_days
    deleted_error, _ = ExecutionDebugLog.objects.filter(
        created_at__lt=error_cutoff,
        log_level=ExecutionDebugLog.LEVEL_ERROR,
    ).delete()

    result = {
        "deleted_api": deleted_api,
        "deleted_debug": deleted_debug,
        "deleted_error_debug": deleted_error,
    }
    logger.info("audit retention cleanup: %s", result)
    return result
