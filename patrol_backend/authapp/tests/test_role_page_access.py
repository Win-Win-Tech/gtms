"""Phase 1 & Phase 2 tests for Role.page_access storage, API payload, cascade, ceiling, and validation."""

import uuid
from unittest.mock import patch

from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.exceptions import PermissionDenied
from rest_framework.test import APIClient, APITestCase

from authapp.models import Role, UserSite
from authapp.permission_catalog import (
    has_detailed_permission,
    require_detailed_permission,
)
from authapp.views import RoleViewSet
from scheduler.models import Location, LocationSite

User = get_user_model()


class RolePageAccessTests(APITestCase):
    def setUp(self):
        audit_patch = patch("audit.middleware._enqueue_persist", return_value=None)
        audit_patch.start()
        self.addCleanup(audit_patch.stop)
        self.client = APIClient()
        self.password = "StrongPass123!"
        self.org = Location.objects.create(name="Org Alpha", address="123 Main St")

        self.superadmin = User.objects.create_superuser(
            email=f"sa_{uuid.uuid4().hex[:6]}@example.com",
            password=self.password,
            name="Super Admin",
            role="superadmin",
        )
        self.org_admin = User.objects.create_user(
            email=f"oa_{uuid.uuid4().hex[:6]}@example.com",
            password=self.password,
            name="Org Admin",
            role="admin",
            location=self.org,
        )
        self.supervisor = User.objects.create_user(
            email=f"sup_{uuid.uuid4().hex[:6]}@example.com",
            password=self.password,
            name="Supervisor",
            role="supervisor",
            location=self.org,
        )

    def test_role_defaults_to_empty_page_access_and_login_refresh_mysites_return_it(self):
        role = Role.objects.create(
            name="supervisor",
            location=self.org,
            is_allow_webapp=True,
            is_allow_edit=True,
            is_allow_create=False,
            pages=["Dashboard", "Users"],
        )
        self.assertEqual(role.page_access, {})

        resp = self.client.post(
            "/auth/login/",
            {"email": self.supervisor.email, "password": self.password},
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        data = resp.data["data"]
        self.assertEqual(data["page_access"], {})
        self.assertEqual(data["permissions"], ["Dashboard", "Users"])

        refresh_resp = self.client.post(
            "/auth/refresh-token/",
            {"refresh_token": data["refresh"], "user_id": data["user_id"]},
            format="json",
        )
        self.assertEqual(refresh_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(refresh_resp.data["data"]["page_access"], {})

        self.client.force_authenticate(user=self.supervisor)
        sites_resp = self.client.get("/auth/v5/my-sites/")
        self.assertEqual(sites_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(sites_resp.data["data"]["page_access"], {})

    def test_detailed_role_create_strips_disallowed_flags_and_syncs_pages(self):
        self.client.force_authenticate(user=self.superadmin)
        payload = {
            "name": "auditor",
            "is_allow_webapp": True,
            "is_allow_edit": False,
            "is_allow_create": False,
            "pages": [],
            "page_access": {
                "Dashboard": {
                    "visible": True,
                    "tabs": {
                        "attendance_report": {
                            "visible": True,
                            "tabs": {
                                "attendance_report": {
                                    "visible": True,
                                    "actions": {
                                        "export": True,
                                        "mark_checkout": True,
                                        "add_punch": True,
                                    },
                                }
                            },
                        }
                    },
                },
                "Users": {
                    "visible": False,
                    "tabs": {
                        "user_list": {
                            "visible": True,
                            "actions": {"create": True},
                        }
                    },
                },
            },
        }
        resp = self.client.post(
            f"/auth/roles/?location_id={self.org.id}",
            payload,
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        data = resp.data
        self.assertEqual(data["pages"], ["Dashboard"])
        att_actions = data["page_access"]["Dashboard"]["tabs"]["attendance_report"]["tabs"][
            "attendance_report"
        ]["actions"]
        self.assertTrue(att_actions["export"])
        self.assertFalse(att_actions["mark_checkout"])
        self.assertFalse(att_actions["add_punch"])
        self.assertFalse(data["page_access"]["Users"]["tabs"]["user_list"]["visible"])

    def test_org_admin_ceiling_prevents_granting_higher_permissions(self):
        Role.objects.create(
            name="admin",
            location=self.org,
            is_allow_webapp=True,
            is_allow_edit=True,
            is_allow_create=True,
            pages=["Dashboard", "Role Management"],
            page_access={
                "Dashboard": {
                    "visible": True,
                    "tabs": {
                        "monthly_attendance": {
                            "visible": True,
                            "tabs": {
                                "attendance_summary": {
                                    "visible": True,
                                    "actions": {
                                        "export": True,
                                        "mark_present": True,
                                        "mark_weekoff": False,
                                    },
                                }
                            },
                        }
                    },
                },
                "Role Management": {
                    "visible": True,
                    "actions": {"add_role": True, "edit_role": True},
                },
            },
        )
        self.client.force_authenticate(user=self.org_admin)
        resp = self.client.post(
            "/auth/roles/",
            {
                "name": "shift_lead",
                "is_allow_webapp": True,
                "is_allow_edit": True,
                "is_allow_create": True,
                "page_access": {
                    "Dashboard": {
                        "visible": True,
                        "tabs": {
                            "monthly_attendance": {
                                "visible": True,
                                "tabs": {
                                    "attendance_summary": {
                                        "visible": True,
                                        "actions": {
                                            "export": True,
                                            "mark_present": True,
                                            "mark_weekoff": True,
                                        },
                                    }
                                },
                            }
                        },
                    },
                    "Users": {
                        "visible": True,
                        "tabs": {
                            "user_list": {
                                "visible": True,
                                "actions": {"create": True},
                            }
                        },
                    },
                },
            },
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        summary_actions = resp.data["page_access"]["Dashboard"]["tabs"]["monthly_attendance"][
            "tabs"
        ]["attendance_summary"]["actions"]
        self.assertTrue(summary_actions["mark_present"])
        self.assertFalse(summary_actions["mark_weekoff"])
        self.assertFalse(resp.data["page_access"]["Users"]["visible"])
        self.assertEqual(resp.data["pages"], ["Dashboard"])

    def test_role_management_detailed_action_enforcement(self):
        Role.objects.create(
            name="admin",
            location=self.org,
            is_allow_webapp=True,
            is_allow_edit=False,
            is_allow_create=False,
            pages=["Role Management"],
            page_access={
                "Role Management": {
                    "visible": True,
                    "actions": {"add_role": False, "edit_role": False},
                }
            },
        )
        existing_role = Role.objects.create(
            name="viewer",
            location=self.org,
            is_allow_webapp=True,
            pages=["Dashboard"],
        )
        self.client.force_authenticate(user=self.org_admin)
        create_resp = self.client.post(
            "/auth/roles/",
            {"name": "new_role", "is_allow_webapp": True, "pages": ["Dashboard"]},
            format="json",
        )
        self.assertEqual(create_resp.status_code, status.HTTP_403_FORBIDDEN)

        edit_resp = self.client.put(
            f"/auth/roles/{existing_role.id}/",
            {"name": "viewer", "is_allow_webapp": True, "pages": ["Dashboard"]},
            format="json",
        )
        self.assertEqual(edit_resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_global_role_signal_seed_cascade_and_admin_revocation(self):
        global_admin = Role.objects.create(
            name="admin",
            location=None,
            is_default=True,
            is_allow_webapp=True,
            is_allow_edit=True,
            is_allow_create=True,
            pages=["Dashboard", "Users"],
            page_access={
                "Dashboard": {"visible": True},
                "Users": {
                    "visible": True,
                    "tabs": {"user_list": {"visible": True, "actions": {"create": True}}},
                },
            },
        )
        global_role = Role.objects.create(
            name="patrol_lead",
            location=None,
            is_default=True,
            is_allow_webapp=True,
            is_allow_edit=True,
            is_allow_create=True,
            pages=["Dashboard", "Users"],
            page_access={
                "Dashboard": {"visible": True},
                "Users": {
                    "visible": True,
                    "tabs": {"user_list": {"visible": True, "actions": {"create": True}}},
                },
            },
        )
        copied = Role.objects.get(name="patrol_lead", location=self.org)
        self.assertTrue(copied.page_access["Users"]["visible"])

        fresh_org = Location.objects.create(name="Org Gamma", address="789 New Rd")
        Role.objects.filter(location=fresh_org).delete()
        RoleViewSet._ensure_location_roles(str(fresh_org.id))
        seeded = Role.objects.get(name="patrol_lead", location=fresh_org)
        self.assertTrue(seeded.page_access["Users"]["visible"])

        # Global update cascades page_access
        self.client.force_authenticate(user=self.superadmin)
        upd = self.client.put(
            f"/auth/roles/{global_role.id}/",
            {
                "name": "patrol_lead",
                "is_allow_webapp": True,
                "is_allow_edit": True,
                "is_allow_create": True,
                "page_access": {
                    "Dashboard": {"visible": True},
                    "Users": {
                        "visible": True,
                        "tabs": {"user_list": {"visible": True, "actions": {"create": True}}},
                    },
                    "Live Tracking": {"visible": True, "actions": {"view_history": True}},
                },
            },
            format="json",
        )
        self.assertEqual(upd.status_code, status.HTTP_200_OK)
        copied.refresh_from_db()
        self.assertTrue(copied.page_access["Live Tracking"]["actions"]["view_history"])

        # Global admin revoking Users removes Users from patrol_lead
        revoke = self.client.put(
            f"/auth/roles/{global_admin.id}/",
            {
                "name": "admin",
                "is_allow_webapp": True,
                "is_allow_edit": True,
                "is_allow_create": True,
                "page_access": {"Dashboard": {"visible": True}},
            },
            format="json",
        )
        self.assertEqual(revoke.status_code, status.HTTP_200_OK)
        copied.refresh_from_db()
        self.assertFalse(copied.page_access["Users"]["visible"])
        self.assertNotIn("Users", copied.pages)

    def test_detailed_permission_helper_legacy_vs_detailed_and_sub_super_admin(self):
        Role.objects.create(
            name="supervisor",
            location=self.org,
            is_allow_webapp=True,
            is_allow_edit=False,
            is_allow_create=False,
            pages=["Dashboard"],
            page_access={},
        )
        self.assertTrue(
            has_detailed_permission(
                self.supervisor,
                "Dashboard",
                tab="monthly_attendance",
                nested_tab="attendance_summary",
                action="mark_weekoff",
            )
        )

        role = Role.objects.get(name="supervisor", location=self.org)
        role.page_access = {
            "Dashboard": {
                "visible": True,
                "tabs": {
                    "monthly_attendance": {
                        "visible": True,
                        "tabs": {
                            "attendance_summary": {
                                "visible": True,
                                "actions": {
                                    "mark_present": True,
                                    "mark_weekoff": False,
                                },
                            }
                        },
                    }
                },
            }
        }
        role.save()

        self.assertTrue(
            has_detailed_permission(
                self.supervisor,
                "Dashboard",
                tab="monthly_attendance",
                nested_tab="attendance_summary",
                action="mark_present",
            )
        )
        self.assertFalse(
            has_detailed_permission(
                self.supervisor,
                "Dashboard",
                tab="monthly_attendance",
                nested_tab="attendance_summary",
                action="mark_weekoff",
            )
        )

        class DummyReq:
            def __init__(self, u):
                self.user = u

        with self.assertRaises(PermissionDenied):
            require_detailed_permission(
                DummyReq(self.supervisor),
                "Dashboard",
                tab="monthly_attendance",
                nested_tab="attendance_summary",
                action="mark_weekoff",
            )

        sub_sa = User.objects.create_user(
            email=f"ssa_{uuid.uuid4().hex[:6]}@example.com",
            password=self.password,
            name="Sub Super Admin",
            role="sub_super_admin",
        )
        self.assertFalse(
            has_detailed_permission(
                sub_sa,
                "Dashboard",
                tab="monthly_attendance",
                nested_tab="attendance_summary",
                action="mark_present",
            )
        )
        self.assertFalse(has_detailed_permission(sub_sa, "Role Management", action="edit_role"))
        self.assertTrue(has_detailed_permission(sub_sa, "Users", tab="user_list", action="create"))

    def test_sub_super_admin_dashboard_view_allowed_and_write_blocked(self):
        sub_sa = User.objects.create_user(
            email=f"ssa_{uuid.uuid4().hex[:6]}@example.com",
            password=self.password,
            name="Sub Super Admin",
            role="sub_super_admin",
        )
        self.client.force_authenticate(user=sub_sa)
        export_resp = self.client.get("/dashboard/api/attendance/export_v5/")
        self.assertNotEqual(export_resp.status_code, status.HTTP_403_FORBIDDEN)

        cell_resp = self.client.post(
            "/dashboard/attendance/monthly-cell-action_v5/",
            {"action": "mark_present"},
            format="json",
        )
        self.assertEqual(cell_resp.status_code, status.HTTP_403_FORBIDDEN)

        weekoff_resp = self.client.post(
            "/dashboard/attendance/bulk-weekoff_v5/",
            {},
            format="json",
        )
        self.assertEqual(weekoff_resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_phase_3_to_5_detailed_vs_legacy_api_enforcement(self):
        role = Role.objects.create(
            name="supervisor",
            location=self.org,
            is_allow_webapp=True,
            is_allow_edit=True,
            is_allow_create=True,
            pages=["Dashboard", "Users", "Organization", "Visitor", "Payslip", "Incident", "Support Tickets", "Settings", "Report Email"],
            page_access={},
        )
        self.client.force_authenticate(user=self.supervisor)

        # Legacy mode (page_access == {}) must not trigger detailed 403 blocks.
        legacy_checks = [
            ("/dashboard/api/attendance/export_v5/", self.client.get("/dashboard/api/attendance/export_v5/")),
            ("/scheduler/vendors/", self.client.post("/scheduler/vendors/", {}, format="json")),
            ("/visitors/v5/reports/vehicle-movement/export/", self.client.get("/visitors/v5/reports/vehicle-movement/export/")),
            ("/incident/v5/dashboard/export-excel/", self.client.get(f"/incident/v5/dashboard/export-excel/?location_id={self.org.id}")),
            ("/support/tickets/", self.client.post("/support/tickets/", {}, format="json")),
            ("/scheduler/site-settings/labour-law/", self.client.put("/scheduler/site-settings/labour-law/", {}, format="json")),
            ("/scheduler/site-settings/values/", self.client.put("/scheduler/site-settings/values/", {}, format="json")),
        ]
        for path_url, resp in legacy_checks:
            self.assertNotEqual(
                resp.status_code,
                status.HTTP_403_FORBIDDEN,
                f"Unexpected 403 in legacy mode on {path_url}: {getattr(resp, 'data', resp.status_code)}",
            )

        # Detailed mode blocks unchecked actions cleanly with 403.
        role.page_access = {
            "Dashboard": {
                "visible": True,
                "tabs": {
                    "attendance_report": {
                        "visible": True,
                        "tabs": {
                            "attendance_report": {
                                "visible": True,
                                "actions": {"export": False},
                            }
                        },
                    },
                    "monthly_attendance": {
                        "visible": True,
                        "tabs": {
                            "attendance_summary": {
                                "visible": True,
                                "actions": {"mark_present": False},
                            }
                        },
                    },
                },
            },
            "Users": {"visible": True, "tabs": {"user_list": {"visible": True, "actions": {"create": False}}}},
            "Organization": {"visible": True, "tabs": {"vendors": {"visible": True, "actions": {"create": False}}}},
            "Visitor": {"visible": True, "tabs": {"vehicle_movement": {"visible": True, "actions": {"export": False}}}},
            "Incident": {"visible": True, "tabs": {"incidents": {"visible": True, "actions": {"export": False}}}},
            "Support Tickets": {"visible": True, "tabs": {"tickets": {"visible": True, "actions": {"raise_ticket": False}}}},
            "Settings": {"visible": True, "actions": {"save_labour_law_limits": False, "save_boundary_settings": False}},
        }
        role.save()

        blocked_checks = [
            ("/dashboard/api/attendance/export_v5/", self.client.get("/dashboard/api/attendance/export_v5/")),
            ("/dashboard/attendance/monthly-cell-action_v5/", self.client.post("/dashboard/attendance/monthly-cell-action_v5/", {"action": "mark_present"}, format="json")),
            ("/auth/v5/users/", self.client.post("/auth/v5/users/", {}, format="json")),
            ("/scheduler/vendors/", self.client.post("/scheduler/vendors/", {"name": "Vendor X", "location": str(self.org.id)}, format="json")),
            ("/visitors/v5/reports/vehicle-movement/export/", self.client.get("/visitors/v5/reports/vehicle-movement/export/")),
            ("/incident/v5/dashboard/export-excel/", self.client.get(f"/incident/v5/dashboard/export-excel/?location_id={self.org.id}")),
            ("/support/tickets/", self.client.post("/support/tickets/", {}, format="json")),
            ("/scheduler/site-settings/labour-law/", self.client.put("/scheduler/site-settings/labour-law/", {"location_id": str(self.org.id), "labour_law_limit_enabled": False}, format="json")),
            (
                "/scheduler/site-settings/values/",
                self.client.put(
                    "/scheduler/site-settings/values/",
                    {"location_id": str(self.org.id), "items": [{"key": "boundary_exit_buffer_m", "value": "15"}]},
                    format="json",
                ),
            ),
        ]
        for path_url, resp in blocked_checks:
            self.assertEqual(
                resp.status_code,
                status.HTTP_403_FORBIDDEN,
                f"Expected 403 for {path_url}, got {resp.status_code}: {getattr(resp, 'data', '')}",
            )

        # Grant those actions in detailed mode and verify requests pass permission checks.
        role.page_access["Dashboard"]["tabs"]["attendance_report"]["tabs"]["attendance_report"]["actions"]["export"] = True
        role.page_access["Users"]["tabs"]["user_list"]["actions"]["create"] = True
        role.page_access["Organization"]["tabs"]["vendors"]["actions"]["create"] = True
        role.page_access["Visitor"]["tabs"]["vehicle_movement"]["actions"]["export"] = True
        role.page_access["Incident"]["tabs"]["incidents"]["actions"]["export"] = True
        role.page_access["Support Tickets"]["tabs"]["tickets"]["actions"]["raise_ticket"] = True
        role.page_access["Settings"]["actions"]["save_labour_law_limits"] = True
        role.page_access["Settings"]["actions"]["save_boundary_settings"] = True
        role.save()

        allowed_checks = [
            ("/dashboard/api/attendance/export_v5/", self.client.get("/dashboard/api/attendance/export_v5/")),
            ("/auth/v5/users/", self.client.post("/auth/v5/users/", {}, format="json")),
            ("/scheduler/vendors/", self.client.post("/scheduler/vendors/", {"name": "Vendor X", "location": str(self.org.id)}, format="json")),
            ("/visitors/v5/reports/vehicle-movement/export/", self.client.get("/visitors/v5/reports/vehicle-movement/export/")),
            ("/incident/v5/dashboard/export-excel/", self.client.get(f"/incident/v5/dashboard/export-excel/?location_id={self.org.id}")),
            ("/support/tickets/", self.client.post("/support/tickets/", {}, format="json")),
            ("/scheduler/site-settings/labour-law/", self.client.put("/scheduler/site-settings/labour-law/", {"location_id": str(self.org.id), "labour_law_limit_enabled": False}, format="json")),
            (
                "/scheduler/site-settings/values/",
                self.client.put(
                    "/scheduler/site-settings/values/",
                    {"location_id": str(self.org.id), "items": [{"key": "boundary_exit_buffer_m", "value": "15", "unit": "m"}]},
                    format="json",
                ),
            ),
        ]
        for path_url, resp in allowed_checks:
            self.assertNotEqual(
                resp.status_code,
                status.HTTP_403_FORBIDDEN,
                f"Unexpected 403 on {path_url}: {getattr(resp, 'data', resp.status_code)}",
            )

        # Report Email & Payslip endpoints use admin/SO/FO role checks alongside detailed permissions.
        admin_role = Role.objects.create(
            name="admin",
            location=self.org,
            is_allow_webapp=True,
            is_allow_edit=True,
            is_allow_create=True,
            pages=["Payslip", "Report Email"],
            page_access={},
        )
        self.client.force_authenticate(user=self.org_admin)
        self.assertNotEqual(
            self.client.post("/payslip/v5/payroll-profiles/", {}, format="json").status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertNotEqual(
            self.client.patch(
                f"/reports/email-config/?location_id={self.org.id}",
                {"is_enabled": False},
                format="json",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        admin_role.page_access = {
            "Payslip": {
                "visible": True,
                "tabs": {"payroll_profiles": {"visible": True, "actions": {"create": False}}},
            },
            "Report Email": {
                "visible": True,
                "actions": {
                    "save_changes": True,
                    "auto_email_switch": False,
                    "test_send": False,
                },
            },
        }
        admin_role.save()
        self.assertEqual(
            self.client.post("/payslip/v5/payroll-profiles/", {}, format="json").status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.patch(
                f"/reports/email-config/?location_id={self.org.id}",
                {"is_enabled": True},
                format="json",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.post(
                f"/reports/email-config/test-send/?location_id={self.org.id}",
                {},
                format="json",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        admin_role.page_access["Payslip"]["tabs"]["payroll_profiles"]["actions"]["create"] = True
        admin_role.page_access["Report Email"]["actions"]["auto_email_switch"] = True
        admin_role.page_access["Report Email"]["actions"]["test_send"] = True
        admin_role.save()
        self.assertNotEqual(
            self.client.post("/payslip/v5/payroll-profiles/", {}, format="json").status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertNotEqual(
            self.client.patch(
                f"/reports/email-config/?location_id={self.org.id}",
                {"is_enabled": True},
                format="json",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertNotEqual(
            self.client.post(
                f"/reports/email-config/test-send/?location_id={self.org.id}",
                {},
                format="json",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_monthly_location_summary_excel_v5_detailed_vs_legacy_and_sub_super_admin(self):
        url = f"/scheduler/v5/assignments/v5/monthly-location-summary-excel/{self.org.id}/2026/12/"
        role = Role.objects.create(
            name="supervisor",
            location=self.org,
            is_allow_webapp=True,
            is_allow_edit=False,
            is_allow_create=False,
            pages=["Dashboard"],
            page_access={},
        )
        self.client.force_authenticate(user=self.supervisor)
        self.assertNotEqual(self.client.get(url).status_code, status.HTTP_403_FORBIDDEN)

        role.page_access = {
            "Dashboard": {
                "visible": True,
                "tabs": {
                    "monthly_location": {
                        "visible": True,
                        "actions": {"export": False},
                    }
                },
            }
        }
        role.save()
        self.assertEqual(self.client.get(url).status_code, status.HTTP_403_FORBIDDEN)

        role.page_access["Dashboard"]["tabs"]["monthly_location"] = {
            "visible": False,
            "actions": {"export": True},
        }
        role.save()
        self.assertEqual(self.client.get(url).status_code, status.HTTP_403_FORBIDDEN)

        role.page_access["Dashboard"]["tabs"]["monthly_location"] = {
            "visible": True,
            "actions": {"export": True},
        }
        role.save()
        self.assertNotEqual(self.client.get(url).status_code, status.HTTP_403_FORBIDDEN)

        sub_sa = User.objects.create_user(
            email=f"ssa_ml_{uuid.uuid4().hex[:6]}@example.com",
            password=self.password,
            name="Sub Super Admin",
            role="sub_super_admin",
        )
        self.client.force_authenticate(user=sub_sa)
        self.assertNotEqual(self.client.get(url).status_code, status.HTTP_403_FORBIDDEN)

    def test_livetracking_history_detailed_vs_legacy_enforcement(self):
        url = f"/livetracking/history/?user_id={self.supervisor.id}"
        role = Role.objects.create(
            name="supervisor",
            location=self.org,
            is_allow_webapp=True,
            is_allow_edit=False,
            is_allow_create=False,
            pages=["Live Tracking"],
            page_access={},
        )
        self.client.force_authenticate(user=self.supervisor)
        self.assertNotEqual(self.client.get(url).status_code, status.HTTP_403_FORBIDDEN)

        role.page_access = {
            "Live Tracking": {
                "visible": True,
                "actions": {"view_history": False},
            }
        }
        role.save()
        self.assertEqual(self.client.get(url).status_code, status.HTTP_403_FORBIDDEN)

        role.page_access["Live Tracking"]["actions"]["view_history"] = True
        role.save()
        self.assertNotEqual(self.client.get(url).status_code, status.HTTP_403_FORBIDDEN)

    def test_site_camera_replace_anpr_geometry_detailed_permission_and_org_access(self):
        site = LocationSite.objects.create(
            location=self.org,
            name="Main Gate",
            latitude=12.9716,
            longitude=77.5946,
        )
        unassigned_site = LocationSite.objects.create(
            location=self.org,
            name="Unassigned Gate",
            latitude=12.9720,
            longitude=77.5950,
        )
        other_org = Location.objects.create(name="Org Beta", address="456 Side St")
        other_site = LocationSite.objects.create(
            location=other_org,
            name="Other Org Gate",
            latitude=13.0827,
            longitude=80.2707,
        )
        UserSite.objects.create(user=self.supervisor, site=site)

        sup_role = Role.objects.create(
            name="supervisor",
            location=self.org,
            is_allow_webapp=True,
            is_allow_edit=True,
            is_allow_create=False,
            pages=["Visitor"],
            page_access={},
        )
        Role.objects.create(
            name="admin",
            location=self.org,
            is_allow_webapp=True,
            is_allow_edit=True,
            is_allow_create=True,
            pages=["Organization", "Visitor"],
            page_access={},
        )

        payload = {
            "cameras": [
                {
                    "name": "Gate Cam",
                    "rtsp_url": "rtsp://192.168.1.10/stream",
                    "is_enabled": False,
                }
            ]
        }

        # Legacy mode still requires org admin / superuser.
        self.client.force_authenticate(user=self.supervisor)
        self.assertEqual(
            self.client.put(f"/scheduler/sites/{site.id}/cameras/", payload, format="json").status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.client.force_authenticate(user=self.org_admin)
        self.assertEqual(
            self.client.put(f"/scheduler/sites/{site.id}/cameras/", {"cameras": []}, format="json").status_code,
            status.HTTP_200_OK,
        )

        # Detailed mode blocks when anpr_geometry is False.
        self.client.force_authenticate(user=self.supervisor)
        sup_role.page_access = {
            "Visitor": {
                "visible": True,
                "tabs": {
                    "cctv_live": {
                        "visible": True,
                        "actions": {"anpr_geometry": False},
                    }
                },
            }
        }
        sup_role.save()
        self.assertEqual(
            self.client.put(f"/scheduler/sites/{site.id}/cameras/", payload, format="json").status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Detailed mode allows non-admin with Visitor -> cctv_live -> anpr_geometry=True on allowed site.
        sup_role.page_access["Visitor"]["tabs"]["cctv_live"]["actions"]["anpr_geometry"] = True
        sup_role.save()
        resp = self.client.put(f"/scheduler/sites/{site.id}/cameras/", payload, format="json")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

        # Org and site access remain enforced in detailed mode.
        self.assertEqual(
            self.client.put(f"/scheduler/sites/{other_site.id}/cameras/", payload, format="json").status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.put(f"/scheduler/sites/{unassigned_site.id}/cameras/", payload, format="json").status_code,
            status.HTTP_403_FORBIDDEN,
        )

