import uuid
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from audit.context import audit_print, clear_request_audit, get_debug_buffer, start_request_audit
from audit.models import ApiAuditLog, ExecutionDebugLog, UserDevice
from audit.tasks import persist_audit_batch


User = get_user_model()


class AuditModelTests(TestCase):
    def test_create_api_and_debug_rows(self):
        rid = uuid.uuid4()
        now = timezone.now()
        ApiAuditLog.objects.create(
            request_id=rid,
            endpoint="/support/tickets/",
            http_method="GET",
            status_code=200,
            duration_ms=12,
            created_at=now,
        )
        t1 = now - timedelta(seconds=2)
        t2 = now - timedelta(seconds=1)
        ExecutionDebugLog.objects.bulk_create(
            [
                ExecutionDebugLog(
                    request_id=rid,
                    step_order=1,
                    module_name="a",
                    function_name="f1",
                    log_level="INFO",
                    message="first",
                    created_at=t1,
                ),
                ExecutionDebugLog(
                    request_id=rid,
                    step_order=2,
                    module_name="a",
                    function_name="f2",
                    log_level="INFO",
                    message="second",
                    created_at=t2,
                ),
            ]
        )
        steps = list(ExecutionDebugLog.objects.filter(request_id=rid).order_by("step_order"))
        self.assertEqual(len(steps), 2)
        self.assertLess(steps[0].created_at, steps[1].created_at)


class AuditPrintBufferTests(TestCase):
    def test_audit_print_stamps_distinct_created_at(self):
        rid = uuid.uuid4()
        start_request_audit(rid)
        try:
            audit_print("step-a", level="INFO")
            audit_print("step-b", level="WARN", context={"k": 1})
            buf = get_debug_buffer()
            self.assertEqual(len(buf), 2)
            self.assertEqual(buf[0]["step_order"], 1)
            self.assertEqual(buf[1]["step_order"], 2)
            self.assertIn("created_at", buf[0])
            self.assertEqual(buf[0]["message"], "step-a")
            self.assertEqual(buf[1]["log_level"], "WARN")
        finally:
            clear_request_audit()


class PersistBatchTests(TestCase):
    def test_persist_audit_batch_creates_rows(self):
        user = User.objects.create_user(
            email=f"audit_{uuid.uuid4().hex[:8]}@example.com",
            password="pass12345",
        )
        rid = uuid.uuid4()
        t1 = (timezone.now() - timedelta(milliseconds=50)).isoformat()
        t2 = timezone.now().isoformat()
        persist_audit_batch(
            {
                "request_id": str(rid),
                "user_id": str(user.id),
                "device": {
                    "device_id": "dev-1",
                    "client_type": "mobile",
                    "platform": "Android",
                    "app_version": "1.0.0",
                },
                "endpoint": "/api/ping/",
                "http_method": "POST",
                "request_payload": {"ok": True},
                "response_payload": {"status": "success"},
                "status_code": 200,
                "duration_ms": 5,
                "ip_address": "127.0.0.1",
                "created_at": timezone.now().isoformat(),
                "debug_steps": [
                    {
                        "step_order": 1,
                        "module_name": "m",
                        "function_name": "f",
                        "log_level": "INFO",
                        "message": "a",
                        "context_data": None,
                        "created_at": t1,
                    },
                    {
                        "step_order": 2,
                        "module_name": "m",
                        "function_name": "f",
                        "log_level": "INFO",
                        "message": "b",
                        "context_data": None,
                        "created_at": t2,
                    },
                ],
            }
        )
        self.assertTrue(ApiAuditLog.objects.filter(request_id=rid).exists())
        self.assertEqual(ExecutionDebugLog.objects.filter(request_id=rid).count(), 2)
        self.assertTrue(UserDevice.objects.filter(device_id="dev-1", user=user).exists())


@override_settings(AUDIT_API_LOGGING_ENABLED=False)
class MiddlewareDisabledTests(TestCase):
    def test_flag_off_is_noop(self):
        from django.test import RequestFactory
        from audit.middleware import ApiAuditMiddleware

        factory = RequestFactory()
        req = factory.get("/support/tickets/")
        called = {"n": 0}

        def get_response(r):
            called["n"] += 1
            from django.http import JsonResponse

            return JsonResponse({"ok": True})

        mw = ApiAuditMiddleware(get_response)
        resp = mw(req)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(called["n"], 1)
        self.assertNotIn("X-Request-ID", resp)


class ResolveUserIdTests(TestCase):
    def test_prefers_authenticated_request_user(self):
        from django.contrib.auth.models import AnonymousUser
        from django.test import RequestFactory
        from audit.middleware import _resolve_user_id

        user = User.objects.create_user(
            email=f"login_{uuid.uuid4().hex[:8]}@example.com",
            password="pass12345",
        )
        factory = RequestFactory()
        req = factory.post("/auth/login/")
        req.user = user
        uid = _resolve_user_id(
            req,
            status_code=200,
            request_payload={"email": user.email, "password": "***REDACTED***"},
            response_payload={"status": "success", "data": {"id": str(user.id)}},
            debug_steps=[],
        )
        self.assertEqual(uid, str(user.id))

        req.user = AnonymousUser()
        uid = _resolve_user_id(
            req,
            status_code=200,
            request_payload={"email": user.email, "password": "***REDACTED***"},
            response_payload={
                "status": "success",
                "data": {"id": str(user.id), "email": user.email},
            },
            debug_steps=[],
        )
        self.assertEqual(uid, str(user.id))

    def test_login_email_fallback_and_skips_failures(self):
        from django.contrib.auth.models import AnonymousUser
        from django.test import RequestFactory
        from audit.middleware import _resolve_user_id

        user = User.objects.create_user(
            email=f"login2_{uuid.uuid4().hex[:8]}@example.com",
            password="pass12345",
        )
        factory = RequestFactory()
        req = factory.post("/auth/login/")
        req.user = AnonymousUser()

        uid = _resolve_user_id(
            req,
            status_code=200,
            request_payload={"email": user.email, "password": "***REDACTED***"},
            response_payload={"status": "success", "data": {}},
            debug_steps=[],
        )
        self.assertEqual(uid, str(user.id))

        uid = _resolve_user_id(
            req,
            status_code=401,
            request_payload={"email": user.email, "password": "***REDACTED***"},
            response_payload={"status": "error"},
            debug_steps=[],
        )
        self.assertIsNone(uid)

        req.path = "/support/tickets/"
        uid = _resolve_user_id(
            req,
            status_code=200,
            request_payload={"email": user.email},
            response_payload={},
            debug_steps=[],
        )
        self.assertIsNone(uid)


@override_settings(AUDIT_API_LOGGING_ENABLED=True)
class MiddlewareLoginUserCaptureTests(TestCase):
    def test_flush_captures_user_set_by_login_view(self):
        from unittest.mock import MagicMock, patch

        from django.test import RequestFactory
        from rest_framework.response import Response

        from audit.middleware import ApiAuditMiddleware

        user = User.objects.create_user(
            email=f"mwlogin_{uuid.uuid4().hex[:8]}@example.com",
            password="pass12345",
            employee_code="EMP-LOGIN",
        )
        factory = RequestFactory()
        body = {"email": user.email, "password": "pass12345"}
        req = factory.post(
            "/auth/login/",
            data=__import__("json").dumps(body),
            content_type="application/json",
        )

        def get_response(request):
            request.user = user
            return Response(
                {
                    "status": "success",
                    "message": "Login successful",
                    "data": {"id": str(user.id), "email": user.email, "access": "tok"},
                },
                status=200,
            )

        mock_delay = MagicMock()
        with patch("audit.tasks.persist_audit_batch.delay", mock_delay):
            mw = ApiAuditMiddleware(get_response)
            resp = mw(req)

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(mock_delay.call_count, 1)
        (payload,), _ = mock_delay.call_args
        self.assertEqual(payload["user_id"], str(user.id))
        req_s = __import__("json").dumps(payload.get("request_payload") or {})
        self.assertNotIn("pass12345", req_s)
        self.assertIn("***REDACTED***", req_s)
