"""
Auth login session ledger helpers (Option B).

All writes are gated by AUTH_SESSION_LOGGING_ENABLED and fail-open:
login/logout must never break because of session DB errors.
"""

from __future__ import annotations

import logging
from typing import Any

from django.conf import settings
from django.utils import timezone

from .models import AuthLoginSession

logger = logging.getLogger(__name__)

END_REASON_ALIASES = {
    "manual": AuthLoginSession.END_MANUAL_LOGOUT,
    "manual_logout": AuthLoginSession.END_MANUAL_LOGOUT,
    "token_expire": AuthLoginSession.END_TOKEN_EXPIRE,
    "token_expired": AuthLoginSession.END_TOKEN_EXPIRE,
    "expire": AuthLoginSession.END_TOKEN_EXPIRE,
    "client_teardown": AuthLoginSession.END_CLIENT_TEARDOWN,
    "teardown": AuthLoginSession.END_CLIENT_TEARDOWN,
    "superseded": AuthLoginSession.END_SUPERSEDED,
    "expired_unclosed": AuthLoginSession.END_EXPIRED_UNCLOSED,
    "unknown": AuthLoginSession.END_UNKNOWN,
}

VALID_END_REASONS = {c[0] for c in AuthLoginSession.END_REASON_CHOICES}


def session_logging_enabled() -> bool:
    return bool(getattr(settings, "AUTH_SESSION_LOGGING_ENABLED", False))


def _header(request, name: str) -> str:
    meta_key = "HTTP_" + name.upper().replace("-", "_")
    return (request.META.get(meta_key) or "").strip()


def client_ip(request) -> str | None:
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    if forwarded:
        return forwarded.split(",")[0].strip()[:45] or None
    addr = request.META.get("REMOTE_ADDR")
    return (addr or None) and str(addr)[:45]


def refresh_jti_from_token(refresh) -> str:
    """Extract jti from a simplejwt RefreshToken (never store the raw token)."""
    if refresh is None:
        return ""
    try:
        jti = refresh.get("jti")
    except Exception:
        jti = None
    if jti is None:
        try:
            jti = (getattr(refresh, "payload", None) or {}).get("jti")
        except Exception:
            jti = None
    return str(jti or "").strip()[:64]


def normalize_end_reason(raw: Any, *, default: str = AuthLoginSession.END_UNKNOWN) -> str:
    if raw is None:
        return default
    key = str(raw).strip().lower().replace("-", "_").replace(" ", "_")
    if not key:
        return default
    if key in VALID_END_REASONS:
        return key
    return END_REASON_ALIASES.get(key, default)


def _lookup_user_device(user, device_id: str, app_version: str = ""):
    if not user or not device_id:
        return None
    try:
        from audit.models import UserDevice

        qs = UserDevice.objects.filter(user=user, device_id=device_id)
        if app_version:
            match = qs.filter(app_version=app_version).order_by("-last_seen_at").first()
            if match is not None:
                return match
        return qs.order_by("-last_seen_at").first()
    except Exception:
        return None


def open_login_session(*, request, user, refresh) -> AuthLoginSession | None:
    """
    Create an open auth_sessions row after successful login.
    Optionally closes a prior open session for the same user+device_id as superseded.
    Fail-open: returns None on any error / when flag is off.
    """
    if not session_logging_enabled() or user is None:
        return None
    try:
        now = timezone.now()
        device_id = _header(request, "X-Device-ID")[:255]
        client_type = _header(request, "X-Client-Type")[:16]
        platform = _header(request, "X-Platform")[:32]
        app_version = _header(request, "X-App-Version")[:64]
        jti = refresh_jti_from_token(refresh)
        ip = client_ip(request)
        user_device = _lookup_user_device(user, device_id, app_version)

        if device_id:
            try:
                open_qs = AuthLoginSession.objects.filter(
                    user=user,
                    device_id=device_id,
                    logged_out_at__isnull=True,
                )
                if open_qs.exists():
                    open_qs.update(
                        logged_out_at=now,
                        end_reason=AuthLoginSession.END_SUPERSEDED,
                        updated_at=now,
                    )
            except Exception as close_err:
                logger.warning(
                    "auth session supersede failed (fail-open): %s",
                    close_err,
                    exc_info=True,
                )

        return AuthLoginSession.objects.create(
            user=user,
            employee_code=(getattr(user, "employee_code", None) or "")[:64],
            email=(getattr(user, "email", None) or "")[:255],
            name=(getattr(user, "name", None) or "")[:255],
            role=(getattr(user, "role", None) or "")[:32],
            logged_in_at=now,
            logged_out_at=None,
            end_reason="",
            client_type=client_type,
            device_id=device_id,
            platform=platform,
            app_version=app_version,
            ip_address=ip,
            user_device=user_device,
            refresh_jti=jti,
        )
    except Exception as exc:
        logger.warning(
            "auth session open failed (fail-open): %s",
            exc,
            exc_info=True,
        )
        return None


def close_login_session(
    *,
    request,
    user,
    refresh=None,
    end_reason: str = AuthLoginSession.END_UNKNOWN,
) -> AuthLoginSession | None:
    """
    Close a matching open session on logout.

    Match order: refresh_jti → user+device_id → user+client_type → latest open for user.
    Fail-open: returns None on any error / when flag is off.
    """
    if not session_logging_enabled() or user is None:
        return None
    try:
        now = timezone.now()
        reason = normalize_end_reason(end_reason)
        jti = refresh_jti_from_token(refresh)
        device_id = _header(request, "X-Device-ID")[:255]
        client_type = _header(request, "X-Client-Type")[:16]

        session = None
        if jti:
            session = (
                AuthLoginSession.objects.filter(
                    refresh_jti=jti,
                    logged_out_at__isnull=True,
                )
                .order_by("-logged_in_at")
                .first()
            )
        if session is None and device_id:
            session = (
                AuthLoginSession.objects.filter(
                    user=user,
                    device_id=device_id,
                    logged_out_at__isnull=True,
                )
                .order_by("-logged_in_at")
                .first()
            )
        if session is None and client_type:
            session = (
                AuthLoginSession.objects.filter(
                    user=user,
                    client_type=client_type,
                    logged_out_at__isnull=True,
                )
                .order_by("-logged_in_at")
                .first()
            )
        if session is None:
            session = (
                AuthLoginSession.objects.filter(
                    user=user,
                    logged_out_at__isnull=True,
                )
                .order_by("-logged_in_at")
                .first()
            )

        if session is None:
            return None

        session.logged_out_at = now
        session.end_reason = reason
        session.save(update_fields=["logged_out_at", "end_reason", "updated_at"])
        return session
    except Exception as exc:
        logger.warning(
            "auth session close failed (fail-open): %s",
            exc,
            exc_info=True,
        )
        return None
