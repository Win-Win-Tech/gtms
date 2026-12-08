"""Browser / client timezone helpers for Approach-1 audit read APIs."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.utils import timezone as dj_tz


def resolve_client_timezone(request=None, params=None, header_name: str = "X-Timezone"):
    """
    Resolve IANA timezone from query param `timezone` or request header (default X-Timezone).
    Falls back to UTC when missing/invalid.
    """
    raw = ""
    if params is not None:
        raw = (params.get("timezone") or "").strip()
    if not raw and request is not None:
        meta_key = "HTTP_" + header_name.upper().replace("-", "_")
        raw = (request.META.get(meta_key) or request.headers.get(header_name) or "").strip()
    if not raw:
        return ZoneInfo("UTC"), "UTC"
    try:
        return ZoneInfo(raw), raw
    except (ZoneInfoNotFoundError, ValueError, TypeError, KeyError):
        return ZoneInfo("UTC"), "UTC"


def to_client_iso(dt, tz: ZoneInfo | None) -> str | None:
    """Convert a datetime to ISO-8601 in the client timezone (with offset)."""
    if dt is None:
        return None
    if not isinstance(dt, datetime):
        return str(dt)
    if dj_tz.is_naive(dt):
        dt = dj_tz.make_aware(dt, dj_tz.utc)
    target = tz or ZoneInfo("UTC")
    return dt.astimezone(target).isoformat()


def make_aware_in_tz(dt: datetime, tz: ZoneInfo) -> datetime:
    if dj_tz.is_naive(dt):
        return dt.replace(tzinfo=tz)
    return dt.astimezone(tz)
