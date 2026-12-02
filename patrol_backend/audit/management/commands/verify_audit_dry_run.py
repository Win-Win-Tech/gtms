# Dry-run only — never writes to DB.
"""
Verify Phases 1–19 API audit plumbing in-memory with mocks.

Run:
  python manage.py verify_audit_dry_run

Does NOT call real Celery, ORM creates, migrate, or persist_audit_batch.
"""

from __future__ import annotations

import json
import sys
import time
import uuid
from typing import Callable
from unittest.mock import MagicMock, patch

from django.conf import settings
from django.core.management.base import BaseCommand
from django.http import JsonResponse
from django.test import RequestFactory, override_settings


class Command(BaseCommand):
    help = (
        "Dry-run verification of API audit plumbing (sanitize, context buffer, "
        "middleware). Never writes to the database."
    )

    def handle(self, *args, **options):
        results: list[tuple[str, bool, str]] = []

        def check(name: str, fn: Callable[[], None]) -> None:
            try:
                fn()
                results.append((name, True, "ok"))
                self.stdout.write(self.style.SUCCESS(f"PASS  {name}"))
            except AssertionError as exc:
                results.append((name, False, str(exc)))
                self.stdout.write(self.style.ERROR(f"FAIL  {name}: {exc}"))
            except Exception as exc:  # noqa: BLE001 — surface unexpected errors as FAIL
                results.append((name, False, f"{type(exc).__name__}: {exc}"))
                self.stdout.write(self.style.ERROR(f"FAIL  {name}: {type(exc).__name__}: {exc}"))

        check("1_settings_flag", self._check_settings_flag)
        check("2_sanitize_mapping", self._check_sanitize)
        check("3_context_buffer", self._check_context_buffer)
        check("4_middleware_disabled", self._check_middleware_disabled)
        check("5_middleware_enabled_mocked", self._check_middleware_enabled)
        check("6_loginview_audit_print_symbols", self._check_loginview_symbols)
        check("7_dashboard_punch_audit_print_symbols", self._check_dashboard_punch_symbols)
        check("8_support_ticket_audit_print_symbols", self._check_support_ticket_symbols)
        check("9_scheduler_audit_print_symbols", self._check_scheduler_symbols)
        check("10_checkin_audit_print_symbols", self._check_checkin_symbols)
        check("11_tourlog_audit_print_symbols", self._check_tourlog_symbols)
        check("12_visitor_audit_print_symbols", self._check_visitor_symbols)
        check("13_incident_audit_print_symbols", self._check_incident_symbols)
        check("14_rollcall_audit_print_symbols", self._check_rollcall_symbols)
        check("15_payslip_audit_print_symbols", self._check_payslip_symbols)
        check("16_reports_audit_print_symbols", self._check_reports_symbols)
        check("17_livetracking_audit_print_symbols", self._check_livetracking_symbols)
        check("18_notifications_audit_print_symbols", self._check_notifications_symbols)
        check("19_enable_prep_guards", self._check_enable_prep_guards)

        passed = sum(1 for _, ok, _ in results if ok)
        failed = len(results) - passed
        self.stdout.write("")
        self.stdout.write("=" * 60)
        self.stdout.write(
            f"SUMMARY: {passed} PASS, {failed} FAIL "
            f"(AUDIT_API_LOGGING_ENABLED file/env value printed in check 1)"
        )
        for name, ok, detail in results:
            mark = "PASS" if ok else "FAIL"
            line = f"  [{mark}] {name}" if ok else f"  [{mark}] {name} — {detail}"
            self.stdout.write(line)
        self.stdout.write("=" * 60)

        if failed:
            self.stderr.write(self.style.ERROR("verify_audit_dry_run: FAILED (no DB writes performed)"))
            sys.exit(1)

        self.stdout.write(
            self.style.SUCCESS("verify_audit_dry_run: ALL CHECKS PASSED (no DB writes performed)")
        )

    def _check_settings_flag(self) -> None:
        enabled = getattr(settings, "AUDIT_API_LOGGING_ENABLED", None)
        self.stdout.write(f"  AUDIT_API_LOGGING_ENABLED = {enabled!r}")
        if enabled is None:
            raise AssertionError("AUDIT_API_LOGGING_ENABLED missing from settings")
        # Phase 19 prep: flag must stay off until operator enables after migrate.
        if enabled is not False:
            raise AssertionError(
                "AUDIT_API_LOGGING_ENABLED must be False for dry-run enable prep "
                f"(got {enabled!r}); unset env AUDIT_API_LOGGING_ENABLED if set"
            )
        skip = getattr(settings, "AUDIT_SKIP_PATH_PREFIXES", None) or ()
        for required in ("/static/", "/media/", "/admin/jsi18n/", "/favicon.ico"):
            assert required in skip, f"missing skip prefix {required}: {skip}"
        max_chars = getattr(settings, "AUDIT_MAX_PAYLOAD_CHARS", None)
        assert isinstance(max_chars, int) and max_chars > 0, max_chars
        self.stdout.write(f"  AUDIT_MAX_PAYLOAD_CHARS = {max_chars!r}")
        self.stdout.write(f"  AUDIT_SKIP_PATH_PREFIXES = {skip!r}")

    def _check_sanitize(self) -> None:
        from audit.sanitize import sanitize_mapping

        data = {
            "email": "user@example.com",
            "password": "super-secret",
            "access_token": "tok-abc",
            "nested": {"refresh_token": "r1", "ok": True},
        }
        out = sanitize_mapping(data)
        assert out["email"] == "user@example.com", out
        assert out["password"] == "***REDACTED***", out
        assert out["access_token"] == "***REDACTED***", out
        assert out["nested"]["refresh_token"] == "***REDACTED***", out
        assert out["nested"]["ok"] is True, out

    def _check_context_buffer(self) -> None:
        from audit.context import (
            audit_print,
            clear_request_audit,
            get_debug_buffer,
            get_request_id,
            start_request_audit,
        )

        rid = uuid.uuid4()
        start_request_audit(rid)
        try:
            audit_print("dry-run step-a", level="INFO")
            time.sleep(0.002)
            audit_print("dry-run step-b", level="WARN", context={"k": 1})
            time.sleep(0.002)
            audit_print("dry-run step-c", level="DEBUG")
            buf = get_debug_buffer()
            assert len(buf) == 3, f"expected 3 steps, got {len(buf)}"
            assert [s["step_order"] for s in buf] == [1, 2, 3], buf
            assert buf[0]["message"] == "dry-run step-a"
            assert buf[1]["log_level"] == "WARN"
            assert buf[2]["log_level"] == "DEBUG"
            assert buf[0]["created_at"] != buf[1]["created_at"] or buf[1]["created_at"] != buf[2]["created_at"]
            assert get_request_id() == rid
        finally:
            clear_request_audit()

        assert get_request_id() is None
        assert get_debug_buffer() == []  # cleared → fresh empty list

    def _check_middleware_disabled(self) -> None:
        from audit.middleware import ApiAuditMiddleware

        factory = RequestFactory()
        req = factory.get("/api/dry-run/ping/")
        called = {"n": 0}

        def get_response(_request):
            called["n"] += 1
            return JsonResponse({"ok": True})

        with override_settings(AUDIT_API_LOGGING_ENABLED=False):
            with patch("audit.tasks.persist_audit_batch.delay") as mock_delay:
                mw = ApiAuditMiddleware(get_response)
                resp = mw(req)

        assert resp.status_code == 200, resp.status_code
        assert called["n"] == 1
        assert "X-Request-ID" not in resp, dict(resp.items())
        mock_delay.assert_not_called()

    def _check_middleware_enabled(self) -> None:
        from audit.context import audit_print
        from audit.middleware import ApiAuditMiddleware

        factory = RequestFactory()
        body = {"email": "dryrun@example.com", "password": "never-persist-me"}
        req = factory.post(
            "/auth/login/",
            data=json.dumps(body),
            content_type="application/json",
        )

        def get_response(request):
            # Simulate view instrumentation while request audit context is active.
            audit_print(
                "login attempt received",
                level="INFO",
                context={"email": body["email"]},
            )
            audit_print("dry-run view step", level="INFO")
            return JsonResponse({"status": "error", "message": "dry-run only"}, status=401)

        mock_delay = MagicMock()
        with override_settings(AUDIT_API_LOGGING_ENABLED=True):
            with patch("audit.tasks.persist_audit_batch.delay", mock_delay):
                mw = ApiAuditMiddleware(get_response)
                resp = mw(req)

        assert resp.status_code == 401, resp.status_code
        assert "X-Request-ID" in resp, dict(resp.items())
        assert resp["X-Request-ID"], "empty X-Request-ID"

        assert mock_delay.call_count == 1, f"delay called {mock_delay.call_count} times"
        (payload,), _kwargs = mock_delay.call_args
        assert isinstance(payload, dict), type(payload)

        # Password must be redacted in sanitized request payload.
        req_payload = payload.get("request_payload") or {}
        payload_s = json.dumps(req_payload)
        assert "never-persist-me" not in payload_s, req_payload
        assert "***REDACTED***" in payload_s or "password" in payload_s.lower(), req_payload

        steps = payload.get("debug_steps") or []
        assert len(steps) >= 2, steps
        messages = [s.get("message") for s in steps]
        assert "login attempt received" in messages, messages
        assert "dry-run view step" in messages, messages
        assert payload.get("endpoint") == "/auth/login/"
        assert payload.get("http_method") == "POST"
        assert payload.get("status_code") == 401

    def _check_loginview_symbols(self) -> None:
        """Import LoginView and simulate its audit_print messages — no User.objects."""
        from audit.context import audit_print, clear_request_audit, get_debug_buffer, start_request_audit
        from authapp.views import LoginView

        assert LoginView is not None
        assert callable(audit_print)

        # Tiny unit simulation of login audit_print messages (in-memory only).
        rid = uuid.uuid4()
        start_request_audit(rid)
        try:
            email = "dryrun-login@example.com"
            audit_print("login attempt received", level="INFO", context={"email": email})
            audit_print(
                "login failed: invalid credentials",
                level="WARN",
                context={"email": email},
            )
            buf = get_debug_buffer()
            assert len(buf) == 2, buf
            assert buf[0]["message"] == "login attempt received"
            assert buf[1]["log_level"] == "WARN"
        finally:
            clear_request_audit()

    def _check_dashboard_punch_symbols(self) -> None:
        """Import punch views and simulate checkin/checkout audit_print — no ORM writes."""
        from audit.context import audit_print, clear_request_audit, get_debug_buffer, start_request_audit
        from dashboard import views_v5 as dash_v5

        viewset = dash_v5.AttendanceCheckinViewSetV5
        assert callable(getattr(viewset, "checkin_v5", None))
        assert callable(getattr(viewset, "checkout_v5", None))
        assert callable(getattr(viewset, "checkin_v6", None))
        assert callable(getattr(viewset, "checkout_v6", None))
        assert callable(dash_v5._apply_v6_liveness_and_face)
        assert callable(audit_print)

        rid = uuid.uuid4()
        start_request_audit(rid)
        try:
            uid = "00000000-0000-0000-0000-000000000001"
            audit_print(
                "checkin attempt received",
                level="INFO",
                context={
                    "user_id": uid,
                    "punch": "checkin",
                    "site_id": "site-1",
                    "require_liveness": True,
                },
            )
            audit_print(
                "punch face/liveness rejected",
                level="WARN",
                context={
                    "user_id": uid,
                    "location_id": "loc-1",
                    "require_liveness": True,
                    "error": "Liveness check failed: possible photo or video spoof",
                },
            )
            audit_print(
                "checkout attempt received",
                level="INFO",
                context={
                    "user_id": uid,
                    "punch": "checkout",
                    "site_id": "site-1",
                    "require_liveness": False,
                },
            )
            audit_print(
                "checkout success",
                level="INFO",
                context={
                    "user_id": uid,
                    "punch": "checkout",
                    "location_id": "loc-1",
                    "site_id": "site-1",
                    "require_liveness": False,
                },
            )
            buf = get_debug_buffer()
            assert len(buf) == 4, buf
            messages = [s["message"] for s in buf]
            assert "checkin attempt received" in messages, messages
            assert "punch face/liveness rejected" in messages, messages
            assert "checkout attempt received" in messages, messages
            assert "checkout success" in messages, messages
            assert buf[1]["log_level"] == "WARN"
            # Ensure we never staged image/base64-like keys in context.
            for step in buf:
                ctx = step.get("context") or {}
                assert "image" not in ctx
                assert "base64" not in ctx
                assert "password" not in ctx
                assert "token" not in ctx
        finally:
            clear_request_audit()

    def _check_support_ticket_symbols(self) -> None:
        """Import support workflow symbols and simulate sparse ticket audit_print — no ORM."""
        from audit.context import audit_print, clear_request_audit, get_debug_buffer, start_request_audit
        from support import services as support_services
        from support import views as support_views

        for name in (
            "create_ticket",
            "pickup_ticket",
            "assign_ticket",
            "resolve_ticket",
            "refer_back_ticket",
            "close_ticket",
            "reopen_ticket",
            "_ticket_audit_context",
            "_audit_ticket_attempt",
            "_audit_ticket_success",
            "_audit_ticket_failed",
        ):
            assert callable(getattr(support_services, name, None)), name

        assert callable(getattr(support_views, "TicketActionsView", None))
        assert callable(getattr(support_views, "_create_ticket_from_request", None))
        assert callable(audit_print)

        rid = uuid.uuid4()
        start_request_audit(rid)
        try:
            uid = "00000000-0000-0000-0000-000000000002"
            tid = "00000000-0000-0000-0000-0000000000aa"
            actor = type("Actor", (), {"id": uid})()

            support_services._audit_ticket_attempt("create", actor=actor)
            support_services._audit_ticket_success(
                "create",
                actor=actor,
                ticket=type("T", (), {"id": tid, "status": "OPEN"})(),
            )
            support_services._audit_ticket_attempt(
                "pickup", actor=actor, ticket_id=tid
            )
            support_services._audit_ticket_failed(
                "pickup", actor=actor, ticket_id=tid, status="OPEN"
            )
            support_services._audit_ticket_attempt(
                "close", actor=actor, ticket_id=tid, status="RESOLVED"
            )
            support_services._audit_ticket_success(
                "close",
                actor=actor,
                ticket=type("T", (), {"id": tid, "status": "CLOSED"})(),
            )

            buf = get_debug_buffer()
            assert len(buf) == 6, buf
            messages = [s["message"] for s in buf]
            assert "ticket create attempt" in messages, messages
            assert "ticket create success" in messages, messages
            assert "ticket pickup attempt" in messages, messages
            assert "ticket pickup failed" in messages, messages
            assert "ticket close attempt" in messages, messages
            assert "ticket close success" in messages, messages
            assert buf[3]["log_level"] == "WARN"
            for step in buf:
                ctx = step.get("context_data") or {}
                assert set(ctx.keys()) <= {
                    "ticket_id",
                    "status",
                    "action",
                    "user_id",
                }, ctx
                assert ctx.get("action") in (
                    "create",
                    "pickup",
                    "assign",
                    "resolve",
                    "refer_back",
                    "close",
                    "reopen",
                ), ctx
                assert "password" not in ctx
                assert "token" not in ctx
                assert "image" not in ctx
                assert "base64" not in ctx
                assert "subject" not in ctx
                assert "description" not in ctx
        finally:
            clear_request_audit()

    def _check_scheduler_symbols(self) -> None:
        """Import scheduler org/site/shift helpers + simulate sparse audit_print — no ORM."""
        from audit.context import clear_request_audit, get_debug_buffer, start_request_audit
        from authapp.views import UserCreateView, UserUpdateView
        from scheduler import audit_helpers
        from scheduler.views import LocationViewSet, ShiftViewSet

        for name in (
            "scheduler_audit_context",
            "audit_scheduler_attempt",
            "audit_scheduler_success",
            "audit_scheduler_failed",
        ):
            assert callable(getattr(audit_helpers, name, None)), name

        assert callable(getattr(LocationViewSet, "create", None))
        assert callable(getattr(LocationViewSet, "update", None))
        assert callable(getattr(LocationViewSet, "sites", None))
        assert callable(getattr(LocationViewSet, "site_detail", None))
        assert callable(getattr(ShiftViewSet, "create", None))
        assert callable(getattr(ShiftViewSet, "update", None))
        assert callable(getattr(UserCreateView, "create", None))
        assert callable(getattr(UserUpdateView, "update", None))

        rid = uuid.uuid4()
        start_request_audit(rid)
        try:
            actor = type("Actor", (), {"id": "00000000-0000-0000-0000-000000000009"})()
            org_id = "00000000-0000-0000-0000-0000000000aa"
            site_id = "00000000-0000-0000-0000-0000000000bb"
            shift_id = "00000000-0000-0000-0000-0000000000cc"
            target_user_id = "00000000-0000-0000-0000-0000000000dd"

            audit_helpers.audit_scheduler_attempt("org", "create", actor=actor)
            audit_helpers.audit_scheduler_success(
                "org", "create", actor=actor, org_id=org_id
            )
            audit_helpers.audit_scheduler_attempt(
                "site", "create", actor=actor, org_id=org_id
            )
            audit_helpers.audit_scheduler_failed(
                "site", "update", actor=actor, org_id=org_id, site_id=site_id
            )
            audit_helpers.audit_scheduler_attempt(
                "shift", "create", actor=actor, org_id=org_id
            )
            audit_helpers.audit_scheduler_success(
                "shift",
                "create",
                actor=actor,
                org_id=org_id,
                shift_id=shift_id,
            )
            audit_helpers.audit_scheduler_attempt(
                "user", "create", actor=actor, org_id=org_id
            )
            audit_helpers.audit_scheduler_success(
                "user",
                "create",
                actor=actor,
                org_id=org_id,
                target_user_id=target_user_id,
            )
            audit_helpers.audit_scheduler_attempt(
                "user",
                "update",
                actor=actor,
                org_id=org_id,
                target_user_id=target_user_id,
            )
            audit_helpers.audit_scheduler_failed(
                "user",
                "update",
                actor=actor,
                org_id=org_id,
                target_user_id=target_user_id,
            )

            buf = get_debug_buffer()
            assert len(buf) == 10, buf
            messages = [s["message"] for s in buf]
            assert "org create attempt" in messages, messages
            assert "org create success" in messages, messages
            assert "site create attempt" in messages, messages
            assert "site update failed" in messages, messages
            assert "shift create attempt" in messages, messages
            assert "shift create success" in messages, messages
            assert "user create attempt" in messages, messages
            assert "user create success" in messages, messages
            assert "user update attempt" in messages, messages
            assert "user update failed" in messages, messages
            assert buf[3]["log_level"] == "WARN"
            assert buf[9]["log_level"] == "WARN"
            for step in buf:
                ctx = step.get("context_data") or {}
                assert set(ctx.keys()) <= {
                    "entity",
                    "action",
                    "user_id",
                    "org_id",
                    "site_id",
                    "shift_id",
                    "target_user_id",
                }, ctx
                assert ctx.get("entity") in ("org", "site", "shift", "user"), ctx
                assert ctx.get("action") in ("create", "update"), ctx
                assert "password" not in ctx
                assert "token" not in ctx
                assert "access" not in ctx
                assert "refresh" not in ctx
                assert "secret" not in ctx
        finally:
            clear_request_audit()

    def _check_checkin_symbols(self) -> None:
        """Import checkin scan symbols + simulate sparse audit_print — no ORM."""
        from audit.context import clear_request_audit, get_debug_buffer, start_request_audit
        from checkin import audit_helpers
        from checkin.views import CheckInViewSet

        for name in (
            "checkin_audit_context",
            "scan_ids_from_request",
            "audit_checkin_attempt",
            "audit_checkin_success",
            "audit_checkin_failed",
        ):
            assert callable(getattr(audit_helpers, name, None)), name

        for name in (
            "create",
            "scan_v2",
            "submit_checklist_v2",
            "scan_unscheduled",
            "unscheduled_scanned",
        ):
            assert callable(getattr(CheckInViewSet, name, None)), name

        rid = uuid.uuid4()
        start_request_audit(rid)
        try:
            actor = type("Actor", (), {"id": "00000000-0000-0000-0000-000000000010"})()
            assignment_id = "00000000-0000-0000-0000-0000000000aa"
            checkpoint_id = "00000000-0000-0000-0000-0000000000bb"
            site_id = "00000000-0000-0000-0000-0000000000cc"
            shift_id = "00000000-0000-0000-0000-0000000000dd"

            ids = audit_helpers.scan_ids_from_request(
                {
                    "guard": actor.id,
                    "assign_id": assignment_id,
                    "checkpoint": checkpoint_id,
                    "shift": shift_id,
                    "data": "LARGE-QR-PAYLOAD-MUST-NOT-APPEAR",
                },
                actor=actor,
            )
            assert "data" not in ids
            assert ids["checkpoint_id"] == checkpoint_id

            audit_helpers.audit_checkin_attempt("scan", actor=actor, **ids, site_id=site_id)
            audit_helpers.audit_checkin_success("scan", actor=actor, **ids, site_id=site_id)
            audit_helpers.audit_checkin_attempt(
                "scan_v2", actor=actor, **ids, site_id=site_id
            )
            audit_helpers.audit_checkin_failed(
                "scan_v2",
                actor=actor,
                reason="qr mismatch",
                **ids,
                site_id=site_id,
            )
            audit_helpers.audit_checkin_attempt(
                "submit_checklist", actor=actor, **ids, site_id=site_id
            )
            audit_helpers.audit_checkin_success(
                "submit_checklist", actor=actor, **ids, site_id=site_id
            )
            audit_helpers.audit_checkin_attempt(
                "scan_unscheduled",
                actor=actor,
                user_id=actor.id,
                assignment_id=assignment_id,
                shift_id=shift_id,
                site_id=site_id,
            )
            audit_helpers.audit_checkin_failed(
                "scan_unscheduled",
                actor=actor,
                reason="outside shift window",
                user_id=actor.id,
                assignment_id=assignment_id,
                shift_id=shift_id,
                site_id=site_id,
            )
            audit_helpers.audit_checkin_attempt(
                "unscheduled_scanned",
                actor=actor,
                assignment_id=assignment_id,
            )
            audit_helpers.audit_checkin_success(
                "unscheduled_scanned",
                actor=actor,
                assignment_id=assignment_id,
                shift_id=shift_id,
                site_id=site_id,
            )

            buf = get_debug_buffer()
            assert len(buf) == 10, buf
            messages = [s["message"] for s in buf]
            assert "scan attempt" in messages, messages
            assert "scan success" in messages, messages
            assert "scan_v2 attempt" in messages, messages
            assert "scan_v2 failed: qr mismatch" in messages, messages
            assert "submit_checklist attempt" in messages, messages
            assert "submit_checklist success" in messages, messages
            assert "scan_unscheduled attempt" in messages, messages
            assert "scan_unscheduled failed: outside shift window" in messages, messages
            assert "unscheduled_scanned attempt" in messages, messages
            assert "unscheduled_scanned success" in messages, messages
            assert buf[3]["log_level"] == "WARN"
            assert buf[7]["log_level"] == "WARN"
            for step in buf:
                ctx = step.get("context_data") or {}
                assert set(ctx.keys()) <= {
                    "action",
                    "user_id",
                    "assignment_id",
                    "checkpoint_id",
                    "site_id",
                    "shift_id",
                }, ctx
                assert ctx.get("action") in (
                    "scan",
                    "scan_v2",
                    "submit_checklist",
                    "scan_unscheduled",
                    "unscheduled_scanned",
                ), ctx
                blob = json.dumps(ctx)
                assert "LARGE-QR-PAYLOAD-MUST-NOT-APPEAR" not in blob
                assert "password" not in ctx
                assert "token" not in ctx
                assert "data" not in ctx
                assert "image" not in ctx
                assert "base64" not in ctx
        finally:
            clear_request_audit()

    def _check_tourlog_symbols(self) -> None:
        """Import tourlog helpers/viewsets + simulate sparse audit_print — no ORM."""
        from audit.context import clear_request_audit, get_debug_buffer, start_request_audit
        from tourlog import audit_helpers
        from tourlog.views import (
            IncidentReportViewSet,
            MissedCheckpointViewSet,
            TourLogViewSet,
        )

        for name in (
            "tourlog_audit_context",
            "ids_from_request_data",
            "audit_tourlog_attempt",
            "audit_tourlog_success",
            "audit_tourlog_failed",
        ):
            assert callable(getattr(audit_helpers, name, None)), name

        for viewset, method in (
            (TourLogViewSet, "create"),
            (TourLogViewSet, "update"),
            (MissedCheckpointViewSet, "create"),
            (MissedCheckpointViewSet, "update"),
            (IncidentReportViewSet, "create"),
            (IncidentReportViewSet, "update"),
        ):
            assert callable(getattr(viewset, method, None)), f"{viewset.__name__}.{method}"

        rid = uuid.uuid4()
        start_request_audit(rid)
        try:
            actor = type("Actor", (), {"id": "00000000-0000-0000-0000-000000000011"})()
            guard_id = "00000000-0000-0000-0000-0000000000aa"
            shift_id = "00000000-0000-0000-0000-0000000000bb"
            checkpoint_id = "00000000-0000-0000-0000-0000000000cc"
            tour_log_id = "00000000-0000-0000-0000-0000000000dd"
            missed_id = "00000000-0000-0000-0000-0000000000ee"
            incident_id = "00000000-0000-0000-0000-0000000000ff"

            ids = audit_helpers.ids_from_request_data(
                {
                    "guard": guard_id,
                    "shift": shift_id,
                    "checkpoint": checkpoint_id,
                    "notes": "SECRET-NOTES-MUST-NOT-APPEAR",
                    "photo": "LARGE-PHOTO-PAYLOAD-MUST-NOT-APPEAR",
                }
            )
            assert "notes" not in ids
            assert "photo" not in ids
            assert ids["guard_id"] == guard_id

            audit_helpers.audit_tourlog_attempt(
                "tour_log", "create", actor=actor, **ids
            )
            audit_helpers.audit_tourlog_success(
                "tour_log",
                "create",
                actor=actor,
                tour_log_id=tour_log_id,
                **ids,
            )
            audit_helpers.audit_tourlog_attempt(
                "tour_log",
                "update",
                actor=actor,
                tour_log_id=tour_log_id,
                **ids,
            )
            audit_helpers.audit_tourlog_failed(
                "tour_log",
                "update",
                actor=actor,
                tour_log_id=tour_log_id,
                **ids,
            )
            audit_helpers.audit_tourlog_attempt(
                "missed_checkpoint", "create", actor=actor, **ids
            )
            audit_helpers.audit_tourlog_success(
                "missed_checkpoint",
                "create",
                actor=actor,
                missed_checkpoint_id=missed_id,
                **ids,
            )
            audit_helpers.audit_tourlog_attempt(
                "incident_report", "create", actor=actor, **ids
            )
            audit_helpers.audit_tourlog_failed(
                "incident_report",
                "create",
                actor=actor,
                **ids,
            )
            audit_helpers.audit_tourlog_attempt(
                "incident_report",
                "update",
                actor=actor,
                incident_id=incident_id,
                **ids,
            )
            audit_helpers.audit_tourlog_success(
                "incident_report",
                "update",
                actor=actor,
                incident_id=incident_id,
                **ids,
            )

            buf = get_debug_buffer()
            assert len(buf) == 10, buf
            messages = [s["message"] for s in buf]
            assert "tour_log create attempt" in messages, messages
            assert "tour_log create success" in messages, messages
            assert "tour_log update attempt" in messages, messages
            assert "tour_log update failed" in messages, messages
            assert "missed_checkpoint create attempt" in messages, messages
            assert "missed_checkpoint create success" in messages, messages
            assert "incident_report create attempt" in messages, messages
            assert "incident_report create failed" in messages, messages
            assert "incident_report update attempt" in messages, messages
            assert "incident_report update success" in messages, messages
            assert buf[3]["log_level"] == "WARN"
            assert buf[7]["log_level"] == "WARN"
            for step in buf:
                ctx = step.get("context_data") or {}
                assert set(ctx.keys()) <= {
                    "entity",
                    "action",
                    "user_id",
                    "tour_log_id",
                    "missed_checkpoint_id",
                    "incident_id",
                    "guard_id",
                    "shift_id",
                    "checkpoint_id",
                }, ctx
                assert ctx.get("entity") in (
                    "tour_log",
                    "missed_checkpoint",
                    "incident_report",
                ), ctx
                assert ctx.get("action") in ("create", "update"), ctx
                blob = json.dumps(ctx)
                assert "SECRET-NOTES-MUST-NOT-APPEAR" not in blob
                assert "LARGE-PHOTO-PAYLOAD-MUST-NOT-APPEAR" not in blob
                assert "password" not in ctx
                assert "token" not in ctx
                assert "notes" not in ctx
                assert "photo" not in ctx
                assert "image" not in ctx
                assert "base64" not in ctx
        finally:
            clear_request_audit()

    def _check_visitor_symbols(self) -> None:
        """Import visitor helpers/views + simulate sparse audit_print — no ORM."""
        from audit.context import clear_request_audit, get_debug_buffer, start_request_audit
        from visitor import audit_helpers
        from visitor.views import (
            VisitorApproveView,
            VisitorCancelView,
            VisitorCheckInView,
            VisitorCheckOutView,
        )

        for name in (
            "visitor_audit_context",
            "ids_from_entry",
            "ids_from_request_data",
            "audit_visitor_attempt",
            "audit_visitor_success",
            "audit_visitor_failed",
        ):
            assert callable(getattr(audit_helpers, name, None)), name

        for view, method in (
            (VisitorCheckInView, "post"),
            (VisitorCheckOutView, "post"),
            (VisitorApproveView, "post"),
            (VisitorCancelView, "post"),
        ):
            assert callable(getattr(view, method, None)), f"{view.__name__}.{method}"

        rid = uuid.uuid4()
        start_request_audit(rid)
        try:
            actor = type("Actor", (), {"id": "00000000-0000-0000-0000-000000000012"})()
            entry_id = "00000000-0000-0000-0000-0000000000aa"
            site_id = "00000000-0000-0000-0000-0000000000bb"

            ids = audit_helpers.ids_from_request_data(
                {
                    "entry_id": entry_id,
                    "site_id": site_id,
                    "visitor_photo": "LARGE-PHOTO-PAYLOAD-MUST-NOT-APPEAR",
                    "id_proof": "ID-PHOTO-MUST-NOT-APPEAR",
                    "phone_otp": "OTP-SECRET-MUST-NOT-APPEAR",
                    "token": "TOKEN-MUST-NOT-APPEAR",
                },
                actor=actor,
            )
            assert "visitor_photo" not in ids
            assert "id_proof" not in ids
            assert "phone_otp" not in ids
            assert "token" not in ids
            assert ids["entry_id"] == entry_id
            assert ids["site_id"] == site_id

            fake_entry = type(
                "Entry",
                (),
                {
                    "id": entry_id,
                    "site_id": site_id,
                    "status": "pending_approval",
                    "visitor_photo": "MUST-NOT-APPEAR",
                    "qr_token": "QR-TOKEN-MUST-NOT-APPEAR",
                },
            )()
            entry_ids = audit_helpers.ids_from_entry(fake_entry, actor=actor)
            assert "visitor_photo" not in entry_ids
            assert "qr_token" not in entry_ids
            assert entry_ids["status"] == "pending_approval"

            audit_helpers.audit_visitor_attempt("entry", actor=actor, **ids)
            audit_helpers.audit_visitor_success(
                "entry",
                actor=actor,
                entry_id=entry_id,
                site_id=site_id,
                status="pending_approval",
            )
            audit_helpers.audit_visitor_attempt(
                "approve",
                actor=actor,
                entry_id=entry_id,
                site_id=site_id,
                status="pending_approval",
            )
            audit_helpers.audit_visitor_success(
                "approve",
                actor=actor,
                entry_id=entry_id,
                site_id=site_id,
                status="checked_in",
            )
            audit_helpers.audit_visitor_attempt(
                "reject",
                actor=actor,
                entry_id=entry_id,
                site_id=site_id,
                status="pending_approval",
            )
            audit_helpers.audit_visitor_failed(
                "reject",
                actor=actor,
                reason="bad status",
                entry_id=entry_id,
                site_id=site_id,
                status="checked_out",
            )
            audit_helpers.audit_visitor_attempt(
                "exit",
                actor=actor,
                entry_id=entry_id,
                site_id=site_id,
                status="checked_in",
            )
            audit_helpers.audit_visitor_success(
                "exit",
                actor=actor,
                entry_id=entry_id,
                site_id=site_id,
                status="checked_out",
            )

            buf = get_debug_buffer()
            assert len(buf) == 8, buf
            messages = [s["message"] for s in buf]
            assert "visitor entry attempt" in messages, messages
            assert "visitor entry success" in messages, messages
            assert "visitor approve attempt" in messages, messages
            assert "visitor approve success" in messages, messages
            assert "visitor reject attempt" in messages, messages
            assert "visitor reject failed: bad status" in messages, messages
            assert "visitor exit attempt" in messages, messages
            assert "visitor exit success" in messages, messages
            assert buf[5]["log_level"] == "WARN"
            for step in buf:
                ctx = step.get("context_data") or {}
                assert set(ctx.keys()) <= {
                    "action",
                    "user_id",
                    "entry_id",
                    "site_id",
                    "status",
                }, ctx
                assert ctx.get("action") in (
                    "entry",
                    "exit",
                    "approve",
                    "reject",
                ), ctx
                blob = json.dumps(ctx)
                assert "LARGE-PHOTO-PAYLOAD-MUST-NOT-APPEAR" not in blob
                assert "ID-PHOTO-MUST-NOT-APPEAR" not in blob
                assert "OTP-SECRET-MUST-NOT-APPEAR" not in blob
                assert "TOKEN-MUST-NOT-APPEAR" not in blob
                assert "QR-TOKEN-MUST-NOT-APPEAR" not in blob
                assert "password" not in ctx
                assert "token" not in ctx
                assert "photo" not in ctx
                assert "image" not in ctx
                assert "otp" not in ctx
                assert "base64" not in ctx
        finally:
            clear_request_audit()

    def _check_incident_symbols(self) -> None:
        """Import incident helpers/views + simulate sparse audit_print — no ORM."""
        from audit.context import clear_request_audit, get_debug_buffer, start_request_audit
        from incident import audit_helpers
        from incident.views import (
            IncidentAssignView,
            IncidentReportView,
            IncidentResolveView,
        )
        from incident.views_v5 import IncidentReportViewV5

        for name in (
            "incident_audit_context",
            "ids_from_incident",
            "ids_from_request_data",
            "audit_incident_attempt",
            "audit_incident_success",
            "audit_incident_failed",
        ):
            assert callable(getattr(audit_helpers, name, None)), name

        for view, method in (
            (IncidentReportView, "post"),
            (IncidentAssignView, "post"),
            (IncidentResolveView, "post"),
            (IncidentReportViewV5, "post"),
        ):
            assert callable(getattr(view, method, None)), f"{view.__name__}.{method}"

        rid = uuid.uuid4()
        start_request_audit(rid)
        try:
            actor = type("Actor", (), {"id": "00000000-0000-0000-0000-000000000013"})()
            incident_id = "42"
            site_id = "00000000-0000-0000-0000-0000000000cc"

            ids = audit_helpers.ids_from_request_data(
                {
                    "site_id": site_id,
                    "photo": "LARGE-PHOTO-PAYLOAD-MUST-NOT-APPEAR",
                    "video": "VIDEO-PAYLOAD-MUST-NOT-APPEAR",
                    "description_audio": "AUDIO-PAYLOAD-MUST-NOT-APPEAR",
                    "incident_description": "LONG-TEXT-MUST-NOT-APPEAR",
                    "token": "TOKEN-MUST-NOT-APPEAR",
                    "base64": "BASE64-MUST-NOT-APPEAR",
                },
                actor=actor,
            )
            assert "photo" not in ids
            assert "video" not in ids
            assert "description_audio" not in ids
            assert "incident_description" not in ids
            assert "token" not in ids
            assert "base64" not in ids
            assert ids["site_id"] == site_id

            fake_incident = type(
                "Incident",
                (),
                {
                    "id": incident_id,
                    "site_id": site_id,
                    "status": "Open",
                    "photo": "MUST-NOT-APPEAR",
                    "video": "MUST-NOT-APPEAR",
                    "incident_description": "MUST-NOT-APPEAR",
                },
            )()
            incident_ids = audit_helpers.ids_from_incident(fake_incident, actor=actor)
            assert "photo" not in incident_ids
            assert "video" not in incident_ids
            assert "incident_description" not in incident_ids
            assert incident_ids["status"] == "Open"
            assert incident_ids["incident_id"] == incident_id

            audit_helpers.audit_incident_attempt("create", actor=actor, **ids)
            audit_helpers.audit_incident_success(
                "create",
                actor=actor,
                incident_id=incident_id,
                site_id=None,
                status="Open",
            )
            audit_helpers.audit_incident_success(
                "update",
                actor=actor,
                incident_id=incident_id,
                site_id=site_id,
                status="Open",
            )
            audit_helpers.audit_incident_attempt(
                "assign",
                actor=actor,
                incident_id=incident_id,
                site_id=site_id,
                status="Open",
            )
            audit_helpers.audit_incident_success(
                "assign",
                actor=actor,
                incident_id=incident_id,
                site_id=site_id,
                status="In-Progress",
            )
            audit_helpers.audit_incident_attempt(
                "resolve",
                actor=actor,
                incident_id=incident_id,
                site_id=site_id,
                status="In-Progress",
            )
            audit_helpers.audit_incident_success(
                "resolve",
                actor=actor,
                incident_id=incident_id,
                site_id=site_id,
                status="Closed",
            )
            audit_helpers.audit_incident_failed(
                "create",
                actor=actor,
                reason="validation",
                site_id=site_id,
            )

            buf = get_debug_buffer()
            assert len(buf) == 8, buf
            messages = [s["message"] for s in buf]
            assert "incident create attempt" in messages, messages
            assert "incident create success" in messages, messages
            assert "incident update success" in messages, messages
            assert "incident assign attempt" in messages, messages
            assert "incident assign success" in messages, messages
            assert "incident resolve attempt" in messages, messages
            assert "incident resolve success" in messages, messages
            assert "incident create failed: validation" in messages, messages
            assert buf[7]["log_level"] == "WARN"
            for step in buf:
                ctx = step.get("context_data") or {}
                assert set(ctx.keys()) <= {
                    "action",
                    "user_id",
                    "incident_id",
                    "site_id",
                    "status",
                }, ctx
                assert ctx.get("action") in (
                    "create",
                    "update",
                    "assign",
                    "resolve",
                ), ctx
                blob = json.dumps(ctx)
                assert "LARGE-PHOTO-PAYLOAD-MUST-NOT-APPEAR" not in blob
                assert "VIDEO-PAYLOAD-MUST-NOT-APPEAR" not in blob
                assert "AUDIO-PAYLOAD-MUST-NOT-APPEAR" not in blob
                assert "LONG-TEXT-MUST-NOT-APPEAR" not in blob
                assert "TOKEN-MUST-NOT-APPEAR" not in blob
                assert "BASE64-MUST-NOT-APPEAR" not in blob
                assert "password" not in ctx
                assert "token" not in ctx
                assert "photo" not in ctx
                assert "video" not in ctx
                assert "image" not in ctx
                assert "base64" not in ctx
        finally:
            clear_request_audit()

    def _check_rollcall_symbols(self):
        """Import rollcall helpers/views + simulate sparse audit_print — no ORM."""
        from audit.context import clear_request_audit, get_debug_buffer, start_request_audit
        from rollcall import audit_helpers
        from rollcall.views import RollCallEndSessionView, RollCallStartSessionView
        from rollcall.views_v5 import RollCallEndSessionViewV5, RollCallStartSessionViewV5

        for name in (
            "rollcall_audit_context",
            "ids_from_session",
            "ids_from_request_data",
            "audit_rollcall_attempt",
            "audit_rollcall_success",
            "audit_rollcall_failed",
        ):
            assert callable(getattr(audit_helpers, name, None)), name

        for view, method in (
            (RollCallStartSessionView, "post"),
            (RollCallEndSessionView, "post"),
            (RollCallStartSessionViewV5, "post"),
            (RollCallEndSessionViewV5, "post"),
        ):
            assert callable(getattr(view, method, None)), f"{view.__name__}.{method}"

        rid = uuid.uuid4()
        start_request_audit(rid)
        try:
            actor = type("Actor", (), {"id": "00000000-0000-0000-0000-000000000014"})()
            session_id = "00000000-0000-0000-0000-0000000000dd"
            site_id = "00000000-0000-0000-0000-0000000000ee"
            shift_id = "00000000-0000-0000-0000-0000000000ff"

            ids = audit_helpers.ids_from_request_data(
                {
                    "site_id": site_id,
                    "shift_id": shift_id,
                    "start_photo": "LARGE-PHOTO-PAYLOAD-MUST-NOT-APPEAR",
                    "end_photo": "END-PHOTO-MUST-NOT-APPEAR",
                    "image": "IMAGE-PAYLOAD-MUST-NOT-APPEAR",
                    "token": "TOKEN-MUST-NOT-APPEAR",
                    "base64": "BASE64-MUST-NOT-APPEAR",
                },
                actor=actor,
                session_id=session_id,
            )
            assert "start_photo" not in ids
            assert "end_photo" not in ids
            assert "image" not in ids
            assert "token" not in ids
            assert "base64" not in ids
            assert ids["site_id"] == site_id
            assert ids["shift_id"] == shift_id
            assert ids["session_id"] == session_id

            fake_session = type(
                "Session",
                (),
                {
                    "id": session_id,
                    "site_id": site_id,
                    "shift_id": shift_id,
                    "status": "open",
                    "start_photo": "MUST-NOT-APPEAR",
                    "end_photo": "MUST-NOT-APPEAR",
                },
            )()
            session_ids = audit_helpers.ids_from_session(fake_session, actor=actor)
            assert "start_photo" not in session_ids
            assert "end_photo" not in session_ids
            assert session_ids["status"] == "open"
            assert session_ids["session_id"] == session_id

            audit_helpers.audit_rollcall_attempt("create", actor=actor, **ids)
            audit_helpers.audit_rollcall_success(
                "create",
                actor=actor,
                session_id=session_id,
                site_id=site_id,
                shift_id=shift_id,
                status="open",
            )
            audit_helpers.audit_rollcall_attempt(
                "submit",
                actor=actor,
                session_id=session_id,
                site_id=site_id,
                shift_id=shift_id,
                status="open",
            )
            audit_helpers.audit_rollcall_success(
                "submit",
                actor=actor,
                session_id=session_id,
                site_id=site_id,
                shift_id=shift_id,
                status="closed",
            )
            audit_helpers.audit_rollcall_failed(
                "create",
                actor=actor,
                reason="missing shift_id",
                site_id=site_id,
            )
            audit_helpers.audit_rollcall_failed(
                "submit",
                actor=actor,
                reason="already closed",
                session_id=session_id,
                site_id=site_id,
                status="closed",
            )

            buf = get_debug_buffer()
            assert len(buf) == 6, buf
            messages = [s["message"] for s in buf]
            assert "rollcall create attempt" in messages, messages
            assert "rollcall create success" in messages, messages
            assert "rollcall submit attempt" in messages, messages
            assert "rollcall submit success" in messages, messages
            assert "rollcall create failed: missing shift_id" in messages, messages
            assert "rollcall submit failed: already closed" in messages, messages
            assert buf[4]["log_level"] == "WARN"
            assert buf[5]["log_level"] == "WARN"
            for step in buf:
                ctx = step.get("context_data") or {}
                assert set(ctx.keys()) <= {
                    "action",
                    "user_id",
                    "session_id",
                    "site_id",
                    "shift_id",
                    "status",
                }, ctx
                assert ctx.get("action") in ("create", "submit"), ctx
                blob = json.dumps(ctx)
                assert "LARGE-PHOTO-PAYLOAD-MUST-NOT-APPEAR" not in blob
                assert "END-PHOTO-MUST-NOT-APPEAR" not in blob
                assert "IMAGE-PAYLOAD-MUST-NOT-APPEAR" not in blob
                assert "TOKEN-MUST-NOT-APPEAR" not in blob
                assert "BASE64-MUST-NOT-APPEAR" not in blob
                assert "password" not in ctx
                assert "token" not in ctx
                assert "photo" not in ctx
                assert "image" not in ctx
                assert "base64" not in ctx
        finally:
            clear_request_audit()

    def _check_payslip_symbols(self):
        """Import payslip helpers/views + simulate sparse audit_print — no ORM."""
        from audit.context import clear_request_audit, get_debug_buffer, start_request_audit
        from payslip import audit_helpers
        from payslip.views import PayslipRecordViewSet, PayslipTemplateViewSet
        from payslip.views_v5 import PayslipRecordViewSetV5

        for name in (
            "payslip_audit_context",
            "ids_from_record",
            "ids_from_request_data",
            "short_failure_reason",
            "audit_payslip_attempt",
            "audit_payslip_success",
            "audit_payslip_failed",
        ):
            assert callable(getattr(audit_helpers, name, None)), name

        for view, method in (
            (PayslipRecordViewSet, "generate"),
            (PayslipRecordViewSet, "generate_bulk"),
            (PayslipRecordViewSet, "approve"),
            (PayslipRecordViewSet, "mark_paid"),
            (PayslipRecordViewSet, "reopen"),
            (PayslipTemplateViewSet, "perform_create"),
            (PayslipTemplateViewSet, "perform_update"),
            (PayslipRecordViewSetV5, "generate"),
            (PayslipRecordViewSetV5, "generate_bulk"),
        ):
            assert callable(getattr(view, method, None)), f"{view.__name__}.{method}"

        rid = uuid.uuid4()
        start_request_audit(rid)
        try:
            actor = type("Actor", (), {"id": "00000000-0000-0000-0000-000000000015"})()
            employee_id = "00000000-0000-0000-0000-0000000000aa"
            record_id = "00000000-0000-0000-0000-0000000000bb"
            org_id = "00000000-0000-0000-0000-0000000000cc"
            template_id = "00000000-0000-0000-0000-0000000000dd"
            month = "2026-03"

            ids = audit_helpers.ids_from_request_data(
                {
                    "user_id": employee_id,
                    "month": month,
                    "location_id": org_id,
                    "template_id": template_id,
                    "gross_salary": "99999.99-MUST-NOT-APPEAR",
                    "net_pay": "88888.88-MUST-NOT-APPEAR",
                    "field_values": {"BASIC": "77777-MUST-NOT-APPEAR"},
                    "pdf_file": "BINARY-PDF-MUST-NOT-APPEAR",
                    "company_logo": "LOGO-BYTES-MUST-NOT-APPEAR",
                },
                actor=actor,
            )
            assert "gross_salary" not in ids
            assert "net_pay" not in ids
            assert "field_values" not in ids
            assert "pdf_file" not in ids
            assert "company_logo" not in ids
            assert ids["employee_id"] == employee_id
            assert ids["month"] == month
            assert ids["org_id"] == org_id

            fake_record = type(
                "Record",
                (),
                {
                    "id": record_id,
                    "user_id": employee_id,
                    "location_id": org_id,
                    "month": month,
                    "status": "DRAFT",
                    "gross_salary": "99999.99-MUST-NOT-APPEAR",
                    "net_pay": "88888.88-MUST-NOT-APPEAR",
                    "field_values": {"BASIC": "MUST-NOT-APPEAR"},
                    "pdf_file": "BINARY-PDF-MUST-NOT-APPEAR",
                },
            )()
            record_ids = audit_helpers.ids_from_record(fake_record, actor=actor)
            assert "gross_salary" not in record_ids
            assert "net_pay" not in record_ids
            assert "field_values" not in record_ids
            assert "pdf_file" not in record_ids
            assert record_ids["record_id"] == record_id
            assert record_ids["status"] == "DRAFT"

            assert (
                audit_helpers.short_failure_reason(
                    {"error": "This month is already marked as PAID. You cannot regenerate this payslip."}
                )
                == "already paid"
            )
            assert (
                audit_helpers.short_failure_reason(
                    {"error": "Recovery 5000.00 exceeds outstanding 1000.00"}
                )
                == "advance recovery"
            )

            audit_helpers.audit_payslip_attempt("generate", actor=actor, **ids)
            audit_helpers.audit_payslip_success(
                "generate",
                actor=actor,
                employee_id=employee_id,
                record_id=record_id,
                org_id=org_id,
                month=month,
                status="DRAFT",
            )
            audit_helpers.audit_payslip_attempt(
                "generate-bulk",
                actor=actor,
                month=month,
                org_id=org_id,
                generated_count=0,
                skipped_count=0,
            )
            audit_helpers.audit_payslip_success(
                "generate-bulk",
                actor=actor,
                month=month,
                org_id=org_id,
                generated_count=2,
                skipped_count=1,
            )
            audit_helpers.audit_payslip_attempt(
                "upload",
                actor=actor,
                template_id=template_id,
                org_id=org_id,
                has_logo=True,
            )
            audit_helpers.audit_payslip_success(
                "upload",
                actor=actor,
                template_id=template_id,
                org_id=org_id,
                has_logo=True,
            )
            audit_helpers.audit_payslip_attempt(
                "approve",
                actor=actor,
                record_id=record_id,
                employee_id=employee_id,
                org_id=org_id,
                month=month,
                status="DRAFT",
            )
            audit_helpers.audit_payslip_success(
                "approve",
                actor=actor,
                record_id=record_id,
                employee_id=employee_id,
                org_id=org_id,
                month=month,
                status="APPROVED",
            )
            audit_helpers.audit_payslip_failed(
                "generate",
                actor=actor,
                reason="already paid",
                employee_id=employee_id,
                month=month,
                org_id=org_id,
            )
            audit_helpers.audit_payslip_failed(
                "mark-paid",
                actor=actor,
                reason="not approved",
                record_id=record_id,
                status="DRAFT",
            )

            buf = get_debug_buffer()
            assert len(buf) == 10, buf
            messages = [s["message"] for s in buf]
            assert "payslip generate attempt" in messages, messages
            assert "payslip generate success" in messages, messages
            assert "payslip generate-bulk attempt" in messages, messages
            assert "payslip generate-bulk success" in messages, messages
            assert "payslip upload attempt" in messages, messages
            assert "payslip upload success" in messages, messages
            assert "payslip approve attempt" in messages, messages
            assert "payslip approve success" in messages, messages
            assert "payslip generate failed: already paid" in messages, messages
            assert "payslip mark-paid failed: not approved" in messages, messages
            assert buf[8]["log_level"] == "WARN"
            assert buf[9]["log_level"] == "WARN"
            allowed_keys = {
                "action",
                "user_id",
                "employee_id",
                "record_id",
                "template_id",
                "org_id",
                "month",
                "status",
                "generated_count",
                "skipped_count",
                "has_logo",
            }
            for step in buf:
                ctx = step.get("context_data") or {}
                assert set(ctx.keys()) <= allowed_keys, ctx
                blob = json.dumps(ctx)
                assert "99999.99-MUST-NOT-APPEAR" not in blob
                assert "88888.88-MUST-NOT-APPEAR" not in blob
                assert "77777-MUST-NOT-APPEAR" not in blob
                assert "BINARY-PDF-MUST-NOT-APPEAR" not in blob
                assert "LOGO-BYTES-MUST-NOT-APPEAR" not in blob
                assert "gross_salary" not in ctx
                assert "net_pay" not in ctx
                assert "field_values" not in ctx
                assert "pdf_file" not in ctx
                assert "company_logo" not in ctx
                assert "password" not in ctx
                assert "token" not in ctx
        finally:
            clear_request_audit()

    def _check_reports_symbols(self):
        """Import reports helpers/hooks + simulate sparse audit_print — no ORM."""
        from audit.context import clear_request_audit, get_debug_buffer, start_request_audit
        from reports import audit_helpers
        from reports.services.email_sender import send_report_email
        from reports.services.report_generator import report_generate
        from reports.tasks import dispatch_org_report_emails
        from reports.views import ReportEmailTestSendView

        for name in (
            "report_audit_context",
            "short_failure_reason",
            "audit_report_attempt",
            "audit_report_success",
            "audit_report_failed",
        ):
            assert callable(getattr(audit_helpers, name, None)), name

        assert callable(report_generate)
        assert callable(send_report_email)
        assert callable(dispatch_org_report_emails)
        assert callable(getattr(ReportEmailTestSendView, "post", None))

        rid = uuid.uuid4()
        start_request_audit(rid)
        try:
            actor = type("Actor", (), {"id": "00000000-0000-0000-0000-000000000016"})()
            org_id = "00000000-0000-0000-0000-0000000000aa"
            site_id = "00000000-0000-0000-0000-0000000000bb"
            report_type = "checkin"

            ctx = audit_helpers.report_audit_context(
                action="generate",
                actor=actor,
                org_id=org_id,
                site_id=site_id,
                report_type=report_type,
                attachment_count=2,
                row_count=10,
            )
            assert set(ctx.keys()) <= {
                "action",
                "user_id",
                "org_id",
                "site_id",
                "report_type",
                "attachment_count",
                "recipient_count",
                "row_count",
                "orgs_count",
                "sent_count",
                "skipped_count",
            }
            assert "subject" not in ctx
            assert "body" not in ctx
            assert "recipients" not in ctx
            assert "email" not in ctx
            assert "content" not in ctx

            assert (
                audit_helpers.short_failure_reason({"reason": "no_recipients"})
                == "no recipients"
            )
            assert (
                audit_helpers.short_failure_reason({"error": "no_attachments"})
                == "no attachments"
            )
            assert (
                audit_helpers.short_failure_reason(
                    "SMTP Authentication Error for secret@example.com"
                )
                == "send failed"
            )

            audit_helpers.audit_report_attempt(
                "generate",
                actor=actor,
                org_id=org_id,
                site_id=site_id,
                report_type=report_type,
            )
            audit_helpers.audit_report_success(
                "generate",
                actor=actor,
                org_id=org_id,
                site_id=site_id,
                report_type=report_type,
                attachment_count=2,
                row_count=10,
            )
            audit_helpers.audit_report_attempt(
                "dispatch",
                org_id=org_id,
                attachment_count=2,
            )
            audit_helpers.audit_report_success(
                "dispatch",
                org_id=org_id,
                attachment_count=2,
                recipient_count=3,
                row_count=10,
            )
            audit_helpers.audit_report_attempt("dispatch-batch")
            audit_helpers.audit_report_success(
                "dispatch-batch",
                orgs_count=4,
                sent_count=1,
                skipped_count=3,
            )
            audit_helpers.audit_report_attempt(
                "test-send",
                actor=actor,
                org_id=org_id,
            )
            audit_helpers.audit_report_success(
                "test-send",
                actor=actor,
                org_id=org_id,
                attachment_count=2,
                recipient_count=3,
            )
            audit_helpers.audit_report_failed(
                "generate",
                actor=actor,
                reason="generate failed",
                org_id=org_id,
                report_type=report_type,
            )
            audit_helpers.audit_report_failed(
                "dispatch",
                reason="no recipients",
                org_id=org_id,
                attachment_count=2,
                recipient_count=0,
            )

            buf = get_debug_buffer()
            assert len(buf) == 10, buf
            messages = [s["message"] for s in buf]
            assert "report generate attempt" in messages, messages
            assert "report generate success" in messages, messages
            assert "report dispatch attempt" in messages, messages
            assert "report dispatch success" in messages, messages
            assert "report dispatch-batch attempt" in messages, messages
            assert "report dispatch-batch success" in messages, messages
            assert "report test-send attempt" in messages, messages
            assert "report test-send success" in messages, messages
            assert "report generate failed: generate failed" in messages, messages
            assert "report dispatch failed: no recipients" in messages, messages
            assert buf[8]["log_level"] == "WARN"
            assert buf[9]["log_level"] == "WARN"
            allowed_keys = {
                "action",
                "user_id",
                "org_id",
                "site_id",
                "report_type",
                "attachment_count",
                "recipient_count",
                "row_count",
                "orgs_count",
                "sent_count",
                "skipped_count",
            }
            for step in buf:
                step_ctx = step.get("context_data") or {}
                assert set(step_ctx.keys()) <= allowed_keys, step_ctx
                blob = json.dumps(step_ctx)
                assert "secret@example.com" not in blob
                assert "SMTP" not in blob
                assert "subject" not in step_ctx
                assert "body" not in step_ctx
                assert "recipients" not in step_ctx
                assert "email" not in step_ctx
                assert "content" not in step_ctx
                assert "password" not in step_ctx
                assert "token" not in step_ctx
        finally:
            clear_request_audit()

    def _check_livetracking_symbols(self) -> None:
        """Import livetracking HTTP helpers/views + simulate sparse audit_print — no ORM/WS."""
        from audit.context import clear_request_audit, get_debug_buffer, start_request_audit
        from livetracking import audit_helpers
        from livetracking.views import LiveTrackingViewSet
        from livetracking.views_alerts import (
            SiteAlertRecipientConfigView,
            TrackingAlertReadAllView,
            TrackingAlertReadView,
        )

        for name in (
            "livetracking_audit_context",
            "audit_livetracking_attempt",
            "audit_livetracking_success",
            "audit_livetracking_failed",
        ):
            assert callable(getattr(audit_helpers, name, None)), name

        assert callable(getattr(LiveTrackingViewSet, "last_known_locations", None))
        assert callable(getattr(LiveTrackingViewSet, "history", None))
        assert callable(getattr(LiveTrackingViewSet, "auto_checkout_logs", None))
        assert callable(getattr(LiveTrackingViewSet, "export_auto_checkout_excel", None))
        assert callable(getattr(LiveTrackingViewSet, "export_auto_checkout_pdf", None))
        assert callable(getattr(TrackingAlertReadView, "post", None))
        assert callable(getattr(TrackingAlertReadAllView, "post", None))
        assert callable(getattr(SiteAlertRecipientConfigView, "put", None))

        # Consumers / WS must not import audit_helpers (HTTP-only phase).
        import livetracking.consumers as consumers_mod

        src = open(consumers_mod.__file__, encoding="utf-8").read()
        assert "audit_print" not in src
        assert "audit_helpers" not in src
        assert "audit_livetracking" not in src

        rid = uuid.uuid4()
        start_request_audit(rid)
        try:
            actor = type("Actor", (), {"id": "00000000-0000-0000-0000-000000000017"})()
            site_id = "00000000-0000-0000-0000-0000000000cc"
            subject = "00000000-0000-0000-0000-0000000000dd"

            ctx = audit_helpers.livetracking_audit_context(
                action="last-known-locations",
                actor=actor,
                site_id=site_id,
                subject_user_id=subject,
                result_count=3,
            )
            assert set(ctx.keys()) <= {
                "action",
                "user_id",
                "site_id",
                "subject_user_id",
                "result_count",
                "alert_id",
            }
            assert "latitude" not in ctx
            assert "longitude" not in ctx
            assert "lat" not in ctx
            assert "lng" not in ctx

            audit_helpers.audit_livetracking_success(
                "last-known-locations",
                actor=actor,
                result_count=3,
            )
            audit_helpers.audit_livetracking_success(
                "history",
                actor=actor,
                subject_user_id=subject,
                result_count=10,
            )
            audit_helpers.audit_livetracking_attempt(
                "export-auto-checkout-excel",
                actor=actor,
            )
            audit_helpers.audit_livetracking_success(
                "export-auto-checkout-excel",
                actor=actor,
                result_count=2,
            )
            audit_helpers.audit_livetracking_success(
                "alert-read",
                actor=actor,
                alert_id="00000000-0000-0000-0000-0000000000ee",
                site_id=site_id,
            )
            audit_helpers.audit_livetracking_attempt(
                "alert-recipients-update",
                actor=actor,
                site_id=site_id,
            )
            audit_helpers.audit_livetracking_success(
                "alert-recipients-update",
                actor=actor,
                site_id=site_id,
                result_count=2,
            )
            audit_helpers.audit_livetracking_failed(
                "history",
                actor=actor,
                subject_user_id=subject,
                reason="forbidden",
            )

            buf = get_debug_buffer()
            assert len(buf) == 8, buf
            messages = [s["message"] for s in buf]
            assert "livetracking last-known-locations success" in messages, messages
            assert "livetracking history success" in messages, messages
            assert "livetracking export-auto-checkout-excel attempt" in messages, messages
            assert "livetracking export-auto-checkout-excel success" in messages, messages
            assert "livetracking alert-read success" in messages, messages
            assert "livetracking alert-recipients-update attempt" in messages, messages
            assert "livetracking alert-recipients-update success" in messages, messages
            assert "livetracking history failed: forbidden" in messages, messages
            assert buf[-1]["log_level"] == "WARN"
            allowed_keys = {
                "action",
                "user_id",
                "site_id",
                "subject_user_id",
                "result_count",
                "alert_id",
            }
            for step in buf:
                step_ctx = step.get("context_data") or {}
                assert set(step_ctx.keys()) <= allowed_keys, step_ctx
                blob = json.dumps(step_ctx).lower()
                assert "latitude" not in blob
                assert "longitude" not in blob
                assert '"lat"' not in blob
                assert '"lng"' not in blob
        finally:
            clear_request_audit()

    def _check_notifications_symbols(self) -> None:
        """Import notifications helpers/views/tasks + simulate sparse audit_print — no ORM."""
        from audit.context import clear_request_audit, get_debug_buffer, start_request_audit
        from notifications import audit_helpers
        from notifications.services import notify_user, send_push_to_user
        from notifications.tasks import notify_user_async
        from notifications.views import DeviceTokenView
        from support.notifications import EMAIL_EVENTS

        for name in (
            "redact_fcm_token",
            "capture_parent_request_id",
            "resolve_parent_request_id",
            "notify_audit_context",
            "audit_notify_attempt",
            "audit_notify_success",
            "audit_notify_failed",
        ):
            assert callable(getattr(audit_helpers, name, None)), name

        assert callable(notify_user)
        assert callable(send_push_to_user)
        assert callable(notify_user_async)
        assert callable(getattr(DeviceTokenView, "post", None))
        assert callable(getattr(DeviceTokenView, "delete", None))

        # Ticket email must stay disabled.
        assert EMAIL_EVENTS == frozenset() or len(EMAIL_EVENTS) == 0, EMAIL_EVENTS

        full_token = "abcdefghijklmnopqrstuvwxyz0123456789TOKEN"
        fp = audit_helpers.redact_fcm_token(full_token)
        assert full_token not in (fp or "")
        assert "…" in (fp or "") or "***" in (fp or "")

        rid = uuid.uuid4()
        start_request_audit(rid)
        try:
            captured = audit_helpers.capture_parent_request_id()
            assert captured == str(rid), captured

            actor = type("Actor", (), {"id": "00000000-0000-0000-0000-000000000018"})()
            parent = "11111111-1111-1111-1111-111111111111"

            ctx = audit_helpers.notify_audit_context(
                action="send",
                actor=actor,
                notif_type="visitor_pending_approval",
                notification_id="00000000-0000-0000-0000-0000000000ff",
                token_count=2,
                parent_request_id=parent,
            )
            assert set(ctx.keys()) <= {
                "action",
                "user_id",
                "notif_type",
                "notification_id",
                "entry_id",
                "token_count",
                "device_type",
                "device_token_id",
                "token_fingerprint",
                "delivery_status",
                "parent_request_id",
                "result_count",
            }
            assert ctx["parent_request_id"] == parent
            assert "body" not in ctx
            assert "title" not in ctx
            assert "token" not in ctx

            # Sync path: parent omitted from context (same request_id already).
            sync_ctx = audit_helpers.notify_audit_context(
                action="send",
                actor=actor,
                notif_type="support_ticket_created",
                token_count=1,
            )
            assert "parent_request_id" not in sync_ctx

            audit_helpers.audit_notify_attempt(
                "device-token-register",
                actor=actor,
                device_type="android",
                token_fingerprint=fp,
            )
            audit_helpers.audit_notify_success(
                "device-token-register",
                actor=actor,
                device_type="android",
                device_token_id="00000000-0000-0000-0000-0000000000aa",
                token_fingerprint=fp,
                result_count=1,
            )
            audit_helpers.audit_notify_attempt(
                "send",
                actor=actor,
                notif_type="visitor_pending_approval",
            )
            audit_helpers.audit_notify_success(
                "send",
                actor=actor,
                notif_type="visitor_pending_approval",
                notification_id="00000000-0000-0000-0000-0000000000ff",
                token_count=2,
                delivery_status="sent",
            )
            audit_helpers.audit_notify_attempt(
                "push",
                user_id=actor.id,
                notif_type="boundary_breach",
                parent_request_id=parent,
            )
            audit_helpers.audit_notify_success(
                "push",
                user_id=actor.id,
                notif_type="boundary_breach",
                token_count=1,
                delivery_status="sent",
                parent_request_id=parent,
            )
            audit_helpers.audit_notify_failed(
                "send",
                actor=actor,
                notif_type="visitor_pending_approval",
                reason="send failed",
                delivery_status="failed",
            )

            buf = get_debug_buffer()
            assert len(buf) == 7, buf
            messages = [s["message"] for s in buf]
            assert "notify device-token-register attempt" in messages, messages
            assert "notify device-token-register success" in messages, messages
            assert "notify send attempt" in messages, messages
            assert "notify send success" in messages, messages
            assert "notify push attempt" in messages, messages
            assert "notify push success" in messages, messages
            assert "notify send failed: send failed" in messages, messages
            assert buf[-1]["log_level"] == "WARN"

            allowed_keys = {
                "action",
                "user_id",
                "notif_type",
                "notification_id",
                "entry_id",
                "token_count",
                "device_type",
                "device_token_id",
                "token_fingerprint",
                "delivery_status",
                "parent_request_id",
                "result_count",
            }
            for step in buf:
                step_ctx = step.get("context_data") or {}
                assert set(step_ctx.keys()) <= allowed_keys, step_ctx
                blob = json.dumps(step_ctx)
                assert full_token not in blob
                assert "body" not in step_ctx
                assert "title" not in step_ctx
                assert "password" not in step_ctx
        finally:
            clear_request_audit()

    def _check_enable_prep_guards(self) -> None:
        """Phase 19: flag off, GlobalAuditLog untouched, ticket email still disabled."""
        import inspect

        from dashboard.models import GlobalAuditLog
        from support import notifications as support_notifications
        from support import email as support_email

        assert settings.AUDIT_API_LOGGING_ENABLED is False
        assert inspect.isclass(GlobalAuditLog)
        # GlobalAuditLog must remain a dashboard model (not replaced/removed).
        assert GlobalAuditLog.__module__ == "dashboard.models"
        assert support_notifications.EMAIL_EVENTS == frozenset()
        # email helpers exist but must not be imported by notify paths.
        notify_src = open(support_notifications.__file__, encoding="utf-8").read()
        assert "from .email import" not in notify_src
        assert "from support.email import" not in notify_src
        assert "send_support_email" not in notify_src
        assert callable(getattr(support_email, "send_support_email", None))
        assert callable(getattr(support_email, "format_ticket_email_body", None))
