"""
Celery helpers for notifications.

When enqueueing notify work from an HTTP request, pass parent_request_id
(from notifications.audit_helpers.capture_parent_request_id) in task kwargs.
Background beat jobs may omit parent_request_id.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Dict, Optional

from celery import shared_task

logger = logging.getLogger(__name__)


def _begin_worker_audit(parent_request_id: Optional[str] = None):
    """Start a worker-local audit buffer so audit_print is not a no-op."""
    from audit.context import start_request_audit

    rid = uuid.uuid4()
    start_request_audit(rid)
    return rid, parent_request_id


def _flush_worker_audit(
    request_id,
    *,
    parent_request_id: Optional[str] = None,
    endpoint: str = "celery://notifications",
    user_id: Optional[str] = None,
) -> None:
    """Enqueue debug steps (and a lightweight API ledger row) then clear context."""
    try:
        from django.utils import timezone

        from audit.context import clear_request_audit, get_debug_buffer
        from audit.tasks import persist_audit_batch

        debug_steps = list(get_debug_buffer() or [])
        if parent_request_id:
            for step in debug_steps:
                ctx = step.get("context_data")
                if isinstance(ctx, dict) and not ctx.get("parent_request_id"):
                    ctx["parent_request_id"] = str(parent_request_id)
        if not debug_steps:
            clear_request_audit()
            return
        payload = {
            "request_id": str(request_id),
            "user_id": str(user_id) if user_id else None,
            "device": {},
            "endpoint": endpoint[:512],
            "http_method": "CELERY",
            "request_payload": (
                {"parent_request_id": str(parent_request_id)}
                if parent_request_id
                else None
            ),
            "response_payload": None,
            "status_code": None,
            "duration_ms": None,
            "ip_address": None,
            "created_at": timezone.now().isoformat(),
            "debug_steps": debug_steps,
        }
        persist_audit_batch.delay(payload)
    except Exception:
        logger.exception(
            "notifications worker audit flush failed (request_id=%s)", request_id
        )
    finally:
        from audit.context import clear_request_audit

        clear_request_audit()


@shared_task(name="notifications.tasks.notify_user_async", ignore_result=True)
def notify_user_async(
    user_id: str,
    notif_type: str,
    title: str,
    body: str = "",
    data: Optional[Dict[str, Any]] = None,
    entry_id: Optional[str] = None,
    parent_request_id: Optional[str] = None,
) -> None:
    """
    Async notify path for callers that enqueue from HTTP.

    Example (from a view/service):
        from notifications.audit_helpers import capture_parent_request_id
        notify_user_async.delay(
            str(user.id),
            notif_type,
            title,
            body,
            data=payload,
            entry_id=str(entry.id) if entry else None,
            parent_request_id=capture_parent_request_id(),
        )
    """
    from django.contrib.auth import get_user_model

    from .services import notify_user

    User = get_user_model()
    rid, parent = _begin_worker_audit(parent_request_id)
    try:
        try:
            user = User.objects.get(pk=user_id)
        except User.DoesNotExist:
            logger.warning("notify_user_async: user not found id=%s", user_id)
            return

        entry = None
        if entry_id:
            try:
                from visitor.models import VisitorEntry

                entry = VisitorEntry.objects.filter(pk=entry_id).first()
            except Exception:
                entry = None

        notify_user(
            user,
            notif_type,
            title,
            body or "",
            data=data,
            entry=entry,
            parent_request_id=parent,
        )
    finally:
        _flush_worker_audit(
            rid,
            parent_request_id=parent,
            endpoint="celery://notifications.notify_user_async",
            user_id=str(user_id) if user_id else None,
        )
