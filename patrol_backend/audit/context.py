"""Request-scoped audit context (contextvars) + audit_print buffer helper."""

from __future__ import annotations

import inspect
import logging
import threading
from contextvars import ContextVar
from typing import Any
from uuid import UUID

from django.utils import timezone

logger = logging.getLogger(__name__)

_request_id: ContextVar[UUID | None] = ContextVar("audit_request_id", default=None)
_debug_buffer: ContextVar[list | None] = ContextVar("audit_debug_buffer", default=None)
_step_counter: ContextVar[int] = ContextVar("audit_step_counter", default=0)
_flush_meta: ContextVar[dict | None] = ContextVar("audit_flush_meta", default=None)

# Thread-local fallback if contextvars somehow cleared mid-request (rare).
_tls = threading.local()


def start_request_audit(request_id: UUID) -> None:
    _request_id.set(request_id)
    _debug_buffer.set([])
    _step_counter.set(0)
    _flush_meta.set({})
    _tls.request_id = request_id


def get_request_id() -> UUID | None:
    rid = _request_id.get()
    if rid is not None:
        return rid
    return getattr(_tls, "request_id", None)


def get_debug_buffer() -> list:
    buf = _debug_buffer.get()
    if buf is None:
        buf = []
        _debug_buffer.set(buf)
    return buf


def set_flush_meta(**kwargs) -> None:
    meta = _flush_meta.get()
    if meta is None:
        meta = {}
        _flush_meta.set(meta)
    meta.update(kwargs)


def get_flush_meta() -> dict:
    return dict(_flush_meta.get() or {})


def clear_request_audit() -> None:
    _request_id.set(None)
    _debug_buffer.set(None)
    _step_counter.set(0)
    _flush_meta.set(None)
    if hasattr(_tls, "request_id"):
        delattr(_tls, "request_id")


def audit_print(message: str, level: str = "INFO", context: dict | None = None) -> None:
    """
    Append an in-memory execution debug step for the active request.
    created_at is stamped now (not at Celery flush time).
    Safe no-op when audit context is inactive.
    """
    try:
        rid = get_request_id()
        if rid is None:
            return
        level_u = (level or "INFO").upper()
        if level_u not in ("DEBUG", "INFO", "WARN", "ERROR"):
            level_u = "INFO"

        frame = inspect.currentframe()
        caller = frame.f_back if frame else None
        module_name = ""
        function_name = ""
        if caller:
            module_name = caller.f_globals.get("__name__", "") or ""
            function_name = caller.f_code.co_name or ""

        step = _step_counter.get() + 1
        _step_counter.set(step)

        entry = {
            "request_id": str(rid),
            "step_order": step,
            "module_name": module_name[:255],
            "function_name": function_name[:255],
            "log_level": level_u,
            "message": str(message)[:8000],
            "context_data": context if isinstance(context, dict) else None,
            "created_at": timezone.now().isoformat(),
        }
        get_debug_buffer().append(entry)
    except Exception:
        logger.exception("audit_print failed (ignored)")
