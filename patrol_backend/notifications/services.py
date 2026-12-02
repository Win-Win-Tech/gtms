"""
FCM push + notification history helpers.

Never raise into visitor APIs — all failures are logged on NotificationLog.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, Optional

from django.conf import settings
from django.utils import timezone

from visitor.contact_details import entry_visitor_name

from .audit_helpers import (
    audit_notify_attempt,
    audit_notify_failed,
    audit_notify_success,
)
from .models import DeviceToken, NotificationLog

logger = logging.getLogger(__name__)

_firebase_app = None


def entry_notify_actor(entry):
    """Prefer scanned_by (invite QR), else created_by (manual entry)."""
    return getattr(entry, "scanned_by", None) or getattr(entry, "created_by", None)


def _entry_payload(entry, notif_type: str, extra: Optional[Dict[str, Any]] = None) -> Dict[str, str]:
    visitor = getattr(entry, "visitor", None)
    data = {
        "type": notif_type,
        "entry_id": str(entry.id),
        "visitor_name": entry_visitor_name(entry),
        "ic_passport_number": getattr(visitor, "ic_passport_number", "") or "",
        "status": entry.status or "",
        "host_id": str(entry.host_id) if entry.host_id else "",
        "location_id": str(entry.location_id) if entry.location_id else "",
        "entry_source": getattr(entry, "entry_source", "") or "",
    }
    if extra:
        for k, v in extra.items():
            if v is None:
                continue
            data[str(k)] = str(v)
    return data


def _init_firebase():
    global _firebase_app
    if _firebase_app is not None:
        return _firebase_app

    cred_path = getattr(settings, "FCM_CREDENTIALS_PATH", None) or os.environ.get(
        "FCM_CREDENTIALS_PATH", ""
    )
    if not cred_path or not os.path.isfile(cred_path):
        logger.warning("FCM credentials missing at %s — push send skipped", cred_path)
        return None

    try:
        import firebase_admin
        from firebase_admin import credentials

        if not firebase_admin._apps:
            cred = credentials.Certificate(cred_path)
            _firebase_app = firebase_admin.initialize_app(cred)
        else:
            _firebase_app = firebase_admin.get_app()
        return _firebase_app
    except Exception as exc:
        logger.exception("Firebase init failed: %s", exc)
        return None


def _send_fcm(tokens: list[str], title: str, body: str, data: Dict[str, str]) -> tuple[bool, str]:
    if not tokens:
        return False, "no_tokens"
    app = _init_firebase()
    if app is None:
        return False, "firebase_not_configured"
    try:
        from firebase_admin import messaging

        # FCM data values must be strings
        str_data = {str(k): str(v) for k, v in (data or {}).items()}
        message = messaging.MulticastMessage(
            tokens=tokens,
            notification=messaging.Notification(title=title, body=body),
            data=str_data,
            android=messaging.AndroidConfig(priority="high"),
            apns=messaging.APNSConfig(
                payload=messaging.APNSPayload(
                    aps=messaging.Aps(sound="default", content_available=True)
                )
            ),
        )
        result = messaging.send_each_for_multicast(message)
        # Deactivate invalid tokens
        for idx, resp in enumerate(result.responses):
            if resp.success:
                continue
            err = str(getattr(resp, "exception", "") or "")
            if "NotRegistered" in err or "InvalidArgument" in err or "UNREGISTERED" in err:
                DeviceToken.objects.filter(token=tokens[idx]).update(is_active=False)
        if result.success_count == 0 and result.failure_count > 0:
            return False, f"all_failed:{result.failure_count}"
        return True, f"sent={result.success_count} failed={result.failure_count}"
    except Exception as exc:
        logger.exception("FCM send failed: %s", exc)
        return False, str(exc)


def get_active_mobile_tokens(user) -> list[str]:
    """Active android/ios FCM tokens for a user."""
    if not user:
        return []
    return list(
        DeviceToken.objects.filter(
            user=user,
            is_active=True,
            device_type__in=[DeviceToken.DEVICE_ANDROID, DeviceToken.DEVICE_IOS],
        ).values_list("token", flat=True)
    )


def send_push_to_user(
    user,
    title: str,
    body: str,
    data: Optional[Dict[str, Any]] = None,
    *,
    parent_request_id: Optional[str] = None,
) -> tuple[bool, str]:
    """
    Send FCM only (no NotificationLog).
    Use for domains that keep their own inbox (e.g. livetracking alerts).

    parent_request_id: optional correlation id when called from a Celery worker
    that was enqueued from an HTTP request. Sync HTTP callers omit this — they
    already share the request thread's request_id via audit_print.
    """
    notif_type = None
    if isinstance(data, dict):
        notif_type = data.get("type") or data.get("alert_type")
    audit_kwargs = {
        "user_id": getattr(user, "id", None),
        "notif_type": notif_type,
        "parent_request_id": parent_request_id,
    }
    if not user:
        audit_notify_failed("push", reason="no user", **audit_kwargs)
        return False, "no_user"
    audit_notify_attempt("push", **audit_kwargs)
    tokens = get_active_mobile_tokens(user)
    audit_kwargs["token_count"] = len(tokens)
    if not tokens:
        audit_notify_failed("push", reason="no tokens", **audit_kwargs)
        return False, "no_active_mobile_tokens"
    str_data = {str(k): str(v) for k, v in (data or {}).items() if v is not None}
    # Never pass title/body into audit — ids + type + counts only.
    ok, detail = _send_fcm(tokens, title, body or "", str_data)
    if ok:
        audit_notify_success("push", delivery_status="sent", **audit_kwargs)
    else:
        reason = "send failed"
        if detail == "firebase_not_configured":
            reason = "firebase not configured"
        elif detail and detail.startswith("all_failed"):
            reason = "all failed"
        audit_notify_failed("push", reason=reason, delivery_status="failed", **audit_kwargs)
    return ok, detail


def _dispatch_notification_inbox_ws(user, log: NotificationLog) -> None:
    """
    Best-effort WebSocket ping so the web header badge + NotificationHistory refresh
    without a full page reload (support tickets, visitor, etc.).
    """
    try:
        from asgiref.sync import async_to_sync
        from channels.layers import get_channel_layer

        channel_layer = get_channel_layer()
        if channel_layer is None:
            return
        async_to_sync(channel_layer.group_send)(
            f"notif_user_{user.id}",
            {
                "type": "notification_inbox",
                "notification_id": str(log.id),
                "notif_type": log.type,
                "title": log.title or "",
                "body": log.body or "",
            },
        )
    except Exception:
        logger.exception(
            "notification inbox WS dispatch failed user=%s log=%s",
            getattr(user, "id", None),
            getattr(log, "id", None),
        )


def notify_user(
    user,
    notif_type: str,
    title: str,
    body: str,
    data: Optional[Dict[str, Any]] = None,
    entry=None,
    *,
    parent_request_id: Optional[str] = None,
) -> Optional[NotificationLog]:
    """
    Create history row + attempt FCM to android/ios tokens + web inbox WS ping.
    Returns NotificationLog or None if user is missing.

    Sync HTTP callers: audit_print joins the active request_id buffer.
    Async Celery callers: pass parent_request_id (from capture_parent_request_id
    at enqueue time) so debug context can correlate back to the HTTP request.
    Background beat jobs may omit parent_request_id.
    """
    audit_kwargs = {
        "user_id": getattr(user, "id", None) if user else None,
        "notif_type": notif_type,
        "entry_id": getattr(entry, "id", None) if entry is not None else None,
        "parent_request_id": parent_request_id,
    }
    if not user:
        audit_notify_failed("send", reason="no user", **audit_kwargs)
        return None

    audit_notify_attempt("send", **audit_kwargs)

    payload = dict(data or {})
    payload.setdefault("type", notif_type)

    log = NotificationLog.objects.create(
        user=user,
        type=notif_type,
        title=title,
        body=body or "",
        data=payload,
        related_entry=entry,
        channel=NotificationLog.CHANNEL_PUSH,
        delivery_status=NotificationLog.STATUS_PENDING,
    )
    audit_kwargs["notification_id"] = getattr(log, "id", None)

    # Web clients: refresh badge/list even when no mobile tokens exist.
    _dispatch_notification_inbox_ws(user, log)

    tokens = get_active_mobile_tokens(user)
    audit_kwargs["token_count"] = len(tokens)

    if not tokens:
        log.delivery_status = NotificationLog.STATUS_SKIPPED
        log.error_message = "no_active_mobile_tokens"
        log.sent_at = timezone.now()
        log.save(update_fields=["delivery_status", "error_message", "sent_at"])
        audit_notify_success(
            "send", delivery_status=NotificationLog.STATUS_SKIPPED, **audit_kwargs
        )
        return log

    # Never audit title/body — NotificationLog already stores them.
    ok, detail = _send_fcm(tokens, title, body, {k: str(v) for k, v in payload.items()})
    log.sent_at = timezone.now()
    if ok:
        log.delivery_status = NotificationLog.STATUS_SENT
        log.error_message = detail if "failed=" in detail else ""
        log.save(update_fields=["delivery_status", "error_message", "sent_at"])
        audit_notify_success(
            "send", delivery_status=NotificationLog.STATUS_SENT, **audit_kwargs
        )
    else:
        log.delivery_status = NotificationLog.STATUS_FAILED
        log.error_message = detail[:2000]
        log.save(update_fields=["delivery_status", "error_message", "sent_at"])
        audit_notify_failed(
            "send",
            reason="send failed",
            delivery_status=NotificationLog.STATUS_FAILED,
            **audit_kwargs,
        )
    return log


def notify_visitor_pending(entry, *, parent_request_id: Optional[str] = None) -> None:
    """Notify host that an entry needs approval."""
    try:
        host = entry.host
        if not host:
            return
        visitor_name = getattr(entry.visitor, "visitor_name", "Visitor")
        title = "Visitor approval needed"
        body = f"{visitor_name} is waiting for your approval."
        notify_user(
            host,
            NotificationLog.TYPE_VISITOR_PENDING,
            title,
            body,
            data=_entry_payload(entry, NotificationLog.TYPE_VISITOR_PENDING),
            entry=entry,
            parent_request_id=parent_request_id,
        )
    except Exception:
        logger.exception("notify_visitor_pending failed entry=%s", getattr(entry, "id", None))


def notify_visitor_host_action(
    entry,
    notif_type: str,
    title: str,
    body: str,
    extra=None,
    *,
    parent_request_id: Optional[str] = None,
) -> None:
    """Notify created_by / scanned_by after host approve/cancel/revert/reschedule."""
    try:
        actor = entry_notify_actor(entry)
        if not actor:
            return
        # Dedupe if host acted on their own entry
        if entry.host_id and str(entry.host_id) == str(actor.id):
            return
        notify_user(
            actor,
            notif_type,
            title,
            body,
            data=_entry_payload(entry, notif_type, extra),
            entry=entry,
            parent_request_id=parent_request_id,
        )
    except Exception:
        logger.exception(
            "notify_visitor_host_action failed type=%s entry=%s",
            notif_type,
            getattr(entry, "id", None),
        )


def notify_vehicle_overstay(
    entry, recipients, *, parent_request_id: Optional[str] = None
) -> int:
    """
    Write NotificationLog + FCM for each overstay recipient.
    Returns count of logs created (0 if none / failure).
    """
    from visitor.anpr.gate import normalize_plate

    if not entry or not recipients:
        return 0

    plate = normalize_plate(getattr(entry, "vehicle_number", "") or "") or (
        (getattr(entry, "vehicle_number", None) or "UNKNOWN").strip().upper()
    )
    site = getattr(entry, "site", None)
    site_name = getattr(site, "name", None) or "site"
    visitor_name = entry_visitor_name(entry).strip()
    if visitor_name and normalize_plate(visitor_name) == plate:
        visitor_name = ""

    title = "Vehicle overstay"
    body_parts = [f"Vehicle {plate} overstay at {site_name}."]
    if visitor_name:
        body_parts.append(f"Visitor: {visitor_name}.")
    check_in = getattr(entry, "check_in_time", None)
    if check_in:
        body_parts.append(f"Check-in: {check_in.isoformat()}.")
    body = " ".join(body_parts)

    extra = {
        "vehicle_number": plate,
        "site_id": str(site.id) if site else "",
        "site_name": site_name,
    }
    if check_in:
        extra["check_in_time"] = check_in.isoformat()

    created = 0
    for user in recipients:
        try:
            log = notify_user(
                user,
                NotificationLog.TYPE_VEHICLE_OVERSTAY,
                title,
                body,
                data=_entry_payload(entry, NotificationLog.TYPE_VEHICLE_OVERSTAY, extra),
                entry=entry,
                parent_request_id=parent_request_id,
            )
            if log is not None:
                created += 1
        except Exception:
            logger.exception(
                "notify_vehicle_overstay failed entry=%s user=%s",
                getattr(entry, "id", None),
                getattr(user, "id", None),
            )
    if created:
        audit_notify_success(
            "overstay-batch",
            notif_type=NotificationLog.TYPE_VEHICLE_OVERSTAY,
            entry_id=getattr(entry, "id", None),
            result_count=created,
            parent_request_id=parent_request_id,
        )
    else:
        audit_notify_failed(
            "overstay-batch",
            reason="none created",
            notif_type=NotificationLog.TYPE_VEHICLE_OVERSTAY,
            entry_id=getattr(entry, "id", None),
            result_count=0,
            parent_request_id=parent_request_id,
        )
    return created
