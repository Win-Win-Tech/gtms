"""
Auth login sessions (Option B) — flag on/off + fail-open smoke.

These tests use Django's test DB when available. If MySQL is unreachable in the
local environment, skip gracefully rather than requiring a dedicated test DB.
"""

from __future__ import annotations

import uuid
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import override_settings
from rest_framework import status
from rest_framework.test import APIClient, APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from authapp.models import AuthLoginSession
from authapp.session_logging import close_login_session, open_login_session


User = get_user_model()


def _db_usable():
    try:
        connection.ensure_connection()
        return True
    except Exception:
        return False


@override_settings(AUTH_SESSION_LOGGING_ENABLED=False)
class AuthSessionFlagOffTests(APITestCase):
    def setUp(self):
        if not _db_usable():
            self.skipTest("Database unavailable — skipping auth session tests")
        self.client = APIClient()
        self.password = "Password123!"
        self.user = User.objects.create_user(
            email=f"sess_off_{uuid.uuid4().hex[:8]}@example.com",
            password=self.password,
            name="Session Off User",
            role="guard",
            employee_code=f"EMP-{uuid.uuid4().hex[:6]}",
        )

    def test_login_logout_no_session_rows(self):
        before = AuthLoginSession.objects.count()
        login = self.client.post(
            "/auth/login/",
            {"email": self.user.email, "password": self.password},
            format="json",
            HTTP_X_CLIENT_TYPE="web",
            HTTP_X_DEVICE_ID="dev-off-1",
            HTTP_X_PLATFORM="Web",
            HTTP_X_APP_VERSION="web-test",
        )
        self.assertEqual(login.status_code, status.HTTP_200_OK)
        body = login.json()
        self.assertEqual(body["status"], "success")
        refresh = body["data"]["refresh"]
        access = body["data"]["access"]

        logout = self.client.post(
            "/auth/logout/",
            {"refresh": refresh, "logout_reason": "manual_logout"},
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {access}",
            HTTP_X_CLIENT_TYPE="web",
            HTTP_X_DEVICE_ID="dev-off-1",
        )
        self.assertEqual(logout.status_code, status.HTTP_200_OK)
        self.assertEqual(AuthLoginSession.objects.count(), before)


@override_settings(AUTH_SESSION_LOGGING_ENABLED=True)
class AuthSessionFlagOnTests(APITestCase):
    def setUp(self):
        if not _db_usable():
            self.skipTest("Database unavailable — skipping auth session tests")
        self.client = APIClient()
        self.password = "Password123!"
        self.user = User.objects.create_user(
            email=f"sess_on_{uuid.uuid4().hex[:8]}@example.com",
            password=self.password,
            name="Session On User",
            role="guard",
            employee_code=f"EMP-{uuid.uuid4().hex[:6]}",
        )
        self.super_admin = User.objects.create_superuser(
            email=f"sa_sess_{uuid.uuid4().hex[:8]}@example.com",
            password=self.password,
            name="SA Sessions",
            role="superadmin",
        )

    def test_login_opens_logout_closes(self):
        login = self.client.post(
            "/auth/login/",
            {"email": self.user.email, "password": self.password},
            format="json",
            HTTP_X_CLIENT_TYPE="web",
            HTTP_X_DEVICE_ID="dev-on-1",
            HTTP_X_PLATFORM="Web",
            HTTP_X_APP_VERSION="web-test",
        )
        self.assertEqual(login.status_code, status.HTTP_200_OK)
        body = login.json()
        refresh = body["data"]["refresh"]
        access = body["data"]["access"]

        open_rows = AuthLoginSession.objects.filter(
            user=self.user, logged_out_at__isnull=True
        )
        self.assertEqual(open_rows.count(), 1)
        session = open_rows.get()
        self.assertEqual(session.client_type, "web")
        self.assertEqual(session.device_id, "dev-on-1")
        self.assertEqual(session.employee_code, self.user.employee_code)
        self.assertTrue(session.refresh_jti)

        logout = self.client.post(
            "/auth/logout/",
            {"refresh": refresh, "logout_reason": "manual_logout"},
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {access}",
            HTTP_X_CLIENT_TYPE="web",
            HTTP_X_DEVICE_ID="dev-on-1",
        )
        self.assertEqual(logout.status_code, status.HTTP_200_OK)

        session.refresh_from_db()
        self.assertIsNotNone(session.logged_out_at)
        self.assertEqual(session.end_reason, AuthLoginSession.END_MANUAL_LOGOUT)
        self.assertIsNotNone(session.duration_seconds)
        self.assertGreaterEqual(session.duration_seconds, 0)

    def test_sa_list_and_detail(self):
        login = self.client.post(
            "/auth/login/",
            {"email": self.user.email, "password": self.password},
            format="json",
            HTTP_X_CLIENT_TYPE="mobile",
            HTTP_X_DEVICE_ID="dev-list-1",
            HTTP_X_PLATFORM="Android",
            HTTP_X_APP_VERSION="1.2.3",
        )
        self.assertEqual(login.status_code, status.HTTP_200_OK)
        session = AuthLoginSession.objects.filter(user=self.user).latest("logged_in_at")

        self.client.force_authenticate(user=self.super_admin)
        listed = self.client.get(
            "/auth/sessions/",
            {"user_id": str(self.user.id), "status": "open", "client_type": "mobile"},
        )
        self.assertEqual(listed.status_code, status.HTTP_200_OK)
        payload = listed.json()
        self.assertEqual(payload["status"], "success")
        self.assertTrue(payload.get("auth_session_logging_enabled"))
        self.assertGreaterEqual(len(payload["data"]), 1)
        self.assertEqual(payload["data"][0]["status"], "open")
        self.assertIsNone(payload["data"][0]["duration_seconds"])

        detail = self.client.get(f"/auth/sessions/{session.id}/")
        self.assertEqual(detail.status_code, status.HTTP_200_OK)
        self.assertEqual(detail.json()["data"]["id"], str(session.id))

    def test_list_forbidden_for_non_sa(self):
        self.client.force_authenticate(user=self.user)
        res = self.client.get("/auth/sessions/")
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)


@override_settings(AUTH_SESSION_LOGGING_ENABLED=True)
class AuthSessionFailOpenTests(APITestCase):
    def setUp(self):
        if not _db_usable():
            self.skipTest("Database unavailable — skipping auth session tests")
        self.client = APIClient()
        self.password = "Password123!"
        self.user = User.objects.create_user(
            email=f"sess_fo_{uuid.uuid4().hex[:8]}@example.com",
            password=self.password,
            name="Fail Open User",
            role="guard",
        )

    @patch("authapp.session_logging.AuthLoginSession.objects.create")
    def test_login_succeeds_when_session_create_raises(self, mock_create):
        mock_create.side_effect = RuntimeError("db down")
        login = self.client.post(
            "/auth/login/",
            {"email": self.user.email, "password": self.password},
            format="json",
            HTTP_X_DEVICE_ID="dev-fo",
        )
        self.assertEqual(login.status_code, status.HTTP_200_OK)
        self.assertEqual(login.json()["status"], "success")
        self.assertIn("access", login.json()["data"])

    def test_close_helper_swallows_errors(self):
        refresh = RefreshToken.for_user(self.user)
        # No open session — should return None, not raise
        result = close_login_session(
            request=type("R", (), {"META": {}, "data": {}})(),
            user=self.user,
            refresh=refresh,
            end_reason="manual_logout",
        )
        self.assertIsNone(result)

    @patch("authapp.session_logging.AuthLoginSession.objects.filter")
    def test_open_helper_fail_open(self, mock_filter):
        mock_filter.side_effect = RuntimeError("boom")
        # create still works after supersede path fails — but if filter blows,
        # open_login_session catches and returns None
        request = type(
            "R",
            (),
            {
                "META": {
                    "HTTP_X_DEVICE_ID": "x",
                    "HTTP_X_CLIENT_TYPE": "web",
                    "REMOTE_ADDR": "127.0.0.1",
                }
            },
        )()
        refresh = RefreshToken.for_user(self.user)
        # filter is used for supersede; create may still be attempted depending on order.
        # Force create to also fail to prove fail-open.
        with patch(
            "authapp.session_logging.AuthLoginSession.objects.create",
            side_effect=RuntimeError("create boom"),
        ):
            result = open_login_session(
                request=request, user=self.user, refresh=refresh
            )
        self.assertIsNone(result)
