import uuid
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient, APITestCase

from audit.models import ApiAuditLog, ExecutionDebugLog, UserDevice


User = get_user_model()


class AuditLogApiTests(APITestCase):
    def setUp(self):
        self.client = APIClient()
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
        self.assertEqual(len(body["data"]), 1)
        row = body["data"][0]
        self.assertEqual(row["request_id"], str(self.rid))
        self.assertEqual(row["http_method"], "GET")
        self.assertEqual(row["employee_code"], "EMP-1001")
        self.assertEqual(row["user"]["employee_code"], "EMP-1001")
        self.assertNotIn("request_payload", row)
        self.assertIn("pagination", body)
        self.assertIn("audit_logging_enabled", body)

    def test_list_filters(self):
        self.client.force_authenticate(user=self.super_admin)
        res = self.client.get("/audit/logs/", {"status_code": "2xx", "client_type": "web"})
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(len(res.json()["data"]), 1)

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
        self.assertEqual(len(res.json()["data"]), 1)

        res = self.client.get("/audit/logs/", {"http_method": "GET"})
        self.assertEqual(len(res.json()["data"]), 1)

        res = self.client.get("/audit/logs/", {"http_method": "POST"})
        self.assertEqual(len(res.json()["data"]), 0)

    def test_list_returns_full_endpoint_string(self):
        """API list returns full endpoint; UI truncates for display only."""
        long_endpoint = "/support/tickets/?status=open&assignee=emp-1&q=" + ("x" * 80)
        self.log.endpoint = long_endpoint[:512]
        self.log.save(update_fields=["endpoint"])
        self.client.force_authenticate(user=self.super_admin)
        res = self.client.get("/audit/logs/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        row = res.json()["data"][0]
        self.assertEqual(row["endpoint"], self.log.endpoint)
        self.assertIn("?", row["endpoint"])

    def test_detail_ok(self):
        self.client.force_authenticate(user=self.super_admin)
        res = self.client.get(f"/audit/logs/{self.rid}/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        data = res.json()["data"]
        self.assertEqual(data["request_payload"], {"q": "x"})
        self.assertEqual(data["response_payload"], {"status": "success"})
        self.assertEqual(data["employee_code"], "EMP-1001")
        self.assertEqual(data["user"]["employee_code"], "EMP-1001")
        self.assertEqual(len(data["debug_steps"]), 1)
        self.assertEqual(data["debug_steps"][0]["message"], "listed tickets")
        self.assertEqual(data["device"]["device_id"], "web-dev-1")

    def test_detail_not_found(self):
        self.client.force_authenticate(user=self.super_admin)
        res = self.client.get(f"/audit/logs/{uuid.uuid4()}/")
        self.assertEqual(res.status_code, status.HTTP_404_NOT_FOUND)

    def test_detail_forbidden_for_support(self):
        self.client.force_authenticate(user=self.support_user)
        res = self.client.get(f"/audit/logs/{self.rid}/")
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
