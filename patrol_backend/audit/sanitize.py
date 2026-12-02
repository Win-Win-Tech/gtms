"""Sanitize / truncate request & response payloads for api_audit_logs."""

from __future__ import annotations

import re
from typing import Any

# Keys matched case-insensitively (substring or exact).
SENSITIVE_KEY_FRAGMENTS = (
    "password",
    "token",
    "access",
    "refresh",
    "authorization",
    "secret",
    "face",
    "face_image",
    "faceimage",
    "raw_image",
    "otp",
    "pin",
)

_BASE64ISH = re.compile(r"^[A-Za-z0-9+/=\s]{200,}$")


def _is_sensitive_key(key: str) -> bool:
    lower = (key or "").lower().replace("-", "_")
    return any(frag in lower for frag in SENSITIVE_KEY_FRAGMENTS)


def _looks_like_base64_blob(value: str) -> bool:
    if not isinstance(value, str) or len(value) < 200:
        return False
    # data URLs / long base64
    if value.startswith("data:") and ";base64," in value[:80]:
        return True
    sample = value[:5000]
    if not _BASE64ISH.match(sample):
        return False
    # Require base64 signals so long plain text is truncated, not redacted.
    compact = sample.replace(" ", "").replace("\n", "").replace("\r", "")
    return ("+" in compact) or ("/" in compact) or compact.endswith("=")


def sanitize_value(value: Any, *, max_str: int = 2000) -> Any:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, bytes):
        return {"_type": "bytes", "size": len(value)}
    if isinstance(value, str):
        if _looks_like_base64_blob(value):
            return {"_redacted": "base64_or_data_url", "length": len(value)}
        if len(value) > max_str:
            return value[:max_str] + f"…(+{len(value) - max_str} chars)"
        return value
    if isinstance(value, dict):
        return sanitize_mapping(value, max_str=max_str)
    if isinstance(value, (list, tuple)):
        # Cap list size to avoid huge arrays
        items = list(value)[:50]
        out = [sanitize_value(v, max_str=max_str) for v in items]
        if len(value) > 50:
            out.append({"_truncated": True, "total": len(value)})
        return out
    return str(value)[:max_str]


def sanitize_mapping(data: Any, *, max_str: int = 2000) -> Any:
    if not isinstance(data, dict):
        return sanitize_value(data, max_str=max_str)
    out = {}
    for key, val in data.items():
        key_s = str(key)
        if _is_sensitive_key(key_s):
            out[key_s] = "***REDACTED***"
        else:
            out[key_s] = sanitize_value(val, max_str=max_str)
    return out


def file_meta_from_upload(uploaded) -> dict:
    name = getattr(uploaded, "name", None) or "unknown"
    size = getattr(uploaded, "size", None)
    content_type = getattr(uploaded, "content_type", None)
    return {
        "filename": name,
        "size": size,
        "mime_type": content_type,
    }


def sanitize_request_payload(request, *, max_str: int = 2000) -> dict:
    """
    Build a sanitized snapshot of the incoming request.
    Multipart uploads store file metadata only (never binary).
    """
    payload: dict[str, Any] = {}
    try:
        content_type = (request.META.get("CONTENT_TYPE") or "").lower()
        if "multipart/form-data" in content_type:
            form = {}
            for key in getattr(request, "POST", {}) or {}:
                if _is_sensitive_key(key):
                    form[key] = "***REDACTED***"
                else:
                    form[key] = sanitize_value(request.POST.get(key), max_str=max_str)
            files = {}
            for key in getattr(request, "FILES", {}) or {}:
                uploaded = request.FILES.get(key)
                if hasattr(uploaded, "getlist"):
                    # MultiValueDict style — rare for FILES.get
                    files[key] = [file_meta_from_upload(f) for f in request.FILES.getlist(key)]
                elif uploaded is not None:
                    # May be multiple under same key
                    try:
                        files[key] = [file_meta_from_upload(f) for f in request.FILES.getlist(key)]
                    except Exception:
                        files[key] = file_meta_from_upload(uploaded)
            payload = {"form": form, "files": files, "content_type": "multipart/form-data"}
        else:
            body = {}
            # Prefer already-parsed DRF/Django data when present
            data = getattr(request, "data", None)
            if data is not None and not hasattr(data, "getlist"):
                try:
                    body = dict(data) if hasattr(data, "items") else {"_raw": sanitize_value(data, max_str=max_str)}
                except Exception:
                    body = {"_note": "unreadable_request_data"}
            elif getattr(request, "POST", None):
                body = {k: request.POST.get(k) for k in request.POST}
            else:
                raw = getattr(request, "body", b"") or b""
                if raw:
                    try:
                        text = raw.decode("utf-8", errors="replace")
                        import json

                        body = json.loads(text)
                    except Exception:
                        body = {"_raw_text": sanitize_value(raw.decode("utf-8", errors="replace"), max_str=max_str)}
            payload = sanitize_mapping(body, max_str=max_str) if isinstance(body, dict) else {
                "body": sanitize_value(body, max_str=max_str)
            }
        query = {}
        for key in getattr(request, "GET", {}) or {}:
            if _is_sensitive_key(key):
                query[key] = "***REDACTED***"
            else:
                query[key] = sanitize_value(request.GET.get(key), max_str=min(500, max_str))
        if query:
            payload = {"query": query, "body": payload} if payload else {"query": query}
    except Exception as exc:
        payload = {"_sanitize_error": str(exc)[:200]}
    return payload


def sanitize_response_payload(response, *, max_str: int = 2000) -> Any:
    """Best-effort sanitized response body for JSON APIs."""
    try:
        data = getattr(response, "data", None)
        if data is not None:
            return sanitize_value(data, max_str=max_str)
        content = getattr(response, "content", None)
        if content is None:
            return None
        if isinstance(content, bytes):
            if len(content) > max_str * 2:
                return {"_type": "bytes", "size": len(content)}
            try:
                import json

                return sanitize_value(json.loads(content.decode("utf-8")), max_str=max_str)
            except Exception:
                return {"_raw_text": sanitize_value(content.decode("utf-8", errors="replace"), max_str=max_str)}
        return sanitize_value(content, max_str=max_str)
    except Exception as exc:
        return {"_sanitize_error": str(exc)[:200]}
