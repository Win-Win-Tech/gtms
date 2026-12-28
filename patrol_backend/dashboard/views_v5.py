import logging
import time as _time
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import permissions, status, viewsets
from rest_framework.decorators import action, parser_classes
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from audit.context import audit_print
from authapp.permission_catalog import (
    get_allowed_columns,
    require_any_detailed_permission,
    require_detailed_permission,
)

logger = logging.getLogger(__name__)


def _apply_v6_liveness_and_face(request, user, org_location, raw_bytes, timing):
    """Face match + MiniFASNet only when Location.is_face_attendance_enabled. v5 never sets liveness."""
    from patrol_backend.utils.face_liveness import liveness_required
    from patrol_backend.utils.face_utils import is_face_attendance_available, verify_user_face

    if not bool(getattr(org_location, "is_face_attendance_enabled", False)):
        return None

    require_liveness = bool(getattr(request, "_gtms_require_liveness", False)) or liveness_required()
    face_ctx = {
        "user_id": str(getattr(user, "id", "") or ""),
        "location_id": str(getattr(org_location, "id", "") or ""),
        "require_liveness": require_liveness,
    }
    if not is_face_attendance_available():
        audit_print(
            "punch face check unavailable",
            level="ERROR",
            context=face_ctx,
        )
        return Response(
            {
                "error": "Face attendance is enabled for this location but face_recognition is not installed on the server.",
                "hint": "See docs/FACE_ATTENDANCE_INSTALL.md",
            },
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    if not raw_bytes:
        audit_print(
            "punch face check failed: missing image",
            level="WARN",
            context=face_ctx,
        )
        return Response({"error": "Face attendance requires an image"}, status=status.HTTP_400_BAD_REQUEST)
    ok, msg, _dist_face = verify_user_face(
        user, raw_bytes, timing_dict=timing, require_liveness=require_liveness
    )
    if not ok:
        # Never log image/base64 — message only (liveness reject / face mismatch).
        audit_print(
            "punch face/liveness rejected",
            level="WARN",
            context={**face_ctx, "error": (msg or "")[:200]},
        )
        return Response({"error": msg}, status=status.HTTP_400_BAD_REQUEST)
    return None

from authapp.site_access import assert_caller_can_access_site, caller_can_access_site, get_site_or_error
from patrol_backend.utils.timezone_utils import (
    combine_date_time_in_user_tz,
    get_user_now,
    get_user_today,
    get_user_timezone_from_request,
    to_user_timezone,
)
from scheduler.daily_site import apply_select_site, site_ids_payload
from scheduler.models import Assignment

from .site_filter import (
    assert_attendance_checkin_in_scope,
    assert_site_in_scope,
    assignment_attendance_site_q,
    inject_validated_site_query_params,
    resolve_dashboard_location_id,
    resolve_dashboard_site_scope,
    site_scope_internal_kwargs,
)
from .views import (
    AttendanceCheckinViewSet,
    AttendanceCheckinV4ExportView,
    AttendanceCheckinV4ListView,
    AttendanceCheckinV4PdfExportView,
    DashboardCheckInReportExcelViewV2,
    DashboardCheckInReportPdfViewV2,
    DashboardCheckInReportViewV2,
    MonthlyAttendanceExcelViewSetV2,
    MonthlyAttendanceSummaryViewSetV2,
    _attendance_v3_refresh_saved_fields,
    _attendance_v3_shift_window_utc,
    _get_checkin_report_data_v2,
    generate_attendance_v4_excel_report_internal,
)
from dashboard.models import AttendanceCheckin, CheckInLog
from dashboard.serializers import AttendanceCheckinSerializer
from patrol_backend.utils.attendance_v5 import get_open_checkin_log, resolve_v5_punch_site
from dashboard.attendance_detail_pdf import generate_attendance_v4_pdf_report_internal
from django.core.files.base import ContentFile


def _v5_error(exc):
    if isinstance(exc, ValidationError):
        detail = exc.detail
        if isinstance(detail, dict):
            return Response(detail, status=status.HTTP_400_BAD_REQUEST)
        return Response({"error": detail}, status=status.HTTP_400_BAD_REQUEST)
    if isinstance(exc, PermissionDenied):
        return Response({"error": str(exc)}, status=status.HTTP_403_FORBIDDEN)
    raise exc


class ShiftTodayV5(APIView):
    """
    Copy of GET /dashboard/attendance/shift_today_v3/ plus posted site fields.
    Mobile: use instead of shift_today_v3 when site-wise is enabled.
    """

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        from dashboard.views import (
            AttendanceCheckinViewSet,
            _assignment_has_scheduled_checkpoints,
        )

        view = AttendanceCheckinViewSet()
        view.request = request
        view.format_kwarg = None
        response = view.shift_today_v3(request)
        if response.status_code != status.HTTP_200_OK:
            return response

        user_tz = get_user_timezone_from_request(request)
        on_date = get_user_today(user_tz)
        data = dict(response.data)
        data.update(site_ids_payload(request.user, on_date))

        # assignment_id + allow_unschedule_scan for mobile checkpoint scanning.
        assignment_id = None
        allow_unschedule_scan = False
        assignment = None
        if data.get("has_shift"):
            assignment, _ = view.get_today_assignment_v2(request.user, request)
            if not assignment:
                # Mirror shift_today_v3 fallback: closest assignment covering today
                today = get_user_today(user_tz)
                user_now = get_user_now(user_tz)
                candidates = Assignment.objects.filter(
                    guard_id=request.user.id,
                    start_date__lte=today,
                    end_date__gte=today,
                ).select_related("shift")
                best = None
                best_distance = None
                for assgn in candidates:
                    shift = assgn.shift
                    if not shift:
                        continue
                    shift_start_dt = combine_date_time_in_user_tz(
                        today, shift.start_time, user_tz
                    )
                    distance_seconds = abs((shift_start_dt - user_now).total_seconds())
                    if best_distance is None or distance_seconds < best_distance:
                        best_distance = distance_seconds
                        best = assgn
                assignment = best
            if assignment:
                assignment_id = str(assignment.id)
                if not _assignment_has_scheduled_checkpoints(assignment):
                    allow_unschedule_scan = True
        data["assignment_id"] = assignment_id
        data["allow_unschedule_scan"] = allow_unschedule_scan
        return Response(data, status=status.HTTP_200_OK)


class CreateAssignmentV5(APIView):
    """
    Copy of POST /dashboard/attendance/create_assignment/ plus optional site_id.
    Mobile self-assign: guard picks shift (+ template) and sends site_id.
    Site write uses attendance rules (daily vs cache), same as POST /auth/v5/my-sites/.
    """

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        site_id = request.data.get("site_id") or None
        guard_id = request.data.get("guard_id")
        site = None
        try:
            if site_id:
                site = get_site_or_error(site_id)
                assert_caller_can_access_site(request.user, site)
                if guard_id:
                    from authapp.models import User

                    guard = User.objects.filter(id=guard_id).first()
                    if guard and not caller_can_access_site(guard, site) and not guard.is_superuser:
                        raise ValidationError({"site_id": "This guard is not assigned to that site."})

            from authapp.models import User
            from scheduler.models import Shift
            from patrol_backend.utils.consecutive_work import (
                ConsecutiveWorkLimitExceeded,
                assert_consecutive_work_allowed,
                assert_consecutive_work_range,
            )
            from patrol_backend.utils.site_shift_headcount import (
                SiteShiftRoleCapExceeded,
                assert_headcount_allowed,
            )

            target_guard = None
            if guard_id:
                target_guard = User.objects.filter(id=guard_id).first()
            if target_guard is None:
                target_guard = request.user
            shift_id = request.data.get("shift_id")
            if shift_id and target_guard:
                shift_obj = Shift.objects.filter(id=shift_id, is_deleted=False).only("id", "location_id").first()
                if shift_obj:
                    on_date = get_user_today(get_user_timezone_from_request(request))
                    try:
                        assert_consecutive_work_range(
                            target_guard,
                            on_date,
                            on_date,
                            location_id=shift_obj.location_id,
                            site_id=site_id,
                        )
                        assert_consecutive_work_allowed(
                            target_guard,
                            on_date,
                            location_id=shift_obj.location_id,
                            site_id=site_id,
                        )
                    except ConsecutiveWorkLimitExceeded as exc:
                        return Response(exc.as_dict(), status=status.HTTP_400_BAD_REQUEST)
                    if site_id:
                        try:
                            assert_headcount_allowed(
                                site_id=site_id,
                                shift_id=shift_obj.id,
                                on_date=on_date,
                                role=getattr(target_guard, "role", "") or "",
                                extra=1,
                                exclude_guard_id=getattr(target_guard, "id", None),
                            )
                        except SiteShiftRoleCapExceeded as exc:
                            return Response(exc.as_dict(), status=status.HTTP_400_BAD_REQUEST)

            from dashboard.views import AttendanceCheckinViewSet

            view = AttendanceCheckinViewSet()
            view.request = request
            view.format_kwarg = None
            response = view.create_assignment(request)
            if response.status_code == 201 and site_id and response.data.get("assignment_id"):
                assignment = Assignment.objects.filter(id=response.data["assignment_id"]).select_related("guard").first()
                if assignment:
                    user_tz = get_user_timezone_from_request(request)
                    on_date = assignment.start_date or get_user_today(user_tz)
                    selected = apply_select_site(
                        assignment.guard,
                        site_id,
                        on_date,
                        assignment=assignment,
                        caller=request.user,
                    )
                    data = dict(response.data)
                    data["site_id"] = str(site_id)
                    data["site_name"] = site.name
                    data["assigned_site_id"] = str(site_id)
                    data["assigned_site_name"] = site.name
                    if selected:
                        data["last_selected_site_id"] = selected.get("id")
                        data["last_selected_site_name"] = selected.get("name")
                    return Response(data, status=status.HTTP_201_CREATED)
            return response
        except ValidationError as e:
            return Response({"error": e.detail}, status=status.HTTP_400_BAD_REQUEST)
        except PermissionDenied as e:
            return Response({"error": str(e)}, status=status.HTTP_403_FORBIDDEN)


class AttendanceCheckinV4ListViewV5(AttendanceCheckinV4ListView):
    """GET /dashboard/api/attendance_v5/ — v4 list with enforced site access."""

    def get_queryset(self):
        extra_q = inject_validated_site_query_params(self.request)
        qs = super().get_queryset()
        if extra_q is not None:
            qs = qs.filter(extra_q)
        return qs

    def list(self, request, *args, **kwargs):
        try:
            return super().list(request, *args, **kwargs)
        except (ValidationError, PermissionDenied) as exc:
            return _v5_error(exc)


class AttendanceCheckinV4ExportViewV5(AttendanceCheckinV4ExportView):
    """GET /dashboard/api/attendance/export_v5/ — Excel with enforced site access."""

    def get(self, request):
        try:
            require_detailed_permission(
                request,
                "Dashboard",
                tab="attendance_report",
                nested_tab="attendance_report",
                action="export",
            )
            scope = site_scope_internal_kwargs(request)
        except (ValidationError, PermissionDenied) as exc:
            return _v5_error(exc)

        params = request.query_params
        try:
            allowed_columns = get_allowed_columns(
                request.user,
                "Dashboard",
                tab="attendance_report",
                nested_tab="attendance_report",
                report_key="attendance_report",
            )
            if allowed_columns is not None:
                allowed_columns = set(allowed_columns) - {"media"}
            result = generate_attendance_v4_excel_report_internal(
                date_filter=params.get("date_filter", "today"),
                start_date=params.get("start_date"),
                end_date=params.get("end_date"),
                guard_id=params.get("guard"),
                location_id=params.get("location"),
                shift_id=params.get("shift"),
                status_filter=params.get("status"),
                defaulters=params.get("defaulters") == "true",
                request=request,
                search=params.get("search"),
                role=params.get("role"),
                site_id=scope.get("site_id"),
                site_scope_extra_q=scope.get("site_scope_extra_q"),
                allowed_columns=allowed_columns,
            )
            with open(result["file_path"], "rb") as f:
                content = f.read()
            response = HttpResponse(
                content,
                content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
            if params.get("date_filter") == "custom":
                fname = f"attendance_report_v5_{params.get('start_date', '')}_{params.get('end_date', '')}.xlsx"
            else:
                fname = f"attendance_report_v5_{timezone.now().strftime('%Y%m%d')}.xlsx"
            response["Content-Disposition"] = f'attachment; filename="{fname}"'
            return response
        except ValueError as e:
            return Response({"error": str(e)}, status=400)
        except (ValidationError, PermissionDenied) as exc:
            return _v5_error(exc)
        except Exception as e:
            from dashboard.views import logger

            logger.error(f"[ATTENDANCE_EXPORT_V5_API] Exception: {str(e)}", exc_info=True)
            return Response({"error": f"Failed to generate v5 report: {str(e)}"}, status=500)


class AttendanceCheckinV4PdfExportViewV5(AttendanceCheckinV4PdfExportView):
    """GET /dashboard/api/attendance/export_v5_pdf/ — PDF with enforced site access."""

    def get(self, request):
        try:
            require_detailed_permission(
                request,
                "Dashboard",
                tab="attendance_report",
                nested_tab="attendance_report",
                action="export",
            )
            scope = site_scope_internal_kwargs(request)
        except (ValidationError, PermissionDenied) as exc:
            return _v5_error(exc)

        params = request.query_params
        try:
            allowed_columns = get_allowed_columns(
                request.user,
                "Dashboard",
                tab="attendance_report",
                nested_tab="attendance_report",
                report_key="attendance_report",
            )
            if allowed_columns is not None:
                allowed_columns = set(allowed_columns) - {"media"}
            result = generate_attendance_v4_pdf_report_internal(
                date_filter=params.get("date_filter", "today"),
                start_date=params.get("start_date"),
                end_date=params.get("end_date"),
                guard_id=params.get("guard"),
                location_id=params.get("location"),
                shift_id=params.get("shift"),
                status_filter=params.get("status"),
                defaulters=params.get("defaulters") == "true",
                request=request,
                search=params.get("search"),
                role=params.get("role"),
                site_id=scope.get("site_id"),
                site_scope_extra_q=scope.get("site_scope_extra_q"),
                allowed_columns=allowed_columns,
            )
            content = result.get("pdf_bytes")
            if not content:
                with open(result["file_path"], "rb") as f:
                    content = f.read()
            response = HttpResponse(content, content_type="application/pdf")
            if params.get("date_filter") == "custom" and params.get("start_date"):
                fname = f"attendance_detail_v5_{params.get('start_date')}_{params.get('end_date', '')}.pdf"
            else:
                fname = f"attendance_detail_v5_{timezone.now().strftime('%Y%m%d')}.pdf"
            response["Content-Disposition"] = f'attachment; filename="{fname}"'
            return response
        except ValueError as e:
            return Response({"error": str(e)}, status=400)
        except (ValidationError, PermissionDenied) as exc:
            return _v5_error(exc)
        except Exception as e:
            from dashboard.views import logger

            logger.error(f"[ATTENDANCE_EXPORT_V5_PDF] Exception: {str(e)}", exc_info=True)
            return Response({"error": f"Failed to generate PDF report: {str(e)}"}, status=500)


class DashboardCheckInReportViewV5(DashboardCheckInReportViewV2):
    """GET /dashboard/dashboard-checkin-report/v5/ — check-in report with site access."""

    def get(self, request):
        try:
            scope = site_scope_internal_kwargs(request)
            assignment_site_q = assignment_attendance_site_q(request)
        except (ValidationError, PermissionDenied) as exc:
            return _v5_error(exc)

        filter_type = request.query_params.get("filter", "today")
        start_date = request.query_params.get("start_date")
        end_date = request.query_params.get("end_date")
        user_id = request.query_params.get("user_id")
        location_id = request.query_params.get("location_id")
        shift_id = request.query_params.get("shift_id")
        search = (request.query_params.get("search") or "").strip()
        role = (request.query_params.get("role") or "").strip()

        try:
            status_filter = (request.query_params.get("status") or "all").strip()
            report_data = _get_checkin_report_data_v2(
                filter_type=filter_type,
                start_date_str=start_date,
                end_date_str=end_date,
                user_id=user_id,
                location_id=location_id,
                shift_id=shift_id,
                request=request,
                search=search or None,
                role=role or None,
                site_id=scope.get("site_id"),
                assignment_site_q=assignment_site_q,
            )

            if status_filter and status_filter != "all":
                report_data = [r for r in report_data if r.get("status") == status_filter]

            for item in report_data:
                if item["expected_time"]:
                    if hasattr(item["expected_time"], "isoformat"):
                        item["expected_time"] = item["expected_time"].isoformat()
                    else:
                        item["expected_time"] = item["expected_time"].strftime("%Y-%m-%d %H:%M:%S")
                if item["actual_checkin_time"]:
                    if hasattr(item["actual_checkin_time"], "isoformat"):
                        item["actual_checkin_time"] = item["actual_checkin_time"].isoformat()
                    else:
                        item["actual_checkin_time"] = item["actual_checkin_time"].strftime(
                            "%Y-%m-%d %H:%M:%S"
                        )

            from dashboard.serializers import CheckInReportSerializer

            serializer = CheckInReportSerializer(report_data, many=True)
            return Response(serializer.data, status=status.HTTP_200_OK)

        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response(
                {"error": f"An error occurred while generating the v5 report: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


class DashboardCheckInReportExcelViewV5(DashboardCheckInReportExcelViewV2):
    """GET /dashboard/dashboard-checkin-report-excel/v5/ — Excel with site access."""

    def get(self, request):
        try:
            require_detailed_permission(request, "Dashboard", tab="checkin_report", action="export")
            scope = site_scope_internal_kwargs(request)
            assignment_site_q = assignment_attendance_site_q(request)
        except (ValidationError, PermissionDenied) as exc:
            return _v5_error(exc)

        filter_type = request.query_params.get("filter", "today")
        start_date = request.query_params.get("start_date")
        end_date = request.query_params.get("end_date")
        user_id = request.query_params.get("user_id")
        location_id = request.query_params.get("location_id")
        shift_id = request.query_params.get("shift_id")
        search = (request.query_params.get("search") or "").strip()
        role = (request.query_params.get("role") or "").strip()
        status_filter = (request.query_params.get("status") or "").strip()

        try:
            from io import BytesIO

            from django.http import HttpResponse
            from django.utils import timezone
            from openpyxl import Workbook

            report_data = _get_checkin_report_data_v2(
                filter_type=filter_type,
                start_date_str=start_date,
                end_date_str=end_date,
                user_id=user_id,
                location_id=location_id,
                shift_id=shift_id,
                request=request,
                search=search or None,
                role=role or None,
                site_id=scope.get("site_id"),
                assignment_site_q=assignment_site_q,
            )

            if status_filter and status_filter != "all":
                report_data = [r for r in report_data if r.get("status") == status_filter]

            wb = Workbook()
            ws = wb.active
            ws.title = "QR Scan Patrol Report"

            def format_checklist_cell(report_item):
                answers = report_item.get("checklist_answers")
                if isinstance(answers, list) and len(answers) > 0:
                    lines = []
                    for a in answers:
                        label = (a or {}).get("label") or "Item"
                        checked = (a or {}).get("checked") is True
                        lines.append(f"{label} : {'✓' if checked else '✗'}")
                    return "\n".join(lines)
                return report_item.get("checklist_template_name") or ""

            headers = [
                "Date",
                "Name",
                "Emp Code",
                "Designation",
                "Shift Name",
                "Checkpoint Name",
                "Site",
                "Expected Time",
                "Actual Check-In Time",
                "Status",
                "Delay (minutes)",
                "Has Checklist",
                "Checklist",
                "Checklist Remarks",
            ]
            ws.append(headers)

            for item in report_data:
                ws.append([
                    item["date"],
                    item["guard_name"],
                    item.get("employee_code") or "",
                    item.get("designation") or "",
                    item["shift_name"],
                    item["checkpoint_name"],
                    item.get("site_name") or "",
                    item["expected_time"].strftime("%Y-%m-%d %H:%M") if item["expected_time"] else "",
                    item["actual_checkin_time"].strftime("%Y-%m-%d %H:%M")
                    if item["actual_checkin_time"]
                    else "",
                    item["status"],
                    item["delay_minutes"] if item["delay_minutes"] is not None else "",
                    "Yes" if item.get("has_checklist") else "No",
                    format_checklist_cell(item),
                    item.get("checklist_remarks") or "",
                ])

            try:
                from openpyxl.styles import Alignment

                for row in ws.iter_rows(min_row=2, max_row=ws.max_row, min_col=12, max_col=12):
                    for cell in row:
                        cell.alignment = Alignment(wrap_text=True, vertical="top")
                ws.column_dimensions["L"].width = 55
                ws.column_dimensions["M"].width = 35
            except Exception:
                pass

            buffer = BytesIO()
            wb.save(buffer)
            buffer.seek(0)
            excel_content = buffer.getvalue()

            response = HttpResponse(
                excel_content,
                content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
            if filter_type == "custom" and start_date and end_date:
                filename = f"checkin_report_v5_{start_date}_{end_date}.xlsx"
            else:
                filename = f"checkin_report_v5_{timezone.now().strftime('%Y%m%d')}.xlsx"
            response["Content-Disposition"] = f'attachment; filename="{filename}"'
            return response
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response(
                {"error": f"An error occurred while generating the v5 Excel report: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


class DashboardCheckInReportPdfViewV5(DashboardCheckInReportPdfViewV2):
    """GET /dashboard/dashboard-checkin-report-pdf/v5/ — PDF with site access."""

    def get(self, request):
        try:
            require_detailed_permission(request, "Dashboard", tab="checkin_report", action="export")
            scope = site_scope_internal_kwargs(request)
            assignment_site_q = assignment_attendance_site_q(request)
        except (ValidationError, PermissionDenied) as exc:
            return _v5_error(exc)

        filter_type = request.query_params.get("filter", "today")
        start_date = request.query_params.get("start_date")
        end_date = request.query_params.get("end_date")
        user_id = request.query_params.get("user_id")
        location_id = request.query_params.get("location_id")
        shift_id = request.query_params.get("shift_id")
        search = (request.query_params.get("search") or "").strip()
        role = (request.query_params.get("role") or "").strip()
        status_filter = (request.query_params.get("status") or "").strip()

        try:
            report_data = _get_checkin_report_data_v2(
                filter_type=filter_type,
                start_date_str=start_date,
                end_date_str=end_date,
                user_id=user_id,
                location_id=location_id,
                shift_id=shift_id,
                request=request,
                search=search or None,
                role=role or None,
                site_id=scope.get("site_id"),
                assignment_site_q=assignment_site_q,
            )
            if status_filter and status_filter != "all":
                report_data = [r for r in report_data if r.get("status") == status_filter]

            from dashboard.checkin_report_pdf import generate_checkin_report_pdf

            content, filename = generate_checkin_report_pdf(
                report_data,
                request,
                filter_type,
                start_date,
                end_date,
                location_id,
            )
            if not filename.startswith("checkin_report_v5"):
                filename = filename.replace("checkin_report", "checkin_report_v5", 1)
            response = HttpResponse(content, content_type="application/pdf")
            response["Content-Disposition"] = f'attachment; filename="{filename}"'
            return response
        except ImportError as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response(
                {"error": f"An error occurred while generating the check-in PDF report: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


class MonthlyAttendanceSummaryViewSetV5(MonthlyAttendanceSummaryViewSetV2):
    """GET /dashboard/attendance-summary-v5/summary/ — monthly grid with site access."""

    @action(detail=False, methods=["get"])
    def summary(self, request):
        try:
            scope = site_scope_internal_kwargs(request)
        except (ValidationError, PermissionDenied) as exc:
            return _v5_error(exc)

        p = request.query_params
        try:
            from dashboard.views import _get_monthly_attendance_summary_data_v2, logger

            res = _get_monthly_attendance_summary_data_v2(
                month=p.get("month"),
                start_date_str=p.get("start_date"),
                end_date_str=p.get("end_date"),
                location_id=p.get("location_id"),
                site_id=scope.get("site_id"),
                user_id=p.get("user_id"),
                search=p.get("search"),
                role=p.get("role"),
                request=request,
                site_scope_extra_q=scope.get("site_scope_extra_q"),
            )
            return Response(res["summary_data"])
        except ValueError as e:
            return Response({"error": str(e)}, status=400)
        except Exception as e:
            from dashboard.views import logger

            logger.error(f"[MONTHLY_ATTENDANCE_SUMMARY_V5_API] {str(e)}", exc_info=True)
            return Response({"error": str(e)}, status=500)


class MonthlyAttendanceExcelViewSetV5(MonthlyAttendanceExcelViewSetV2):
    """GET /dashboard/attendance-excel-v5/export_excel/ — monthly Excel with site access."""

    @action(detail=False, methods=["get"])
    def export_excel(self, request):
        try:
            require_detailed_permission(
                request,
                "Dashboard",
                tab="monthly_attendance",
                nested_tab="attendance_summary",
                action="export",
            )
            scope = site_scope_internal_kwargs(request)
        except (ValidationError, PermissionDenied) as exc:
            return _v5_error(exc)

        p = request.query_params
        try:
            from dashboard.views import generate_monthly_attendance_summary_excel_internal_v2

            res = generate_monthly_attendance_summary_excel_internal_v2(
                month=p.get("month"),
                start_date_str=p.get("start_date"),
                end_date_str=p.get("end_date"),
                request=request,
                location_id=p.get("location_id"),
                site_id=scope.get("site_id"),
                user_id=p.get("user_id"),
                search=p.get("search"),
                role=p.get("role"),
                include_location_column=request.user.is_superuser,
                site_scope_extra_q=scope.get("site_scope_extra_q"),
            )
            with open(res["file_path"], "rb") as f:
                content = f.read()
            response = HttpResponse(
                content,
                content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
            response["Content-Disposition"] = (
                f'attachment; filename="attendance_summary_v5_{res["start_date"].strftime("%Y%m%d")}.xlsx"'
            )
            return response
        except ValueError as e:
            return Response({"error": str(e)}, status=400)
        except Exception as e:
            return Response({"error": str(e)}, status=500)


def _filter_bulk_candidate_payload(data, request):
    """Trim bulk-entry candidate lists to header site user scope."""
    effective_site_id, extra_q = resolve_dashboard_site_scope(request)
    if not effective_site_id and not extra_q:
        return data

    from authapp.models import User, UserSite
    from authapp.site_access import allowed_site_ids

    if effective_site_id:
        allowed_users = set(
            str(x)
            for x in UserSite.objects.filter(site_id=effective_site_id).values_list("user_id", flat=True)
        )
    else:
        allowed = allowed_site_ids(request.user)
        allowed_users = set(
            str(x)
            for x in UserSite.objects.filter(site_id__in=allowed).values_list("user_id", flat=True)
        )

    location_id = resolve_dashboard_location_id(request)
    if location_id:
        org_wide = User.objects.filter(all_org_sites=True, location_id=location_id, is_deleted=False)
        allowed_users |= {str(x) for x in org_wide.values_list("id", flat=True)}

    for key in ("no_shift", "shift_no_checkin", "weekoff"):
        if key in data and isinstance(data[key], list):
            data[key] = [row for row in data[key] if str(row.get("user_id")) in allowed_users]

    summary = data.get("summary") or {}
    summary["no_shift_count"] = len(data.get("no_shift") or [])
    summary["shift_no_checkin_count"] = len(data.get("shift_no_checkin") or [])
    summary["weekoff_count"] = len(data.get("weekoff") or [])
    summary["total_users"] = len(
        {row.get("user_id") for key in ("no_shift", "shift_no_checkin", "weekoff") for row in (data.get(key) or [])}
    )
    data["summary"] = summary
    return data


class AttendanceCheckinViewSetV5(viewsets.GenericViewSet):
    """Web attendance mutations with enforced site access. Does not re-expose live actions."""

    permission_classes = [permissions.IsAuthenticated]
    queryset = AttendanceCheckinViewSet.queryset

    def _live(self):
        view = AttendanceCheckinViewSet()
        view.request = self.request
        view.format_kwarg = self.format_kwarg
        return view

    def _parse_punch_coords(self, request):
        try:
            lat = float(request.data.get("latitude"))
            lon = float(request.data.get("longitude"))
        except (TypeError, ValueError):
            raise ValidationError({"error": "latitude and longitude are required"})
        return lat, lon

    def _v5_punch_response(self, request, attendance, matched_site, resolution, action_mode, status_code, timing=None):
        data = AttendanceCheckinSerializer(attendance, context={"request": request}).data
        if isinstance(data, dict):
            org_location = attendance.org_location
            data["face_attendance"] = bool(getattr(org_location, "is_face_attendance_enabled", False))
            data["face_verified"] = bool(getattr(org_location, "is_face_attendance_enabled", False))
            data["site_id"] = str(matched_site.id) if matched_site else None
            data["site_name"] = matched_site.name if matched_site else None
            data["site_resolution"] = resolution
            data["mode"] = action_mode
        resp = Response(data, status=status_code)
        if timing:
            parts = [f"{k}={v}ms" for k, v in timing.items() if isinstance(v, (int, float))]
            if parts:
                resp["Server-Timing"] = ", ".join(parts)
        return resp

    @action(detail=False, methods=["post"], url_path="checkin_v5")
    @parser_classes([MultiPartParser, FormParser])
    def checkin_v5(self, request):
        """
        Mobile check-in with explicit site_id (v5).
        site_id empty → nearest site within attendance_distance.
        """
        from patrol_backend.utils.attendance_resolve import (
            CheckinTooSoonAfterCheckout,
            apply_v4_attendance_after_log,
            build_log_window_filter,
            enforce_checkin_allowed_after_checkout,
            get_or_create_attendance_for_shift_day,
            lock_or_create_attendance_for_shift_day,
        )

        try:
            _t_req = _time.perf_counter()
            timing = {}
            user = request.user
            site_id_in = request.data.get("site_id")
            require_liveness = bool(getattr(request, "_gtms_require_liveness", False))
            audit_print(
                "checkin attempt received",
                level="INFO",
                context={
                    "user_id": str(getattr(user, "id", "") or ""),
                    "punch": "checkin",
                    "site_id": str(site_id_in) if site_id_in not in (None, "") else None,
                    "require_liveness": require_liveness,
                },
            )
            user_tz = get_user_timezone_from_request(request)
            live = self._live()
            assignment, shift_start_date = live.get_today_assignment_v2(user, request)

            if not assignment:
                audit_print(
                    "checkin failed: no shifts today",
                    level="WARN",
                    context={
                        "user_id": str(getattr(user, "id", "") or ""),
                        "punch": "checkin",
                    },
                )
                return Response({"message": "No shifts today"}, status=status.HTTP_400_BAD_REQUEST)

            shift = assignment.shift
            org_location = assignment.location
            lat, lon = self._parse_punch_coords(request)

            matched_site, _dist, resolution = resolve_v5_punch_site(
                site_id=site_id_in,
                latitude=lat,
                longitude=lon,
                org_location_id=org_location.id,
                user=user,
            )

            search_start_utc, search_end_utc, _, _, _ = _attendance_v3_shift_window_utc(
                shift_start_date,
                shift,
                user_tz,
                location_id=getattr(org_location, "id", None),
                site_id=getattr(matched_site, "id", None),
            )
            log_filter = build_log_window_filter(
                user, assignment, shift, org_location, search_start_utc, search_end_utc
            )

            try:
                enforce_checkin_allowed_after_checkout(
                    user, assignment, shift, org_location, search_start_utc, search_end_utc
                )
            except CheckinTooSoonAfterCheckout as exc:
                audit_print(
                    "checkin failed: too soon after checkout",
                    level="WARN",
                    context={
                        "user_id": str(getattr(user, "id", "") or ""),
                        "punch": "checkin",
                        "location_id": str(getattr(org_location, "id", "") or ""),
                        "site_id": str(getattr(matched_site, "id", "") or "") or None,
                        "remaining_seconds": getattr(exc, "remaining", None),
                    },
                )
                return Response(
                    {
                        "error": f"Check-in allowed {exc.min_minutes} minute(s) after checkout",
                        "code": "checkin_too_soon_after_checkout",
                        "min_checkin_after_checkout_minutes": exc.min_minutes,
                        "remaining_seconds": exc.remaining,
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            # Prevent double-checkin / multiple open sessions
            open_checkin = get_open_checkin_log(
                user, assignment, shift, org_location, search_start_utc, search_end_utc
            )
            if open_checkin:
                now = timezone.now()
                burst_seconds = int(getattr(settings, "FACE_KIOSK_DUPLICATE_PUNCH_SECONDS", 15))
                # Burst duplicate punch (double-tap / client retry within burst window): return existing punch idempotently
                if (now - open_checkin.timestamp) < timedelta(seconds=burst_seconds):
                    attendance = get_or_create_attendance_for_shift_day(
                        user, assignment, shift, org_location, shift_start_date
                    )
                    burst_site = matched_site or open_checkin.site
                    audit_print(
                        "checkin burst duplicate",
                        level="INFO",
                        context={
                            "user_id": str(getattr(user, "id", "") or ""),
                            "punch": "checkin",
                            "location_id": str(getattr(org_location, "id", "") or ""),
                            "site_id": str(getattr(burst_site, "id", "") or "") or None,
                        },
                    )
                    return self._v5_punch_response(
                        request,
                        attendance,
                        burst_site,
                        resolution,
                        "checkin",
                        status.HTTP_200_OK,
                        timing=timing,
                    )
                checkin_time_user = to_user_timezone(open_checkin.timestamp, user_tz)
                audit_print(
                    "checkin failed: already checked in",
                    level="WARN",
                    context={
                        "user_id": str(getattr(user, "id", "") or ""),
                        "punch": "checkin",
                        "location_id": str(getattr(org_location, "id", "") or ""),
                        "site_id": str(open_checkin.site_id) if open_checkin.site_id else None,
                    },
                )
                return Response(
                    {
                        "error": "You already have an active check-in session. Please check out before checking in again.",
                        "code": "already_checked_in",
                        "checkin_time": checkin_time_user.isoformat(),
                        "checkin_site_id": str(open_checkin.site_id) if open_checkin.site_id else None,
                        "checkin_site_name": getattr(open_checkin.site, "name", None),
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            from patrol_backend.utils.consecutive_work import (
                ConsecutiveWorkLimitExceeded,
                MonthlyHourLimitExceeded,
                assert_consecutive_work_allowed,
                assert_monthly_hours_allowed,
                shift_length_minutes,
            )

            try:
                assert_consecutive_work_allowed(
                    user,
                    shift_start_date,
                    location_id=getattr(org_location, "id", None),
                    site_id=getattr(matched_site, "id", None),
                )
                assert_monthly_hours_allowed(
                    user,
                    shift_start_date,
                    extra_minutes=shift_length_minutes(shift),
                    location_id=getattr(org_location, "id", None),
                    site_id=getattr(matched_site, "id", None),
                )
            except (ConsecutiveWorkLimitExceeded, MonthlyHourLimitExceeded) as exc:
                audit_print(
                    "checkin failed: work/hours limit",
                    level="WARN",
                    context={
                        "user_id": str(getattr(user, "id", "") or ""),
                        "punch": "checkin",
                        "location_id": str(getattr(org_location, "id", "") or ""),
                        "site_id": str(getattr(matched_site, "id", "") or "") or None,
                        "code": getattr(exc, "code", None) or type(exc).__name__,
                    },
                )
                return Response(exc.as_dict(), status=status.HTTP_400_BAD_REQUEST)

            # Phase 5: cheap site+shift+role headcount (early exit when no caps).
            # Already-assigned guards pass via exclude_guard_id. Checkout never gated.
            punch_site_id = getattr(matched_site, "id", None)
            if punch_site_id:
                from patrol_backend.utils.site_shift_headcount import (
                    SiteShiftRoleCapExceeded,
                    assert_headcount_allowed,
                )

                try:
                    _t_hc = _time.perf_counter()
                    hc_info = assert_headcount_allowed(
                        site_id=punch_site_id,
                        shift_id=shift.id,
                        on_date=shift_start_date,
                        role=getattr(user, "role", "") or "",
                        extra=1,
                        exclude_guard_id=getattr(user, "id", None),
                    )
                    timing["headcount_ms"] = int((_time.perf_counter() - _t_hc) * 1000)
                    timing["headcount_skipped"] = hc_info.get("headcount_skipped") or ""
                except SiteShiftRoleCapExceeded as exc:
                    audit_print(
                        "checkin failed: headcount cap",
                        level="WARN",
                        context={
                            "user_id": str(getattr(user, "id", "") or ""),
                            "punch": "checkin",
                            "location_id": str(getattr(org_location, "id", "") or ""),
                            "site_id": str(punch_site_id),
                        },
                    )
                    return Response(exc.as_dict(), status=status.HTTP_400_BAD_REQUEST)

            image_file = request.FILES.get("image") or request.FILES.get("checkin_image")
            raw_bytes = image_file.read() if image_file else None

            blocked = _apply_v6_liveness_and_face(request, user, org_location, raw_bytes, timing)
            if blocked is not None:
                return blocked

            img_name = "checkin.jpg"
            if image_file:
                img_name = getattr(image_file, "name", img_name) or img_name

            _t_db = _time.perf_counter()
            with transaction.atomic():
                attendance = lock_or_create_attendance_for_shift_day(
                    user, assignment, shift, org_location, shift_start_date
                )
                # Re-verify under row lock to prevent concurrent double-punch race conditions
                open_checkin = get_open_checkin_log(
                    user, assignment, shift, org_location, search_start_utc, search_end_utc
                )
                if open_checkin:
                    now = timezone.now()
                    burst_seconds = int(getattr(settings, "FACE_KIOSK_DUPLICATE_PUNCH_SECONDS", 15))
                    if (now - open_checkin.timestamp) < timedelta(seconds=burst_seconds):
                        return self._v5_punch_response(
                            request,
                            attendance,
                            matched_site or open_checkin.site,
                            resolution,
                            "checkin",
                            status.HTTP_200_OK,
                            timing=timing,
                        )
                    checkin_time_user = to_user_timezone(open_checkin.timestamp, user_tz)
                    audit_print(
                        "checkin failed: already checked in",
                        level="WARN",
                        context={
                            "user_id": str(getattr(user, "id", "") or ""),
                            "punch": "checkin",
                            "location_id": str(getattr(org_location, "id", "") or ""),
                            "site_id": str(open_checkin.site_id) if open_checkin.site_id else None,
                        },
                    )
                    return Response(
                        {
                            "error": "You already have an active check-in session. Please check out before checking in again.",
                            "code": "already_checked_in",
                            "checkin_time": checkin_time_user.isoformat(),
                            "checkin_site_id": str(open_checkin.site_id) if open_checkin.site_id else None,
                            "checkin_site_name": getattr(open_checkin.site, "name", None),
                        },
                        status=status.HTTP_400_BAD_REQUEST,
                    )

                if not attendance.created_by_id:
                    attendance.created_by = user
                attendance.modified_by = user

                log = CheckInLog.objects.create(
                    guard=user,
                    assignment=assignment,
                    shift=shift,
                    org_location=org_location,
                    type="checkin",
                    latitude=lat,
                    longitude=lon,
                    site=matched_site,
                    created_by=user,
                    modified_by=user,
                )
                if raw_bytes is not None:
                    log.image.save(img_name, ContentFile(raw_bytes), save=True)

                apply_v4_attendance_after_log(
                    attendance=attendance,
                    user=user,
                    assignment=assignment,
                    shift=shift,
                    org_location=org_location,
                    shift_start_date=shift_start_date,
                    matched_site=matched_site,
                    log_filter=log_filter,
                    search_start_utc=search_start_utc,
                    search_end_utc=search_end_utc,
                    action_mode="checkin",
                    raw_bytes=raw_bytes,
                    img_name=img_name,
                    user_tz=user_tz,
                    refresh_fn=_attendance_v3_refresh_saved_fields,
                    skip_sibling_reconcile=False,
                    timing_dict=timing,
                )
            timing["db_save_ms"] = int((_time.perf_counter() - _t_db) * 1000)
            timing["total_ms"] = int((_time.perf_counter() - _t_req) * 1000)

            logger.info(
                "[ATTENDANCE_TIMING] action=checkin_v5 user=%s engine=%s decode_ms=%s detect_ms=%s encode_ms=%s match_ms=%s liveness_ms=%s liveness_score=%s liveness_label=%s db_save_ms=%s total_ms=%s",
                getattr(user, "id", "?"),
                timing.get("engine") or timing.get("liveness_engine") or "none",
                timing.get("decode_ms"),
                timing.get("detect_ms"),
                timing.get("encode_ms"),
                timing.get("match_ms"),
                timing.get("liveness_ms"),
                timing.get("liveness_score"),
                timing.get("liveness_label"),
                timing.get("db_save_ms"),
                timing.get("total_ms"),
            )

            audit_print(
                "checkin success",
                level="INFO",
                context={
                    "user_id": str(getattr(user, "id", "") or ""),
                    "punch": "checkin",
                    "location_id": str(getattr(org_location, "id", "") or ""),
                    "site_id": str(getattr(matched_site, "id", "") or "") or None,
                    "require_liveness": require_liveness,
                },
            )
            return self._v5_punch_response(
                request, attendance, matched_site, resolution, "checkin", status.HTTP_201_CREATED, timing=timing
            )
        except (ValidationError, PermissionDenied) as exc:
            audit_print(
                "checkin failed: validation or permission",
                level="WARN",
                context={
                    "user_id": str(getattr(getattr(request, "user", None), "id", "") or ""),
                    "punch": "checkin",
                    "error": str(exc)[:200],
                },
            )
            return _v5_error(exc)

    @action(detail=False, methods=["post"], url_path="checkin_v6")
    @parser_classes([MultiPartParser, FormParser])
    def checkin_v6(self, request):
        """Same as checkin_v5 plus MiniFASNet liveness (rejects photo/video replay)."""
        from patrol_backend.utils.face_liveness import liveness_enabled

        request._gtms_require_liveness = True
        with liveness_enabled(True):
            return self.checkin_v5(request)

    @action(detail=False, methods=["post"], url_path="checkout_v5")
    @parser_classes([MultiPartParser, FormParser])
    def checkout_v5(self, request):
        """
        Mobile check-out with explicit site_id (v5).
        site_id empty → nearest site within attendance_distance.
        Checkout site must match the open check-in site.
        """
        from patrol_backend.utils.attendance_resolve import (
            apply_v4_attendance_after_log,
            build_log_window_filter,
            get_or_create_attendance_for_shift_day,
        )

        try:
            user = request.user
            site_id_in = request.data.get("site_id")
            require_liveness = bool(getattr(request, "_gtms_require_liveness", False))
            audit_print(
                "checkout attempt received",
                level="INFO",
                context={
                    "user_id": str(getattr(user, "id", "") or ""),
                    "punch": "checkout",
                    "site_id": str(site_id_in) if site_id_in not in (None, "") else None,
                    "require_liveness": require_liveness,
                },
            )
            user_tz = get_user_timezone_from_request(request)
            live = self._live()
            assignment, shift_start_date = live.get_today_assignment_v2(user, request)

            if not assignment:
                audit_print(
                    "checkout failed: no shifts today",
                    level="WARN",
                    context={
                        "user_id": str(getattr(user, "id", "") or ""),
                        "punch": "checkout",
                    },
                )
                return Response({"message": "No shifts today"}, status=status.HTTP_400_BAD_REQUEST)

            shift = assignment.shift
            org_location = assignment.location
            lat, lon = self._parse_punch_coords(request)

            search_start_utc, search_end_utc, _, _, _ = _attendance_v3_shift_window_utc(
                shift_start_date, shift, user_tz, location_id=getattr(org_location, "id", None)
            )
            log_filter = build_log_window_filter(
                user, assignment, shift, org_location, search_start_utc, search_end_utc
            )

            open_checkin = get_open_checkin_log(
                user, assignment, shift, org_location, search_start_utc, search_end_utc
            )
            if not open_checkin:
                attendance_probe = AttendanceCheckin.objects.filter(
                    guard=user,
                    assignment=assignment,
                    shift=shift,
                    org_location=org_location,
                    shift_date=shift_start_date,
                ).first()
                has_checkin = CheckInLog.objects.filter(**log_filter, type="checkin").exists()
                if not has_checkin and not (attendance_probe and attendance_probe.checkin_time):
                    audit_print(
                        "checkout failed: before checkin",
                        level="WARN",
                        context={
                            "user_id": str(getattr(user, "id", "") or ""),
                            "punch": "checkout",
                            "location_id": str(getattr(org_location, "id", "") or ""),
                        },
                    )
                    return Response({"message": "Cannot checkout before checkin"}, status=status.HTTP_400_BAD_REQUEST)
                audit_print(
                    "checkout failed: no open checkin",
                    level="WARN",
                    context={
                        "user_id": str(getattr(user, "id", "") or ""),
                        "punch": "checkout",
                        "location_id": str(getattr(org_location, "id", "") or ""),
                    },
                )
                return Response(
                    {
                        "error": "No open check-in session found for checkout.",
                        "code": "no_open_checkin",
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            checkin_site_id = open_checkin.site_id
            if not checkin_site_id:
                audit_print(
                    "checkout failed: checkin site missing",
                    level="WARN",
                    context={
                        "user_id": str(getattr(user, "id", "") or ""),
                        "punch": "checkout",
                        "location_id": str(getattr(org_location, "id", "") or ""),
                    },
                )
                return Response(
                    {
                        "error": "Check-in site is missing. Please check in again using checkin_v5.",
                        "code": "checkin_site_missing",
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            matched_site, _dist, resolution = resolve_v5_punch_site(
                site_id=site_id_in,
                latitude=lat,
                longitude=lon,
                org_location_id=org_location.id,
                user=user,
            )

            if str(matched_site.id) != str(checkin_site_id):
                checkin_site_name = getattr(open_checkin.site, "name", None) or str(checkin_site_id)
                audit_print(
                    "checkout failed: site mismatch",
                    level="WARN",
                    context={
                        "user_id": str(getattr(user, "id", "") or ""),
                        "punch": "checkout",
                        "location_id": str(getattr(org_location, "id", "") or ""),
                        "site_id": str(matched_site.id),
                        "checkin_site_id": str(checkin_site_id),
                    },
                )
                return Response(
                    {
                        "error": "Checkout site must match your check-in site.",
                        "code": "checkout_site_mismatch",
                        "checkin_site_id": str(checkin_site_id),
                        "checkin_site_name": checkin_site_name,
                        "checkout_site_id": str(matched_site.id),
                        "checkout_site_name": matched_site.name,
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            attendance = get_or_create_attendance_for_shift_day(
                user, assignment, shift, org_location, shift_start_date
            )

            _t_req = _time.perf_counter()
            timing = {}

            image_file = request.FILES.get("image") or request.FILES.get("checkout_image")
            raw_bytes = image_file.read() if image_file else None

            blocked = _apply_v6_liveness_and_face(request, user, org_location, raw_bytes, timing)
            if blocked is not None:
                return blocked

            img_name = "checkout.jpg"
            if image_file:
                img_name = getattr(image_file, "name", img_name) or img_name

            _t_db = _time.perf_counter()
            if not attendance.created_by_id:
                attendance.created_by = user
            attendance.modified_by = user

            log = CheckInLog.objects.create(
                guard=user,
                assignment=assignment,
                shift=shift,
                org_location=org_location,
                type="checkout",
                latitude=lat,
                longitude=lon,
                site=matched_site,
                created_by=user,
                modified_by=user,
            )
            if raw_bytes is not None:
                log.image.save(img_name, ContentFile(raw_bytes), save=True)

            apply_v4_attendance_after_log(
                attendance=attendance,
                user=user,
                assignment=assignment,
                shift=shift,
                org_location=org_location,
                shift_start_date=shift_start_date,
                matched_site=matched_site,
                log_filter=log_filter,
                search_start_utc=search_start_utc,
                search_end_utc=search_end_utc,
                action_mode="checkout",
                raw_bytes=raw_bytes,
                img_name=img_name,
                user_tz=user_tz,
                refresh_fn=_attendance_v3_refresh_saved_fields,
                skip_sibling_reconcile=False,
                timing_dict=timing,
            )
            timing["db_save_ms"] = int((_time.perf_counter() - _t_db) * 1000)
            timing["total_ms"] = int((_time.perf_counter() - _t_req) * 1000)

            logger.info(
                "[ATTENDANCE_TIMING] action=checkout_v5 user=%s engine=%s decode_ms=%s detect_ms=%s encode_ms=%s match_ms=%s liveness_ms=%s liveness_score=%s liveness_label=%s db_save_ms=%s total_ms=%s",
                getattr(user, "id", "?"),
                timing.get("engine") or timing.get("liveness_engine") or "none",
                timing.get("decode_ms"),
                timing.get("detect_ms"),
                timing.get("encode_ms"),
                timing.get("match_ms"),
                timing.get("liveness_ms"),
                timing.get("liveness_score"),
                timing.get("liveness_label"),
                timing.get("db_save_ms"),
                timing.get("total_ms"),
            )

            audit_print(
                "checkout success",
                level="INFO",
                context={
                    "user_id": str(getattr(user, "id", "") or ""),
                    "punch": "checkout",
                    "location_id": str(getattr(org_location, "id", "") or ""),
                    "site_id": str(getattr(matched_site, "id", "") or "") or None,
                    "require_liveness": require_liveness,
                },
            )
            return self._v5_punch_response(
                request, attendance, matched_site, resolution, "checkout", status.HTTP_200_OK, timing=timing
            )
        except (ValidationError, PermissionDenied) as exc:
            audit_print(
                "checkout failed: validation or permission",
                level="WARN",
                context={
                    "user_id": str(getattr(getattr(request, "user", None), "id", "") or ""),
                    "punch": "checkout",
                    "error": str(exc)[:200],
                },
            )
            return _v5_error(exc)

    @action(detail=False, methods=["post"], url_path="checkout_v6")
    @parser_classes([MultiPartParser, FormParser])
    def checkout_v6(self, request):
        """Same as checkout_v5 plus MiniFASNet liveness (rejects photo/video replay)."""
        from patrol_backend.utils.face_liveness import liveness_enabled

        request._gtms_require_liveness = True
        with liveness_enabled(True):
            return self.checkout_v5(request)

    @action(detail=False, methods=["get"], url_path="v5/bulk-entry-candidates")
    def bulk_entry_candidates_v5(self, request):
        try:
            require_detailed_permission(
                request,
                "Dashboard",
                tab="attendance_report",
                nested_tab="bulk_attendance_entry",
            )
            site_scope_internal_kwargs(request)
            response = self._live().bulk_entry_candidates_v2(request)
            if response.status_code != status.HTTP_200_OK:
                return response
            data = _filter_bulk_candidate_payload(dict(response.data), request)
            return Response(data, status=status.HTTP_200_OK)
        except (ValidationError, PermissionDenied) as exc:
            return _v5_error(exc)

    @action(detail=False, methods=["post"], url_path="bulk-entry_v5")
    def bulk_entry_v5(self, request):
        try:
            require_detailed_permission(
                request,
                "Dashboard",
                tab="attendance_report",
                nested_tab="bulk_attendance_entry",
                action="assign_shift",
            )
            assert_site_in_scope(request, request.data.get("site_id"))
            # Phase 4: enforce site+shift+role caps (legacy bulk-entry unchanged).
            request._gtms_enforce_headcount = True
            return self._live().bulk_entry(request)
        except (ValidationError, PermissionDenied) as exc:
            return _v5_error(exc)

    @action(detail=False, methods=["post"], url_path="bulk-weekoff_v5")
    def bulk_weekoff_v5(self, request):
        try:
            require_detailed_permission(
                request,
                "Dashboard",
                tab="attendance_report",
                nested_tab="bulk_attendance_entry",
                action="mark_weekoff",
            )
            assert_site_in_scope(request, request.data.get("site_id"))
            return self._live().bulk_weekoff(request)
        except (ValidationError, PermissionDenied) as exc:
            return _v5_error(exc)

    @action(detail=False, methods=["post"], url_path="monthly-cell-action_v5")
    def monthly_cell_action_v5(self, request):
        try:
            cell_action = (request.data.get("action") or "").strip().lower()
            if cell_action in ("mark_present", "mark_weekoff", "mark_empty"):
                require_detailed_permission(
                    request,
                    "Dashboard",
                    tab="monthly_attendance",
                    nested_tab="attendance_summary",
                    action=cell_action,
                )
            else:
                require_any_detailed_permission(
                    request,
                    [
                        ("Dashboard", "monthly_attendance", "attendance_summary", "mark_present"),
                        ("Dashboard", "monthly_attendance", "attendance_summary", "mark_weekoff"),
                        ("Dashboard", "monthly_attendance", "attendance_summary", "mark_empty"),
                    ],
                )
            assert_site_in_scope(request, request.data.get("site_id"))
            # Phase 4: enforce site+shift+role caps on mark_present (legacy monthly unchanged).
            request._gtms_enforce_headcount = True
            return self._live().monthly_cell_action(request)
        except (ValidationError, PermissionDenied) as exc:
            return _v5_error(exc)

    @action(detail=False, methods=["post"], url_path="force-checkout_v5")
    @parser_classes([MultiPartParser, FormParser])
    def force_checkout_v5(self, request):
        try:
            require_detailed_permission(
                request,
                "Dashboard",
                tab="attendance_report",
                nested_tab="attendance_report",
                action="mark_checkout",
            )
            attendance_id = request.data.get("attendance_id")
            if attendance_id:
                from dashboard.models import AttendanceCheckin

                attendance = AttendanceCheckin.objects.filter(id=attendance_id).first()
                assert_attendance_checkin_in_scope(request, attendance)
            assert_site_in_scope(request, request.data.get("site_id"))
            return self._live().force_checkout_v3(request)
        except (ValidationError, PermissionDenied) as exc:
            return _v5_error(exc)

    @action(detail=False, methods=["post"], url_path="edit-boundary_v5")
    def edit_boundary_v5(self, request):
        try:
            require_detailed_permission(
                request,
                "Dashboard",
                tab="attendance_report",
                nested_tab="attendance_report",
                action="edit_boundary",
            )
            attendance_id = request.data.get("attendance_id")
            if attendance_id:
                from dashboard.models import AttendanceCheckin

                attendance = AttendanceCheckin.objects.filter(id=attendance_id).first()
                assert_attendance_checkin_in_scope(request, attendance)
            return self._live().edit_boundary_v3(request)
        except (ValidationError, PermissionDenied) as exc:
            return _v5_error(exc)

    @action(detail=False, methods=["post"], url_path="add-punch_v5")
    def add_punch_v5(self, request):
        try:
            require_any_detailed_permission(
                request,
                [
                    ("Dashboard", "attendance_report", "attendance_report", "add_punch"),
                    ("Dashboard", "public_holiday_worked", None, "add_punch"),
                ],
            )
            assert_site_in_scope(request, request.data.get("site_id"))
            attendance_id = request.data.get("attendance_id")
            if attendance_id:
                from dashboard.models import AttendanceCheckin

                attendance = AttendanceCheckin.objects.filter(id=attendance_id).first()
                assert_attendance_checkin_in_scope(request, attendance)
            return self._live().add_punch_v3(request)
        except (ValidationError, PermissionDenied) as exc:
            return _v5_error(exc)

    @action(detail=False, methods=["post"], url_path="edit-punch_v5")
    def edit_punch_v5(self, request):
        try:
            require_any_detailed_permission(
                request,
                [
                    ("Dashboard", "attendance_report", "attendance_report", "edit_punch"),
                    ("Dashboard", "public_holiday_worked", None, "edit_punch"),
                ],
            )
            from dashboard.models import AttendanceCheckin, CheckInLog

            log_id = request.data.get("log_id")
            if log_id:
                log = CheckInLog.objects.select_related("site").filter(id=log_id).first()
                if log and log.site_id:
                    assert_site_in_scope(request, str(log.site_id))
                if log:
                    attendance = AttendanceCheckin.objects.filter(
                        guard_id=log.guard_id,
                        assignment_id=log.assignment_id,
                        shift_id=log.shift_id,
                        org_location_id=log.org_location_id,
                    ).order_by("-shift_date").first()
                    assert_attendance_checkin_in_scope(request, attendance)
            return self._live().edit_punch_v3(request)
        except (ValidationError, PermissionDenied) as exc:
            return _v5_error(exc)

    @action(detail=False, methods=["post"], url_path="delete-punch_v5")
    def delete_punch_v5(self, request):
        try:
            require_any_detailed_permission(
                request,
                [
                    ("Dashboard", "attendance_report", "attendance_report", "delete_punch"),
                    ("Dashboard", "public_holiday_worked", None, "delete_punch"),
                ],
            )
            from dashboard.models import CheckInLog

            log_id = request.data.get("log_id")
            if log_id:
                log = CheckInLog.objects.select_related("site").filter(id=log_id).first()
                if log and log.site_id:
                    assert_site_in_scope(request, str(log.site_id))
                if log:
                    from dashboard.models import AttendanceCheckin

                    attendance = AttendanceCheckin.objects.filter(
                        guard_id=log.guard_id,
                        assignment_id=log.assignment_id,
                        shift_id=log.shift_id,
                        org_location_id=log.org_location_id,
                    ).order_by("-shift_date").first()
                    assert_attendance_checkin_in_scope(request, attendance)
            return self._live().delete_punch_v3(request)
        except (ValidationError, PermissionDenied) as exc:
            return _v5_error(exc)

    @action(detail=False, methods=["get"], url_path="edit-reason-history")
    def edit_reason_history(self, request):
        """Return chronological edit-reason history in the target organisation's timezone."""
        from datetime import datetime as _dt
        from django.db.models import Q
        from django.utils.dateparse import parse_date
        from authapp.models import User as AuthUser
        from dashboard.models import AttendanceCheckin, AttendanceWeekOff, EditReasonHistory
        from dashboard.regularisation import ACTION_LABELS
        from scheduler.models import Assignment

        try:
            entity_type = (request.query_params.get("entity_type") or "").strip().lower()
            target_id = (
                request.query_params.get("target_id")
                or request.query_params.get("attendance_id")
                or ""
            ).strip()
            guard_id = (request.query_params.get("guard_id") or request.query_params.get("user_id") or "").strip()
            target_date_str = (request.query_params.get("target_date") or request.query_params.get("date") or "").strip()
            location_param = (
                request.query_params.get("location_id")
                or request.query_params.get("location")
                or ""
            ).strip() or None

            if not entity_type and request.query_params.get("attendance_id"):
                entity_type = "attendance"

            if not target_id and not (guard_id and target_date_str):
                return Response(
                    {"error": "target_id or guard_id+target_date is required"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            resolved_org_id = location_param
            live_obj = None
            target_date_obj = parse_date(target_date_str) if target_date_str else None

            if entity_type == "attendance" and target_id:
                live_obj = (
                    AttendanceCheckin.objects.select_related(
                        "guard", "org_location", "site", "edited_by", "modified_by"
                    )
                    .filter(id=target_id)
                    .first()
                )
                if live_obj:
                    assert_attendance_checkin_in_scope(request, live_obj)
                    resolved_org_id = resolved_org_id or getattr(live_obj, "org_location_id", None)
                    guard_id = guard_id or str(live_obj.guard_id)
                    target_date_obj = target_date_obj or live_obj.shift_date
            elif entity_type == "assignment" and target_id:
                live_obj = (
                    Assignment.objects.select_related("shift", "guard", "location", "edited_by", "modified_by")
                    .filter(id=target_id)
                    .first()
                )
                if live_obj:
                    resolved_org_id = (
                        resolved_org_id
                        or getattr(live_obj, "location_id", None)
                        or getattr(getattr(live_obj, "shift", None), "location_id", None)
                        or getattr(getattr(live_obj, "guard", None), "location_id", None)
                    )
            elif entity_type == "user" and target_id:
                live_obj = (
                    AuthUser.objects.select_related("edited_by", "modified_by")
                    .filter(id=target_id)
                    .first()
                )
                if live_obj:
                    resolved_org_id = resolved_org_id or getattr(live_obj, "location_id", None)
            elif entity_type == "weekoff" and target_id:
                live_obj = (
                    AttendanceWeekOff.objects.select_related("edited_by", "modified_by")
                    .filter(id=target_id)
                    .first()
                )
                if live_obj:
                    resolved_org_id = resolved_org_id or getattr(live_obj, "location_id", None)
                    guard_id = guard_id or str(live_obj.user_id)
                    target_date_obj = target_date_obj or live_obj.weekoff_date

            # Scope validation when caller isn't Super Admin / unscoped
            caller_loc_id = resolve_dashboard_location_id(request)
            if not getattr(request.user, "is_superuser", False) and caller_loc_id:
                if resolved_org_id and str(resolved_org_id) != str(caller_loc_id):
                    raise PermissionDenied("You do not have permission to view history for this organisation.")
                resolved_org_id = str(resolved_org_id or caller_loc_id)
            elif not resolved_org_id:
                resolved_org_id = caller_loc_id

            q = Q()
            if target_id:
                if entity_type == "attendance":
                    q |= Q(entity_type="attendance", target_id=target_id) | Q(attendance_checkin_id=target_id)
                elif entity_type == "assignment":
                    q |= Q(entity_type="assignment", target_id=target_id) | Q(assignment_id=target_id)
                elif entity_type:
                    q |= Q(entity_type=entity_type, target_id=target_id)
                else:
                    q |= Q(target_id=target_id)
            if guard_id and target_date_obj and entity_type in ("attendance", "weekoff", ""):
                q |= Q(
                    target_user_id=guard_id,
                    target_date=target_date_obj,
                    entity_type__in=["attendance", "weekoff"],
                )

            rows = (
                EditReasonHistory.objects.filter(q)
                .select_related("performed_by", "org_location")
                .order_by("-performed_on")[:50]
            )
            rows_list = list(rows)
            if not resolved_org_id and rows_list:
                resolved_org_id = rows_list[0].org_location_id

            org_tz = get_user_timezone_from_request(request, location_id=resolved_org_id)
            tz_name = getattr(org_tz, "zone", None) or str(org_tz)

            def _fmt(dt):
                if not dt:
                    return None, None, None
                local_dt = to_user_timezone(dt, org_tz)
                return (
                    local_dt.isoformat(),
                    local_dt.strftime("%d/%m/%Y %H:%M:%S"),
                    local_dt.strftime("%d/%m/%Y %H:%M"),
                )

            history = []
            for row in rows_list:
                row_tz = (
                    get_user_timezone_from_request(request, location_id=row.org_location_id)
                    if row.org_location_id
                    else org_tz
                )
                local_dt = to_user_timezone(row.performed_on, row_tz) if row.performed_on else None
                actor_name = None
                if row.performed_by_id and row.performed_by:
                    actor_name = (
                        getattr(row.performed_by, "name", None)
                        or getattr(row.performed_by, "email", None)
                    )
                history.append({
                    "id": str(row.id),
                    "entity_type": row.entity_type,
                    "target_id": row.target_id,
                    "action": row.action,
                    "action_label": ACTION_LABELS.get(row.action, row.action.replace("_", " ").title()),
                    "reason": row.reason,
                    "target_date": row.target_date.isoformat() if row.target_date else None,
                    "performed_by": str(row.performed_by_id) if row.performed_by_id else None,
                    "performed_by_name": actor_name,
                    "performed_on": local_dt.isoformat() if local_dt else None,
                    "performed_on_display": local_dt.strftime("%d/%m/%Y %H:%M:%S") if local_dt else None,
                    "performed_on_short": local_dt.strftime("%d/%m/%Y %H:%M") if local_dt else None,
                    "timezone": getattr(row_tz, "zone", None) or str(row_tz),
                })

            if not history and live_obj is not None:
                fallback_reason = getattr(live_obj, "edit_reason", None) or ""
                fallback_actor = getattr(live_obj, "edited_by", None) or getattr(live_obj, "modified_by", None)
                fallback_dt = getattr(live_obj, "edited_on", None)
                if fallback_reason or fallback_actor or fallback_dt:
                    iso_s, disp_s, short_s = _fmt(fallback_dt)
                    history.append({
                        "id": f"legacy-{target_id}",
                        "entity_type": entity_type or "record",
                        "target_id": str(target_id),
                        "action": "regularised",
                        "action_label": "Regularised",
                        "reason": fallback_reason,
                        "target_date": target_date_obj.isoformat() if target_date_obj else None,
                        "performed_by": str(fallback_actor.id) if fallback_actor else None,
                        "performed_by_name": (
                            getattr(fallback_actor, "name", None)
                            or getattr(fallback_actor, "email", None)
                            if fallback_actor
                            else None
                        ),
                        "performed_on": iso_s,
                        "performed_on_display": disp_s,
                        "performed_on_short": short_s,
                        "timezone": tz_name,
                        "is_fallback": True,
                    })

            return Response({
                "entity_type": entity_type,
                "target_id": target_id,
                "timezone": tz_name,
                "count": len(history),
                "results": history,
            })
        except (ValidationError, PermissionDenied) as exc:
            return _v5_error(exc)
