"""Redact RTSP credentials from logs, errors, and API payloads."""

from __future__ import annotations

import re
from urllib.parse import urlsplit, urlunsplit

_RTSP_USERINFO = re.compile(r"(rtsps?://)([^/@\s]+)@", re.IGNORECASE)


def redact_text(value: str | None) -> str:
    if not value:
        return ""
    return _RTSP_USERINFO.sub(r"\1***:***@", str(value))


def public_rtsp_label(rtsp_url: str) -> str:
    """Host/path only. Never include username or password."""
    parts = urlsplit(rtsp_url)
    host = parts.hostname or ""
    port = f":{parts.port}" if parts.port else ""
    return urlunsplit((parts.scheme, f"{host}{port}", parts.path, parts.query, ""))
