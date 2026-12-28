import uuid
from unittest.mock import patch

from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APIClient, APITestCase

from authapp.models import Role
from authapp.permission_catalog import actor_can_use_dashboard_ops
from scheduler.models import Location

User = get_user_model()


def _bulk_page_access(*, assign_shift=True, mark_weekoff=True, tab_visible=True):
    return {
        "Dashboard": {
            "visible": True,
            "tabs": {
                "attendance_report": {
                    "visible": True,
                    "tabs": {
                        "bulk_attendance_entry": {
                            "visible": tab_visible,
                            "actions": {
                                "select_rows": True,
                                "assign_shift": assign_shift,
                                "mark_weekoff": mark_weekoff,
                            },
                        }
                    },
                }
            },
        }
    }


class BulkEntryRoleAccessTests(APITestCase):
    def setUp(self):
        audit_patch = patch("audit.middleware._enqueue_persist", return_value=None)
        audit_patch.start()
        self.addCleanup(audit_patch.stop)
        self.client = APIClient()
        self.password = "StrongPass123!"
        self.org = Location.objects.create(name="Org Bulk", address="1 Test St")
        self.ops_role = Role.objects.create(
            name="dps ops",
            location=self.org,
            is_allow_webapp=True,
            is_allow_edit=True,
            is_allow_create=True,
            pages=["Dashboard"],
            page_access=_bulk_page_access(),
        )
        self.ops_user = User.objects.create_user(
            email=f"ops_{uuid.uuid4().hex[:6]}@example.com",
            password=self.password,
            name="DPS Ops",
            role="dps ops",
            location=self.org,
        )
        self.guard = User.objects.create_user(
            email=f"guard_{uuid.uuid4().hex[:6]}@example.com",
            password=self.password,
            name="Guard One",
            role="guard",
            location=self.org,
            employee_code="G001",
        )

    def test_custom_role_with_bulk_tab_can_list_candidates(self):
        self.client.force_authenticate(user=self.ops_user)
        resp = self.client.get(
            "/dashboard/attendance/v5/bulk-entry-candidates/",
            {"date": "2026-12-28", "location_id": str(self.org.id)},
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        listed_ids = {
            row.get("user_id")
            for key in ("no_shift", "shift_no_checkin", "weekoff")
            for row in (resp.data.get(key) or [])
        }
        self.assertIn(str(self.guard.id), listed_ids)

    def test_custom_role_without_bulk_tab_is_denied(self):
        self.ops_role.page_access = _bulk_page_access(tab_visible=False)
        self.ops_role.save()
        self.client.force_authenticate(user=self.ops_user)
        resp = self.client.get(
            "/dashboard/attendance/v5/bulk-entry-candidates/",
            {"date": "2026-12-28", "location_id": str(self.org.id)},
        )
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_guard_without_dashboard_page_is_denied(self):
        Role.objects.create(
            name="guard",
            location=self.org,
            is_allow_webapp=False,
            pages=[],
        )
        self.client.force_authenticate(user=self.guard)
        resp = self.client.get(
            "/dashboard/attendance/v5/bulk-entry-candidates/",
            {"date": "2026-12-28", "location_id": str(self.org.id)},
        )
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_assign_shift_requires_create_action(self):
        self.assertTrue(
            actor_can_use_dashboard_ops(
                self.ops_user,
                tab="attendance_report",
                nested_tab="bulk_attendance_entry",
                action="assign_shift",
            )
        )
        self.ops_role.page_access = _bulk_page_access(assign_shift=False)
        self.ops_role.save()
        self.assertFalse(
            actor_can_use_dashboard_ops(
                self.ops_user,
                tab="attendance_report",
                nested_tab="bulk_attendance_entry",
                action="assign_shift",
            )
        )
        self.client.force_authenticate(user=self.ops_user)
        resp = self.client.post(
            "/dashboard/attendance/bulk-entry_v5/",
            {
                "date": "2026-12-28",
                "location_id": str(self.org.id),
                "user_ids": [str(self.guard.id)],
                "shift_id": str(uuid.uuid4()),
                "checkin_time": "2026-12-28T09:00:00",
                "reason": "test",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
