import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient, APITestCase

from audit.models import ApiAuditLog, ExecutionDebugLog, UserDevice
from scheduler.models import Location


User = get_user_model()


class AuditLogApiTests(APITestCase):
    def setUp(self):
        self.client = APIClient()
        self.location = Location.objects.create(name="Org Alpha")
        self.super_admin = User.objects.create_superuser(
            email=f"sa_{uuid.uuid4().hex[:8]}@example.com",
            password="Password123!",
            name="Super Admin",
            role="superadmin",
        )
        self.support_user = User.objects.create_user(
            email=f"sup_{uuid.uuid4().hex[:8]}@example.com",
            password="Password123!",
            name="Support Agent",
            role="support",
        )
        self.regular = User.objects.create_user(
            email=f"user_{uuid.uuid4().hex[:8]}@example.com",
            password="Password123!",
            name="Regular User",
            role="admin",
            employee_code="EMP-1001",
            location=self.location,
        )
        self.no_org_user = User.objects.create_user(
            email=f"norg_{uuid.uuid4().hex[:8]}@example.com",
            password="Password123!",
            name="No Org User",
            role="admin",
            employee_code="EMP-2002",
            location=None,
        )
        now = timezone.now()
        self.device = UserDevice.objects.create(
            user=self.regular,
            client_type="web",
            platform="Web",
            device_id="web-dev-1",
            app_version="web-1.0",
            browser_name="Chrome",
            browser_version="120",
        )
        self.rid = uuid.uuid4()
        self.log = ApiAuditLog.objects.create(
            request_id=self.rid,
            user=self.regular,
            user_device=self.device,
            endpoint="/support/tickets/",
            http_method="GET",
            request_payload={"q": "x"},
            response_payload={"status": "success"},
            status_code=200,
            duration_ms=42,
            ip_address="127.0.0.1",
            created_at=now,
        )
        self.no_org_rid = uuid.uuid4()
        ApiAuditLog.objects.create(
            request_id=self.no_org_rid,
            user=self.no_org_user,
            user_device=None,
            endpoint="/auth/login/",
            http_method="POST",
            request_payload={},
            response_payload={"status": "success"},
            status_code=200,
            duration_ms=10,
            ip_address="127.0.0.1",
            created_at=now - timedelta(minutes=1),
        )
        self.anon_rid = uuid.uuid4()
        ApiAuditLog.objects.create(
            request_id=self.anon_rid,
            user=None,
            user_device=None,
            endpoint="/auth/login/",
            http_method="POST",
            request_payload={},
            response_payload={"status": "error"},
            status_code=401,
            duration_ms=5,
            ip_address="127.0.0.1",
            created_at=now - timedelta(minutes=2),
        )
        self.sa_rid = uuid.uuid4()
        ApiAuditLog.objects.create(
            request_id=self.sa_rid,
            user=self.super_admin,
            user_device=None,
            endpoint="/audit/logs/",
            http_method="GET",
            request_payload={},
            response_payload={"status": "success"},
            status_code=200,
            duration_ms=20,
            ip_address="127.0.0.1",
            created_at=now - timedelta(seconds=30),
        )
        ExecutionDebugLog.objects.create(
            request_id=self.rid,
            step_order=1,
            module_name="support.views",
            function_name="get",
            log_level="INFO",
            message="listed tickets",
            context_data={"count": 1},
            created_at=now - timedelta(milliseconds=10),
        )

    def test_list_requires_auth(self):
        res = self.client.get("/audit/logs/")
        self.assertIn(res.status_code, (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN))

    def test_list_forbidden_for_support(self):
        self.client.force_authenticate(user=self.support_user)
        res = self.client.get("/audit/logs/")
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)

    def test_list_forbidden_for_regular(self):
        self.client.force_authenticate(user=self.regular)
        res = self.client.get("/audit/logs/")
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)

    def test_list_ok_for_super_admin(self):
        self.client.force_authenticate(user=self.super_admin)
        res = self.client.get("/audit/logs/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        body = res.json()
        self.assertEqual(body["status"], "success")
        # Super Admin actor logs excluded by default
        ids = {r["request_id"] for r in body["data"]}
        self.assertEqual(len(body["data"]), 3)
        self.assertNotIn(str(self.sa_rid), ids)
        row = next(r for r in body["data"] if r["request_id"] == str(self.rid))
        self.assertEqual(row["http_method"], "GET")
        self.assertEqual(row["employee_code"], "EMP-1001")
        self.assertEqual(row["user"]["employee_code"], "EMP-1001")
        self.assertEqual(row["organization"]["name"], "Org Alpha")
        self.assertNotIn("request_payload", row)
        self.assertIn("pagination", body)
        self.assertIn("audit_logging_enabled", body)
        self.assertIn("timezone", body)

    def test_list_filters(self):
        self.client.force_authenticate(user=self.super_admin)
        res = self.client.get("/audit/logs/", {"status_code": "2xx", "client_type": "web"})
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(len(res.json()["data"]), 1)

        res = self.client.get("/audit/logs/", {"status_code": "2xx"})
        self.assertEqual(len(res.json()["data"]), 2)

        res = self.client.get("/audit/logs/", {"status_code": "5xx"})
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(len(res.json()["data"]), 0)

        res = self.client.get("/audit/logs/", {"endpoint": "support"})
        self.assertEqual(len(res.json()["data"]), 1)

        res = self.client.get("/audit/logs/", {"device_id": "web-dev-1"})
        self.assertEqual(len(res.json()["data"]), 1)

        res = self.client.get("/audit/logs/", {"employee_code": "EMP-1001"})
        self.assertEqual(len(res.json()["data"]), 1)

        res = self.client.get("/audit/logs/", {"employee_id": "EMP-100"})
        self.assertEqual(len(res.json()["data"]), 1)

        res = self.client.get("/audit/logs/", {"employee_code": "NOPE"})
        self.assertEqual(len(res.json()["data"]), 0)

        res = self.client.get("/audit/logs/", {"request_id": str(self.rid)})
        self.assertEqual(len(res.json()["data"]), 1)

        res = self.client.get("/audit/logs/", {"request_id": str(uuid.uuid4())})
        self.assertEqual(len(res.json()["data"]), 0)

        res = self.client.get("/audit/logs/", {"status_code": "200"})
        self.assertEqual(len(res.json()["data"]), 2)

        res = self.client.get("/audit/logs/", {"http_method": "GET"})
        self.assertEqual(len(res.json()["data"]), 1)

        res = self.client.get("/audit/logs/", {"http_method": "POST"})
        self.assertEqual(len(res.json()["data"]), 2)

        res = self.client.get("/audit/logs/", {"organization": str(self.location.id)})
        self.assertEqual(len(res.json()["data"]), 1)
        self.assertEqual(res.json()["data"][0]["request_id"], str(self.rid))

        res = self.client.get("/audit/logs/", {"organization": "none"})
        ids = {r["request_id"] for r in res.json()["data"]}
        self.assertEqual(ids, {str(self.no_org_rid), str(self.anon_rid)})

        res = self.client.get("/audit/logs/", {"organization": "no_org"})
        self.assertEqual(len(res.json()["data"]), 2)

        res = self.client.get("/audit/logs/", {"include_superadmin": "false"})
        ids = {r["request_id"] for r in res.json()["data"]}
        self.assertNotIn(str(self.sa_rid), ids)

        res = self.client.get("/audit/logs/", {"include_superadmin": "true"})
        ids = {r["request_id"] for r in res.json()["data"]}
        self.assertIn(str(self.sa_rid), ids)
        self.assertEqual(len(res.json()["data"]), 4)

        res = self.client.get("/audit/logs/", {"superadmin_logs": "include"})
        ids = {r["request_id"] for r in res.json()["data"]}
        self.assertIn(str(self.sa_rid), ids)

    def test_list_timezone_converts_created_at(self):
        """created_at is returned in the browser/client timezone wall clock."""
        fixed = timezone.make_aware(datetime(2026, 12, 3, 10, 30, 0), ZoneInfo("UTC"))
        self.log.created_at = fixed
        self.log.save(update_fields=["created_at"])
        self.client.force_authenticate(user=self.super_admin)
        res = self.client.get(
            "/audit/logs/",
            {"request_id": str(self.rid), "timezone": "Asia/Kolkata"},
            HTTP_X_TIMEZONE="Asia/Kolkata",
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        body = res.json()
        self.assertEqual(body["timezone"], "Asia/Kolkata")
        created = body["data"][0]["created_at"]
        # 10:30 UTC → 16:00 IST
        self.assertTrue(created.startswith("2026-12-03T16:00:00"))
        self.assertIn("+05:30", created)

    def test_list_date_filter_browser_offset_to_utc(self):
        """Browser-offset date_from/date_to are converted to UTC for DB filter."""
        # 2026-12-03 16:00 IST == 10:30 UTC
        fixed = timezone.make_aware(datetime(2026, 12, 3, 10, 30, 0), ZoneInfo("UTC"))
        self.log.created_at = fixed
        self.log.save(update_fields=["created_at"])
        self.client.force_authenticate(user=self.super_admin)

        # Window that includes the event in IST
        res = self.client.get(
            "/audit/logs/",
            {
                "request_id": str(self.rid),
                "timezone": "Asia/Kolkata",
                "date_from": "2026-12-03T15:00:00+05:30",
                "date_to": "2026-12-03T17:00:00+05:30",
            },
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(len(res.json()["data"]), 1)

        # Window after the event in IST → empty
        res = self.client.get(
            "/audit/logs/",
            {
                "request_id": str(self.rid),
                "timezone": "Asia/Kolkata",
                "date_from": "2026-12-03T16:30:00+05:30",
                "date_to": "2026-12-03T18:00:00+05:30",
            },
        )
        self.assertEqual(len(res.json()["data"]), 0)

    def test_list_returns_full_endpoint_string(self):
        """API list returns full endpoint; UI truncates for display only."""
        long_endpoint = "/support/tickets/?status=open&assignee=emp-1&q=" + ("x" * 80)
        self.log.endpoint = long_endpoint[:512]
        self.log.save(update_fields=["endpoint"])
        self.client.force_authenticate(user=self.super_admin)
        res = self.client.get("/audit/logs/", {"request_id": str(self.rid)})
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        row = res.json()["data"][0]
        self.assertEqual(row["endpoint"], self.log.endpoint)
        self.assertIn("?", row["endpoint"])

    def test_detail_ok(self):
        self.client.force_authenticate(user=self.super_admin)
        res = self.client.get(
            f"/audit/logs/{self.rid}/",
            HTTP_X_TIMEZONE="Asia/Kolkata",
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        body = res.json()
        self.assertEqual(body["timezone"], "Asia/Kolkata")
        data = body["data"]
        self.assertEqual(data["request_payload"], {"q": "x"})
        self.assertEqual(data["response_payload"], {"status": "success"})
        self.assertEqual(data["employee_code"], "EMP-1001")
        self.assertEqual(data["user"]["employee_code"], "EMP-1001")
        self.assertEqual(data["organization"]["name"], "Org Alpha")
        self.assertEqual(len(data["debug_steps"]), 1)
        self.assertEqual(data["debug_steps"][0]["message"], "listed tickets")
        self.assertEqual(data["device"]["device_id"], "web-dev-1")
        self.assertIn("+05:30", data["created_at"] or "")
        self.assertIn("+05:30", data["debug_steps"][0]["created_at"] or "")

    def test_detail_not_found(self):
        self.client.force_authenticate(user=self.super_admin)
        res = self.client.get(f"/audit/logs/{uuid.uuid4()}/")
        self.assertEqual(res.status_code, status.HTTP_404_NOT_FOUND)

    def test_detail_forbidden_for_support(self):
        self.client.force_authenticate(user=self.support_user)
        res = self.client.get(f"/audit/logs/{self.rid}/")
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
