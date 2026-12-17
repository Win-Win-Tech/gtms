"""Tests for Attendance Report role column visibility (UI/Excel/PDF) and Direct Regularisation audit trails."""

from datetime import date, datetime, time, timedelta
from io import BytesIO
import uuid
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.utils import timezone
from openpyxl import load_workbook
import pytz
from rest_framework import status
from rest_framework.test import APIClient, APITestCase

from authapp.models import Role, RoleReportColumnConfig
from dashboard.models import (
    AttendanceCheckin,
    AttendanceWeekOff,
    CheckInLog,
)
from scheduler.models import Assignment, Location, LocationSite, Shift

User = get_user_model()

SIMPLIFIED_7_COLUMNS = {
    "date": True,
    "location": False,
    "site": False,
    "name": True,
    "emp_code": True,
    "designation": True,
    "vendor": False,
    "shift": False,
    "checkin_time": True,
    "checkout_time": True,
    "count": False,
    "duration": True,
    "status": False,
    "live_state": False,
    "media": False,
    "sessions": False,
    "regularised": False,
}


class AttendanceColumnsAndRegularisationTests(APITestCase):
    def setUp(self):
        audit_patch = patch("audit.middleware._enqueue_persist", return_value=None)
        audit_patch.start()
        self.addCleanup(audit_patch.stop)

        self.client = APIClient()
        self.password = "StrongPass123!"
        self.org = Location.objects.create(
            name="Org Simplified", address="100 Main St", latitude=12.97, longitude=77.59
        )
        self.other_org = Location.objects.create(name="Org Other", address="200 Main St")
        self.site = LocationSite.objects.create(
            location=self.org, name="Site A", latitude=12.97, longitude=77.59
        )
        self.shift = Shift.objects.create(
            location=self.org,
            name="Day Shift",
            start_time=time(9, 0),
            end_time=time(18, 0),
        )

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
            all_org_sites=True,
        )
        self.other_admin = User.objects.create_user(
            email=f"oth_{uuid.uuid4().hex[:6]}@example.com",
            password=self.password,
            name="Other Org Admin",
            role="admin",
            location=self.other_org,
            all_org_sites=True,
        )
        self.guard = User.objects.create_user(
            email=f"grd_{uuid.uuid4().hex[:6]}@example.com",
            password=self.password,
            name="Guard One",
            role="guard",
            employee_code="EMP-101",
            location=self.org,
            all_org_sites=True,
        )

        self.role_admin = Role.objects.create(
            name="admin",
            location=self.org,
            is_allow_webapp=True,
            is_allow_edit=True,
            is_allow_create=True,
            pages=["Dashboard", "Users", "Organization", "Role Management"],
            page_access={},
        )

        self.day1 = date(2026, 12, 10)
        self.day2 = date(2026, 12, 11)
        ist = pytz.timezone("Asia/Kolkata")
        self.t1_in = ist.localize(datetime(2026, 12, 10, 9, 0)).astimezone(pytz.UTC)
        self.t1_out = ist.localize(datetime(2026, 12, 10, 18, 0)).astimezone(pytz.UTC)
        self.t2_in = ist.localize(datetime(2026, 12, 11, 9, 5)).astimezone(pytz.UTC)
        self.t2_out = ist.localize(datetime(2026, 12, 11, 18, 5)).astimezone(pytz.UTC)

        self.asg = Assignment.objects.create(
            guard=self.guard,
            shift=self.shift,
            location=self.org,
            start_date=self.day1,
            end_date=self.day2,
            created_by=self.superadmin,
            modified_by=self.superadmin,
        )
        self.att1 = AttendanceCheckin.objects.create(
            guard=self.guard,
            assignment=self.asg,
            shift=self.shift,
            org_location=self.org,
            site=self.site,
            shift_date=self.day1,
            checkin_time=self.t1_in,
            checkout_time=self.t1_out,
            last_checkin_time=self.t1_in,
            last_checkout_time=self.t1_out,
            duration_minutes=540,
            checkin_count=1,
            checkout_count=1,
            pa_status="P",
            created_by=self.guard,
            modified_by=self.guard,
        )
        self.att1_in_log = CheckInLog.objects.create(
            guard=self.guard,
            assignment=self.asg,
            shift=self.shift,
            org_location=self.org,
            site=self.site,
            type="checkin",
            latitude=12.97,
            longitude=77.59,
            created_by=self.guard,
        )
        CheckInLog.objects.filter(id=self.att1_in_log.id).update(timestamp=self.t1_in)
        self.att1_out_log = CheckInLog.objects.create(
            guard=self.guard,
            assignment=self.asg,
            shift=self.shift,
            org_location=self.org,
            site=self.site,
            type="checkout",
            latitude=12.97,
            longitude=77.59,
            created_by=self.guard,
        )
        CheckInLog.objects.filter(id=self.att1_out_log.id).update(timestamp=self.t1_out)

        self.att2 = AttendanceCheckin.objects.create(
            guard=self.guard,
            assignment=self.asg,
            shift=self.shift,
            org_location=self.org,
            site=self.site,
            shift_date=self.day2,
            checkin_time=self.t2_in,
            checkout_time=self.t2_out,
            last_checkin_time=self.t2_in,
            last_checkout_time=self.t2_out,
            duration_minutes=540,
            checkin_count=1,
            checkout_count=1,
            pa_status="P",
            created_by=self.guard,
            modified_by=self.guard,
        )

    def test_role_column_visibility_excel_and_pdf_per_employee_per_day(self):
        # Legacy mode with no RoleReportColumnConfig exports exact default 16 Excel columns cleanly.
        self.client.force_authenticate(user=self.org_admin)
        legacy_xlsx = self.client.get(
            f"/dashboard/api/attendance/export_v5/?date_filter=custom&date_from=2026-12-10&date_to=2026-12-11&location_id={self.org.id}"
        )
        self.assertEqual(legacy_xlsx.status_code, status.HTTP_200_OK)
        wb_legacy = load_workbook(BytesIO(legacy_xlsx.content))
        headers_legacy = [c.value for c in wb_legacy.active[1]]
        self.assertEqual(len(headers_legacy), 16)
        self.assertEqual(wb_legacy.active.max_row, 3)  # header + 2 daily rows

        # Superadmin configures Simplified 7 columns in separate RoleReportColumnConfig via bulk-apply.
        supervisor_role = Role.objects.create(
            name="supervisor",
            location=self.org,
            is_allow_webapp=True,
            is_allow_edit=False,
            is_allow_create=False,
            pages=["Dashboard"],
            page_access={},
        )
        sup_user = User.objects.create_user(
            email=f"sup_{uuid.uuid4().hex[:6]}@example.com",
            password=self.password,
            name="Supervisor Col",
            role="supervisor",
            location=self.org,
            all_org_sites=True,
        )

        self.client.force_authenticate(user=self.superadmin)
        list_resp = self.client.get(
            f"/auth/report-columns/?location_id={self.org.id}&report_key=attendance_report"
        )
        self.assertEqual(list_resp.status_code, status.HTTP_200_OK)
        avail_keys = [c["key"] for c in list_resp.data["available_columns"]]
        self.assertIn("media", avail_keys)
        self.assertEqual(len(avail_keys), 17)

        apply_resp = self.client.post(
            f"/auth/report-columns/bulk-apply/?location_id={self.org.id}",
            {
                "report_key": "attendance_report",
                "role_ids": [supervisor_role.id],
                "enabled": True,
                "columns": SIMPLIFIED_7_COLUMNS,
            },
            format="json",
        )
        self.assertEqual(apply_resp.status_code, status.HTTP_200_OK)

        # Applying report columns leaves supervisor's legacy Role.page_access completely untouched!
        supervisor_role.refresh_from_db()
        self.assertEqual(supervisor_role.page_access, {})
        cfg = RoleReportColumnConfig.objects.get(role=supervisor_role, report_key="attendance_report")
        self.assertTrue(cfg.enabled)
        self.assertFalse(cfg.columns["media"])

        # Login / my-sites returns report_columns for supervisor while org_admin still sees all columns.
        self.client.force_authenticate(user=sup_user)
        sites_resp = self.client.get("/auth/v5/my-sites/")
        self.assertEqual(sites_resp.status_code, status.HTTP_200_OK)
        rc = sites_resp.data["data"]["report_columns"]["attendance_report"]
        self.assertTrue(rc["enabled"])
        self.assertFalse(rc["columns"]["media"])

        # Verify Excel for supervisor keeps strictly Simplified 7 headers & 1 row per employee per day.
        sim_xlsx = self.client.get(
            f"/dashboard/api/attendance/export_v5/?date_filter=custom&date_from=2026-12-10&date_to=2026-12-11&location_id={self.org.id}"
        )
        self.assertEqual(sim_xlsx.status_code, status.HTTP_200_OK)
        wb_sim = load_workbook(BytesIO(sim_xlsx.content))
        ws_sim = wb_sim.active
        headers_sim = [c.value for c in ws_sim[1]]
        self.assertEqual(
            headers_sim,
            [
                "Shift Date",
                "Name",
                "Emp Code",
                "Designation",
                "First Checkin",
                "Last Checkout",
                "Duration (HH:MM)",
            ],
        )
        self.assertEqual(ws_sim.max_row, 3)

        # Verify PDF export succeeds cleanly in simplified flat consolidated mode for supervisor.
        sim_pdf = self.client.get(
            f"/dashboard/api/attendance/export_v5_pdf/?date_filter=custom&date_from=2026-12-10&date_to=2026-12-11&location_id={self.org.id}"
        )
        self.assertEqual(sim_pdf.status_code, status.HTTP_200_OK)
        self.assertTrue(sim_pdf.content.startswith(b"%PDF"))

        # Meanwhile org_admin still sees full 16 Excel columns.
        self.client.force_authenticate(user=self.org_admin)
        admin_xlsx = self.client.get(
            f"/dashboard/api/attendance/export_v5/?date_filter=custom&date_from=2026-12-10&date_to=2026-12-11&location_id={self.org.id}"
        )
        self.assertEqual(len([c.value for c in load_workbook(BytesIO(admin_xlsx.content)).active[1]]), 16)

        # Toggling enabled=False restores all 16 columns while preserving saved columns in RoleReportColumnConfig.
        self.client.force_authenticate(user=self.superadmin)
        disable_resp = self.client.post(
            f"/auth/report-columns/bulk-apply/?location_id={self.org.id}",
            {"report_key": "attendance_report", "role_ids": [supervisor_role.id], "enabled": False},
            format="json",
        )
        self.assertEqual(disable_resp.status_code, status.HTTP_200_OK)
        cfg.refresh_from_db()
        self.assertFalse(cfg.enabled)
        self.assertTrue(cfg.columns["emp_code"])

        self.client.force_authenticate(user=sup_user)
        restored_xlsx = self.client.get(
            f"/dashboard/api/attendance/export_v5/?date_filter=custom&date_from=2026-12-10&date_to=2026-12-11&location_id={self.org.id}"
        )
        self.assertEqual(len([c.value for c in load_workbook(BytesIO(restored_xlsx.content)).active[1]]), 16)

    def test_attendance_regularisation_reason_audit_and_soft_delete(self):
        self.client.force_authenticate(user=self.org_admin)

        # 1. Force checkout on an open session requires reason and logs audit.
        open_att = AttendanceCheckin.objects.create(
            guard=self.guard,
            assignment=self.asg,
            shift=self.shift,
            org_location=self.org,
            site=self.site,
            shift_date=date(2026, 12, 12),
            checkin_time=self.t2_in + timedelta(days=1),
            last_checkin_time=self.t2_in + timedelta(days=1),
            checkin_count=1,
            checkout_count=0,
            created_by=self.guard,
        )
        open_in = CheckInLog.objects.create(
            guard=self.guard,
            assignment=self.asg,
            shift=self.shift,
            org_location=self.org,
            site=self.site,
            type="checkin",
            latitude=12.97,
            longitude=77.59,
            created_by=self.guard,
        )
        CheckInLog.objects.filter(id=open_in.id).update(timestamp=self.t2_in + timedelta(days=1))

        bad_fc = self.client.post(
            "/dashboard/attendance/force-checkout_v5/",
            {"attendance_id": str(open_att.id), "checkout_time": "2026-12-12 18:00:00"},
            format="json",
        )
        self.assertEqual(bad_fc.status_code, status.HTTP_400_BAD_REQUEST)

        ok_fc = self.client.post(
            "/dashboard/attendance/force-checkout_v5/",
            {
                "attendance_id": str(open_att.id),
                "checkout_time": "2026-12-12 18:00:00",
                "reason": "Network dropped at checkout",
            },
            format="json",
        )
        self.assertEqual(ok_fc.status_code, status.HTTP_200_OK)
        open_att.refresh_from_db()
        self.assertTrue(open_att.is_regularised)
        self.assertEqual(open_att.created_by_id, self.guard.id)
        self.assertEqual(open_att.modified_by_id, self.org_admin.id)
        self.assertEqual(open_att.edited_by_id, self.org_admin.id)
        self.assertEqual(open_att.edit_reason, "Network dropped at checkout")

        # 2. Edit boundary preserves original_timestamp and returns edit_reason without NameError.
        ok_eb = self.client.post(
            "/dashboard/attendance/edit-boundary_v5/",
            {
                "attendance_id": str(self.att1.id),
                "first_checkin_time": "2026-12-10 08:45:00",
                "reason": "Gate scanner clock sync delay",
            },
            format="json",
        )
        self.assertEqual(ok_eb.status_code, status.HTTP_200_OK)
        self.assertEqual(ok_eb.data["edit_reason"], "Gate scanner clock sync delay")
        self.att1_in_log.refresh_from_db()
        self.assertEqual(self.att1_in_log.original_timestamp, self.t1_in)
        self.assertTrue(self.att1_in_log.is_regularised)

        # 3. Delete punch soft-deletes and retains row in all_objects + audit log.
        del_p = self.client.post(
            "/dashboard/attendance/delete-punch_v5/",
            {"log_id": str(self.att1_out_log.id), "reason": "Duplicate tap punch removed"},
            format="json",
        )
        self.assertEqual(del_p.status_code, status.HTTP_200_OK)
        self.assertFalse(CheckInLog.objects.filter(id=self.att1_out_log.id).exists())
        deleted_row = CheckInLog.all_objects.get(id=self.att1_out_log.id)
        self.assertTrue(deleted_row.is_deleted)
        self.assertEqual(deleted_row.deleted_by_id, self.org_admin.id)

        # 4. Bulk weekoff requires reason and persists audit log.
        bad_wo = self.client.post(
            "/dashboard/attendance/bulk-weekoff_v5/",
            {"date": "2026-12-13", "user_ids": [str(self.guard.id)], "location_id": str(self.org.id)},
            format="json",
        )
        self.assertEqual(bad_wo.status_code, status.HTTP_400_BAD_REQUEST)
        ok_wo = self.client.post(
            "/dashboard/attendance/bulk-weekoff_v5/",
            {
                "date": "2026-12-13",
                "user_ids": [str(self.guard.id)],
                "location_id": str(self.org.id),
                "reason": "Sunday scheduled weekoff",
            },
            format="json",
        )
        self.assertEqual(ok_wo.status_code, status.HTTP_200_OK)
        wo = AttendanceWeekOff.objects.get(user=self.guard, weekoff_date=date(2026, 12, 13))
        self.assertTrue(wo.is_regularised)
        self.assertEqual(wo.edit_reason, "Sunday scheduled weekoff")

    def test_shift_and_user_edit_reason_and_audit_tracking(self):
        self.client.force_authenticate(user=self.org_admin)

        # Shift edit requires reason and records created_by / modified_by / deleted_by / audit log.
        create_shift = self.client.post(
            "/scheduler/v5/assignments/",
            {
                "guard": str(self.guard.id),
                "shift": str(self.shift.id),
                "start_date": "2026-12-15",
                "end_date": "2026-12-16",
                "location": str(self.org.id),
                "site_id": str(self.site.id),
            },
            format="json",
        )
        self.assertEqual(create_shift.status_code, status.HTTP_201_CREATED)
        asg_id = create_shift.data["id"]
        asg_obj = Assignment.objects.get(id=asg_id)
        self.assertEqual(asg_obj.created_by_id, self.org_admin.id)

        bad_upd = self.client.put(
            f"/scheduler/v5/assignments/{asg_id}/",
            {
                "guard": str(self.guard.id),
                "shift": str(self.shift.id),
                "start_date": "2026-12-15",
                "end_date": "2026-12-17",
                "location": str(self.org.id),
                "site_id": str(self.site.id),
            },
            format="json",
        )
        self.assertEqual(bad_upd.status_code, status.HTTP_400_BAD_REQUEST)

        ok_upd = self.client.put(
            f"/scheduler/v5/assignments/{asg_id}/",
            {
                "guard": str(self.guard.id),
                "shift": str(self.shift.id),
                "start_date": "2026-12-15",
                "end_date": "2026-12-17",
                "location": str(self.org.id),
                "site_id": str(self.site.id),
                "reason": "Extended roster for relief guard",
            },
            format="json",
        )
        self.assertEqual(ok_upd.status_code, status.HTTP_200_OK)
        self.assertTrue(ok_upd.data["is_regularised"])
        self.assertEqual(ok_upd.data["edit_reason"], "Extended roster for relief guard")

        ok_del = self.client.delete(
            f"/scheduler/v5/assignments/{asg_id}/?reason=Roster%20cancelled"
        )
        self.assertEqual(ok_del.status_code, status.HTTP_204_NO_CONTENT)
        asg_obj.refresh_from_db()
        self.assertTrue(asg_obj.is_deleted)
        self.assertEqual(asg_obj.deleted_by_id, self.org_admin.id)

        # User update v5 and ToggleUserActive require reason, preserve created_by, and redact sensitive fields.
        bad_user_upd = self.client.patch(
            f"/auth/v5/users/{self.guard.id}/",
            {"name": "Guard Renamed"},
            format="json",
        )
        self.assertEqual(bad_user_upd.status_code, status.HTTP_400_BAD_REQUEST)

        ok_user_upd = self.client.patch(
            f"/auth/v5/users/{self.guard.id}/",
            {"name": "Guard Renamed", "reason": "Corrected spelling on ID card"},
            format="json",
        )
        self.assertEqual(ok_user_upd.status_code, status.HTTP_200_OK)
        self.guard.refresh_from_db()
        self.assertEqual(self.guard.modified_by_id, self.org_admin.id)
        self.assertEqual(self.guard.edited_by_id, self.org_admin.id)
        self.assertEqual(self.guard.edit_reason, "Corrected spelling on ID card")

        bad_toggle = self.client.patch(f"/auth/users/{self.guard.id}/toggle-active/", {}, format="json")
        self.assertEqual(bad_toggle.status_code, status.HTTP_400_BAD_REQUEST)

        ok_toggle = self.client.patch(
            f"/auth/users/{self.guard.id}/toggle-active/",
            {"reason": "Guard on long leave"},
            format="json",
        )
        self.assertEqual(ok_toggle.status_code, status.HTTP_200_OK)
        self.guard.refresh_from_db()
        self.assertEqual(self.guard.modified_by_id, self.org_admin.id)
        self.assertEqual(self.guard.edited_by_id, self.org_admin.id)
        self.assertEqual(self.guard.edit_reason, "Guard on long leave")

        # User edit history preserves BOTH user edits (not overwritten).
        user_hist = self.client.get(
            f"/dashboard/attendance/edit-reason-history/?entity_type=user&target_id={self.guard.id}&location_id={self.org.id}"
        )
        self.assertEqual(user_hist.status_code, status.HTTP_200_OK)
        user_reasons = [item["reason"] for item in user_hist.data["results"]]
        self.assertEqual(user_reasons, ["Guard on long leave", "Corrected spelling on ID card"])

        # Assignment history preserves BOTH update and delete reasons.
        asg_hist = self.client.get(
            f"/dashboard/attendance/edit-reason-history/?entity_type=assignment&target_id={asg_id}&location_id={self.org.id}"
        )
        self.assertEqual(asg_hist.status_code, status.HTTP_200_OK)
        asg_reasons = [item["reason"] for item in asg_hist.data["results"]]
        self.assertEqual(asg_reasons, ["Roster cancelled", "Extended roster for relief guard"])

    def test_edit_reason_history_preserves_sequential_edits_and_uses_org_timezone(self):
        # Configure org_admin to Asia/Singapore (+08:00) and superadmin to UTC (+00:00)
        # so we verify responses use the target organisation's timezone rather than caller's TZ.
        self.org_admin.timezone = "Asia/Singapore"
        self.org_admin.save(update_fields=["timezone"])
        self.superadmin.timezone = "UTC"
        self.superadmin.save(update_fields=["timezone"])

        sgt = pytz.timezone("Asia/Singapore")
        sgt_in = sgt.localize(datetime(2026, 12, 10, 9, 0)).astimezone(pytz.UTC)
        sgt_out = sgt.localize(datetime(2026, 12, 10, 18, 0)).astimezone(pytz.UTC)
        CheckInLog.objects.filter(id=self.att1_in_log.id).update(timestamp=sgt_in)
        CheckInLog.objects.filter(id=self.att1_out_log.id).update(timestamp=sgt_out)
        AttendanceCheckin.objects.filter(id=self.att1.id).update(
            checkin_time=sgt_in,
            checkout_time=sgt_out,
            last_checkin_time=sgt_in,
            last_checkout_time=sgt_out,
        )

        self.client.force_authenticate(user=self.superadmin)
        # First edit: edit boundary
        resp1 = self.client.post(
            "/dashboard/attendance/edit-boundary_v5/",
            {
                "attendance_id": str(self.att1.id),
                "last_checkout_time": "2026-12-10 17:45:00",
                "reason": "First correction: missed punch out",
            },
            format="json",
        )
        self.assertEqual(resp1.status_code, status.HTTP_200_OK)

        # Second edit: edit boundary again with a new reason
        resp2 = self.client.post(
            "/dashboard/attendance/edit-boundary_v5/",
            {
                "attendance_id": str(self.att1.id),
                "last_checkout_time": "2026-12-10 18:10:00",
                "reason": "Second correction: verified gate log",
            },
            format="json",
        )
        self.assertEqual(resp2.status_code, status.HTTP_200_OK)

        hist_resp = self.client.get(
            f"/dashboard/attendance/edit-reason-history/?entity_type=attendance&target_id={self.att1.id}"
        )
        self.assertEqual(hist_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(hist_resp.data["timezone"], "Asia/Singapore")
        results = hist_resp.data["results"]
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0]["reason"], "Second correction: verified gate log")
        self.assertEqual(results[1]["reason"], "First correction: missed punch out")
        self.assertTrue(results[0]["performed_on"].endswith("+08:00"))
        self.assertEqual(results[0]["timezone"], "Asia/Singapore")

        # List endpoint also returns edited_on in Asia/Singapore (+08:00) for superadmin.
        list_resp = self.client.get(
            f"/dashboard/api/attendance_v5/?date_filter=custom&start_date=2026-12-10&end_date=2026-12-11&location={self.org.id}"
        )
        self.assertEqual(list_resp.status_code, status.HTTP_200_OK)
        matching = [r for r in list_resp.data if r["id"] == str(self.att1.id)]
        self.assertEqual(len(matching), 1)
        self.assertTrue(matching[0]["edited_on"].endswith("+08:00"))

        # User list endpoint also returns edited_on in org timezone instead of UTC.
        user_upd_resp = self.client.patch(
            f"/auth/v5/users/{self.guard.id}/",
            {"name": "Guard TZ Test", "reason": "Timezone check"},
            format="json",
        )
        self.assertEqual(user_upd_resp.status_code, status.HTTP_200_OK)
        self.assertTrue(user_upd_resp.data["data"]["edited_on"].endswith("+08:00"))
        user_list = self.client.get(f"/auth/v5/users/list/?location_id={self.org.id}")
        self.assertEqual(user_list.status_code, status.HTTP_200_OK)
        user_rows = [u for u in user_list.data["data"] if str(u["id"]) == str(self.guard.id)]
        self.assertEqual(len(user_rows), 1)
        self.assertTrue(user_rows[0]["edited_on"].endswith("+08:00"))
