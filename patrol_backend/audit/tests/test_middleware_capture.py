"""Middleware capture: GET query, POST body, skip paths, headers, Celery enqueue."""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

from django.http import JsonResponse
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings

from audit.middleware import ApiAuditMiddleware, _skip_path
from audit.sanitize import sanitize_request_payload


@override_settings(AUDIT_API_LOGGING_ENABLED=True, AUDIT_MAX_PAYLOAD_CHARS=2000)
class MiddlewareCaptureTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def _run(self, req, response_data=None, status_code=200, delay=None):
        response_data = response_data if response_data is not None else {"ok": True}

        def get_response(request):
            return JsonResponse(response_data, status=status_code)

        mock_delay = delay if delay is not None else MagicMock()
        with patch("audit.tasks.persist_audit_batch.delay", mock_delay):
            mw = ApiAuditMiddleware(get_response)
            resp = mw(req)
        return resp, mock_delay

    def test_get_stores_query_on_endpoint_and_payload(self):
        req = self.factory.get(
            "/support/tickets/",
            {"status": "open", "page": "1", "token": "should-redact"},
        )
        resp, mock_delay = self._run(req)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("X-Request-ID", resp)
        self.assertEqual(mock_delay.call_count, 1)
        (payload,), _ = mock_delay.call_args
        self.assertTrue(payload["endpoint"].startswith("/support/tickets/?"))
        self.assertIn("status=open", payload["endpoint"])
        self.assertIn("page=1", payload["endpoint"])
        self.assertEqual(payload["http_method"], "GET")
        rp = payload["request_payload"]
        self.assertIn("query", rp)
        self.assertEqual(rp["query"]["status"], "open")
        self.assertEqual(rp["query"]["page"], "1")
        self.assertEqual(rp["query"]["token"], "***REDACTED***")

    def test_post_stores_body_and_redacts_password(self):
        body = {"email": "a@example.com", "password": "secret-pw", "note": "hi"}
        req = self.factory.post(
            "/auth/login/",
            data=json.dumps(body),
            content_type="application/json",
        )
        resp, mock_delay = self._run(
            req,
            response_data={"status": "success", "data": {}},
        )
        self.assertEqual(resp.status_code, 200)
        (payload,), _ = mock_delay.call_args
        self.assertEqual(payload["endpoint"], "/auth/login/")
        self.assertEqual(payload["http_method"], "POST")
        dumped = json.dumps(payload["request_payload"])
        self.assertNotIn("secret-pw", dumped)
        self.assertIn("***REDACTED***", dumped)
        self.assertIn("a@example.com", dumped)

    def test_post_with_query_keeps_both(self):
        body = {"name": "ticket"}
        req = self.factory.post(
            "/support/tickets/?source=web",
            data=json.dumps(body),
            content_type="application/json",
        )
        resp, mock_delay = self._run(req)
        self.assertEqual(resp.status_code, 200)
        (payload,), _ = mock_delay.call_args
        self.assertIn("source=web", payload["endpoint"])
        rp = payload["request_payload"]
        self.assertEqual(rp.get("query", {}).get("source"), "web")
        # body fields live under body when query is present
        self.assertEqual(rp.get("body", {}).get("name"), "ticket")

    def test_missing_device_headers_still_ok(self):
        req = self.factory.get("/support/tickets/")
        # Explicitly ensure no device headers
        for key in list(req.META.keys()):
            if key.startswith("HTTP_X_"):
                del req.META[key]
        resp, mock_delay = self._run(req)
        self.assertEqual(resp.status_code, 200)
        (payload,), _ = mock_delay.call_args
        self.assertEqual(payload["device"], {})

    def test_device_headers_captured_when_present(self):
        req = self.factory.get(
            "/support/tickets/",
            HTTP_X_DEVICE_ID="dev-abc",
            HTTP_X_CLIENT_TYPE="mobile",
            HTTP_X_PLATFORM="Android",
            HTTP_X_APP_VERSION="2.0.0",
        )
        resp, mock_delay = self._run(req)
        self.assertEqual(resp.status_code, 200)
        (payload,), _ = mock_delay.call_args
        self.assertEqual(payload["device"]["device_id"], "dev-abc")
        self.assertEqual(payload["device"]["client_type"], "mobile")
        self.assertEqual(payload["device"]["platform"], "Android")

    def test_celery_enqueue_failure_does_not_break_response(self):
        req = self.factory.get("/support/tickets/")
        mock_delay = MagicMock(side_effect=RuntimeError("broker down"))
        resp, _ = self._run(req, delay=mock_delay)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("X-Request-ID", resp)

    def test_endpoint_truncated_at_512(self):
        long_q = "x" * 600
        req = self.factory.get(f"/support/tickets/?q={long_q}")
        resp, mock_delay = self._run(req)
        self.assertEqual(resp.status_code, 200)
        (payload,), _ = mock_delay.call_args
        self.assertLessEqual(len(payload["endpoint"]), 512)

    def test_static_path_skipped_no_enqueue(self):
        req = self.factory.get("/static/app.js")
        mock_delay = MagicMock()
        with patch("audit.tasks.persist_audit_batch.delay", mock_delay):
            mw = ApiAuditMiddleware(lambda r: JsonResponse({"ok": True}))
            resp = mw(req)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(mock_delay.call_count, 0)
        self.assertNotIn("X-Request-ID", resp)

    def test_media_and_admin_jsi18n_skipped(self):
        for path in ("/media/uploads/a.png", "/admin/jsi18n/"):
            req = self.factory.get(path)
            mock_delay = MagicMock()
            with patch("audit.tasks.persist_audit_batch.delay", mock_delay):
                mw = ApiAuditMiddleware(lambda r: JsonResponse({"ok": True}))
                mw(req)
            self.assertEqual(mock_delay.call_count, 0, path)


class SkipPathUnitTests(SimpleTestCase):
    def test_skip_prefixes(self):
        self.assertTrue(_skip_path("/static/css/app.css"))
        self.assertTrue(_skip_path("/media/x"))
        self.assertTrue(_skip_path("/admin/jsi18n/"))
        self.assertFalse(_skip_path("/support/tickets/"))
        self.assertFalse(_skip_path("/auth/login/"))


@override_settings(AUDIT_MAX_PAYLOAD_CHARS=50)
class SanitizeRequestPayloadShapeTests(SimpleTestCase):
    def test_get_query_only(self):
        factory = RequestFactory()
        req = factory.get("/api/x/", {"a": "1", "password": "nope"})
        out = sanitize_request_payload(req, max_str=50)
        self.assertEqual(out["query"]["a"], "1")
        self.assertEqual(out["query"]["password"], "***REDACTED***")

    def test_long_string_truncated_respects_max(self):
        factory = RequestFactory()
        long_val = "z" * 200
        req = factory.post(
            "/api/x/",
            data=json.dumps({"blob": long_val}),
            content_type="application/json",
        )
        out = sanitize_request_payload(req, max_str=50)
        blob = out.get("blob") or (out.get("body") or {}).get("blob")
        self.assertIsInstance(blob, str)
        self.assertTrue(blob.startswith("z" * 50))
        self.assertIn("+150 chars", blob)


@override_settings(AUDIT_API_LOGGING_ENABLED=True)
class MiddlewareFlagOnVsOffTests(TestCase):
    def test_flag_on_enqueues(self):
        factory = RequestFactory()
        req = factory.get("/support/tickets/")
        mock_delay = MagicMock()
        with patch("audit.tasks.persist_audit_batch.delay", mock_delay):
            mw = ApiAuditMiddleware(lambda r: JsonResponse({"ok": True}))
            resp = mw(req)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(mock_delay.call_count, 1)
        self.assertIn("X-Request-ID", resp)

    @override_settings(AUDIT_API_LOGGING_ENABLED=False)
    def test_flag_off_no_enqueue(self):
        factory = RequestFactory()
        req = factory.get("/support/tickets/")
        mock_delay = MagicMock()
        with patch("audit.tasks.persist_audit_batch.delay", mock_delay):
            mw = ApiAuditMiddleware(lambda r: JsonResponse({"ok": True}))
            resp = mw(req)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(mock_delay.call_count, 0)
        self.assertNotIn("X-Request-ID", resp)
