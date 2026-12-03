"""HTTP API audit middleware — buffer in-request, Celery flush after response."""

from __future__ import annotations

import logging
import time
import uuid

from django.conf import settings
from django.utils import timezone

from .context import (
    clear_request_audit,
    get_debug_buffer,
    get_request_id,
    set_flush_meta,
    start_request_audit,
)
from .sanitize import sanitize_request_payload, sanitize_response_payload

logger = logging.getLogger(__name__)


def _enabled() -> bool:
    return bool(getattr(settings, "AUDIT_API_LOGGING_ENABLED", False))


def _skip_path(path: str) -> bool:
    prefixes = getattr(settings, "AUDIT_SKIP_PATH_PREFIXES", None) or (
        "/static/",
        "/media/",
        "/admin/jsi18n/",
    )
    for prefix in prefixes:
        if path.startswith(prefix):
            return True
    return False


def _client_ip(request) -> str | None:
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    if forwarded:
        return forwarded.split(",")[0].strip()[:45] or None
    addr = request.META.get("REMOTE_ADDR")
    return (addr or None) and str(addr)[:45]


def _header(request, name: str) -> str:
    # X-Client-Type → HTTP_X_CLIENT_TYPE
    meta_key = "HTTP_" + name.upper().replace("-", "_")
    return (request.META.get(meta_key) or "").strip()


def _device_from_headers(request) -> dict:
    device_id = _header(request, "X-Device-ID")
    if not device_id:
        return {}
    return {
        "device_id": device_id,
        "client_type": _header(request, "X-Client-Type"),
        "platform": _header(request, "X-Platform"),
        "os_version": _header(request, "X-OS-Version"),
        "browser_name": _header(request, "X-Browser-Name"),
        "browser_version": _header(request, "X-Browser-Version"),
        "app_version": _header(request, "X-App-Version"),
    }


def _user_id(request):
    """Prefer authenticated request.user after the view (and auth middleware) ran."""
    user = getattr(request, "user", None)
    if user is not None and getattr(user, "is_authenticated", False):
        return str(user.id)
    return None


def _is_login_endpoint(path: str) -> bool:
    p = (path or "").rstrip("/").lower()
    return p.endswith("/auth/login") or p.endswith("/login")


def _email_from_sanitized_request(request_payload) -> str | None:
    """Pull email from sanitized request body (password already redacted)."""
    if not isinstance(request_payload, dict):
        return None
    candidates = [request_payload]
    body = request_payload.get("body")
    if isinstance(body, dict):
        candidates.append(body)
    form = request_payload.get("form")
    if isinstance(form, dict):
        candidates.append(form)
    for blob in candidates:
        email = blob.get("email") or blob.get("username")
        if isinstance(email, str) and "@" in email and "***" not in email:
            return email.strip()[:255] or None
    return None


def _user_id_from_response_payload(response_payload) -> str | None:
    if not isinstance(response_payload, dict):
        return None
    data = response_payload.get("data")
    if isinstance(data, dict):
        for key in ("id", "user_id"):
            val = data.get(key)
            if val:
                return str(val)
        nested = data.get("user")
        if isinstance(nested, dict) and nested.get("id"):
            return str(nested["id"])
    # Flat / alternate shapes
    for key in ("id", "user_id"):
        val = response_payload.get(key)
        if val and key != "status":
            return str(val)
    return None


def _user_id_from_debug_steps(debug_steps) -> str | None:
    for step in debug_steps or []:
        if not isinstance(step, dict):
            continue
        ctx = step.get("context_data") or step.get("context") or {}
        if isinstance(ctx, dict) and ctx.get("user_id"):
            return str(ctx["user_id"])
    return None


def _lookup_user_id_by_email(email: str) -> str | None:
    if not email:
        return None
    try:
        from django.contrib.auth import get_user_model

        User = get_user_model()
        user = User.objects.filter(email__iexact=email).only("id").first()
        return str(user.id) if user else None
    except Exception:
        logger.exception("audit login user email lookup failed")
        return None


def _resolve_user_id(
    request,
    *,
    status_code,
    request_payload,
    response_payload,
    debug_steps,
) -> str | None:
    """
    Capture actor for the audit row.

    JWT/session login authenticates inside the view and often leaves
    request.user anonymous until a later request carries the token — so for
    successful login endpoints we fall back to response/debug/email identity.
    """
    uid = _user_id(request)
    if uid:
        return uid

    if not _is_login_endpoint(getattr(request, "path", "") or ""):
        return None
    if status_code is None or not (200 <= int(status_code) < 300):
        return None

    uid = _user_id_from_response_payload(response_payload)
    if uid:
        return uid

    uid = _user_id_from_debug_steps(debug_steps)
    if uid:
        return uid

    email = _email_from_sanitized_request(request_payload)
    if email:
        return _lookup_user_id_by_email(email)
    return None


def _max_str() -> int:
    return int(getattr(settings, "AUDIT_MAX_PAYLOAD_CHARS", 2000))


def _enqueue_persist(payload: dict) -> None:
    try:
        from .tasks import persist_audit_batch

        persist_audit_batch.delay(payload)
    except Exception:
        logger.exception(
            "Failed to enqueue persist_audit_batch (request_id=%s); audit dropped",
            payload.get("request_id"),
        )


class ApiAuditMiddleware:
    """
    Generates request_id, optional device capture, sanitized API ledger,
    and schedules async bulk persist. Never raises into the request path.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not _enabled() or _skip_path(request.path):
            return self.get_response(request)

        request_id = uuid.uuid4()
        started = time.perf_counter()
        status_code = None
        response = None
        exc_info = None
        request_payload = None

        try:
            start_request_audit(request_id)
            request.audit_request_id = request_id  # noqa: B018 — attach for views
            try:
                request_payload = sanitize_request_payload(request, max_str=_max_str())
            except Exception:
                request_payload = {"_error": "request_sanitize_failed"}

            try:
                response = self.get_response(request)
                status_code = getattr(response, "status_code", None)
            except Exception as exc:
                exc_info = exc
                status_code = 500
                set_flush_meta(uncaught_exception=str(exc)[:500])
                raise
            return response
        finally:
            try:
                duration_ms = int((time.perf_counter() - started) * 1000)
                response_payload = None
                if response is not None:
                    try:
                        response_payload = sanitize_response_payload(
                            response, max_str=_max_str()
                        )
                    except Exception:
                        response_payload = {"_error": "response_sanitize_failed"}
                    try:
                        response["X-Request-ID"] = str(request_id)
                    except Exception:
                        pass
                elif exc_info is not None:
                    response_payload = {
                        "error": "uncaught_exception",
                        "detail": str(exc_info)[:500],
                    }

                debug_steps = []
                try:
                    debug_steps = list(get_debug_buffer() or [])
                except Exception:
                    debug_steps = []

                # Re-read request.user after the view so JWT/session auth that
                # ran inside the stack is preferred; login fallbacks last.
                resolved_user_id = _resolve_user_id(
                    request,
                    status_code=status_code,
                    request_payload=request_payload,
                    response_payload=response_payload,
                    debug_steps=debug_steps,
                )

                payload = {
                    "request_id": str(get_request_id() or request_id),
                    "user_id": resolved_user_id,
                    "device": _device_from_headers(request),
                    # Prefer full path + query string so SA can see resource UUIDs / filters.
                    "endpoint": (request.get_full_path() or request.path or "")[:512],
                    "http_method": (request.method or "")[:16],
                    "request_payload": request_payload,
                    "response_payload": response_payload,
                    "status_code": status_code,
                    "duration_ms": max(duration_ms, 0),
                    "ip_address": _client_ip(request),
                    "created_at": timezone.now().isoformat(),
                    "debug_steps": debug_steps,
                }
                _enqueue_persist(payload)
            except Exception:
                logger.exception("ApiAuditMiddleware flush failed (ignored)")
            finally:
                clear_request_audit()
