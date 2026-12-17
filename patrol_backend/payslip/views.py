from django.db import transaction
from django.db.models import Exists, OuterRef, Q, Subquery
from django.http import FileResponse, HttpResponse
from django.utils import timezone
from django.core.files.base import ContentFile
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from authapp.models import User
from patrol_backend.utils.timezone_utils import get_user_timezone_from_request, get_user_today
from .models import (
    EmployeePayrollProfile,
    PayslipTemplate,
    PayslipFieldConfig,
    PayslipField,
    PayslipRecord,
)
from .serializers import (
    EmployeePayrollProfileSerializer,
    PayslipTemplateSerializer,
    PayslipFieldConfigSerializer,
    PayslipFieldSerializer,
    PayslipRecordSerializer,
    PayslipGenerateSerializer,
    PayslipBulkGenerateSerializer,
    PayslipMarkPaidSerializer,
    PayslipApproveSerializer,
    PayslipReopenSerializer,
    PayslipRecordAttendanceEditSerializer,
)
from .services import (
    calculate_attendance_from_master,
    calculate_hourly_attendance_from_master,
    calculate_salary_fields,
    gather_quick_pay_report_context,
    resolve_quick_pay_date_range,
    _to_decimal,
)
from .advance_services import (
    apply_advance_recoveries_fifo,
    get_advance_given_total,
    get_advance_recovered_total,
    get_outstanding_advance,
    get_outstanding_advances_bulk,
    get_quick_paid_total,
    reverse_monthly_recoveries,
    settlement_month_from_date,
    validate_advance_recovery,
)
from .pdf_utils import build_simple_payslip_pdf_bytes
from .audit_helpers import (
    audit_payslip_attempt,
    audit_payslip_failed,
    audit_payslip_success,
    ids_from_record,
    ids_from_request_data,
    short_failure_reason,
)
from decimal import Decimal


def _is_admin_like(user):
    allowed_roles = {"admin", "so", "fo"}
    return bool(getattr(user, "is_superuser", False) or getattr(user, "role", None) in allowed_roles)


class AdminOnlyMixin:
    permission_classes = [IsAuthenticated]

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if not _is_admin_like(request.user):
            self.permission_denied(request, message="Only admin/SO/FO can access payslip APIs")


class EmployeePayrollProfileViewSet(AdminOnlyMixin, viewsets.ModelViewSet):
    queryset = EmployeePayrollProfile.objects.select_related("user", "location").all()
    serializer_class = EmployeePayrollProfileSerializer

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user, modified_by=self.request.user)

    def perform_update(self, serializer):
        serializer.save(modified_by=self.request.user)

    @action(detail=False, methods=["get"], url_path="employees")
    def employees(self, request):
        """
        Return location-scoped employee list with payroll-profile presence.
        Roles included by default: All non-admin roles (guard, so, fo, etc.)
        """
        requested_location_id = request.query_params.get("location_id")
        search = (request.query_params.get("search") or "").strip()
        roles_param = request.query_params.get("roles")
        if getattr(request.user, "is_superuser", False):
            effective_location_id = requested_location_id
        else:
            effective_location_id = str(getattr(request.user, "location_id", "") or "")
            if not effective_location_id:
                return Response({"error": "User has no assigned location"}, status=status.HTTP_400_BAD_REQUEST)

        roles_param = request.query_params.get("roles")
        role_param = request.query_params.get("role")
        search = (request.query_params.get("search") or "").strip()
        user_id = request.query_params.get("user_id") or request.query_params.get("id") or request.query_params.get("guard")

        # Start with base queryset
        users_qs = User.objects.filter(is_active=True, is_deleted=False).select_related("location")

        # Admin restriction: Only superusers see Admins in employee lists
        if not request.user.is_superuser:
            users_qs = users_qs.exclude(role__iexact='admin')

        if user_id:
            users_qs = users_qs.filter(id=user_id)

        if roles_param:
            requested_roles = [r.strip().lower() for r in roles_param.split(",") if r.strip()]
            users_qs = users_qs.filter(role__in=requested_roles)
        elif role_param and role_param.lower() != 'all':
            users_qs = users_qs.filter(role__iexact=role_param)
        else:
            # Re-confirm: Default hide admin if not already excluded
            if not request.user.is_superuser:
                users_qs = users_qs.exclude(role__iexact='admin')

        if effective_location_id:
            users_qs = users_qs.filter(location_id=effective_location_id)

        if search:
            users_qs = users_qs.filter(
                Q(name__icontains=search) |
                Q(email__icontains=search) |
                Q(phone_no__icontains=search) |
                Q(employee_code__icontains=search)
            )

        active_profile_subquery = EmployeePayrollProfile.objects.filter(
            user_id=OuterRef("id"),
            is_active=True,
        )
        users_qs = users_qs.annotate(
            has_payroll_profile=Exists(active_profile_subquery),
            payroll_profile_id=Subquery(active_profile_subquery.values("id")[:1]),
        ).order_by("name", "email")

        users = list(users_qs)
        user_ids = [u.id for u in users]

        profile_map = {
            str(p.user_id): p
            for p in EmployeePayrollProfile.objects.filter(
                user_id__in=user_ids,
                is_active=True,
            ).only("user_id", "default_field_config_id", "default_template_id")
        }

        settlement_month = (
            request.query_params.get("settlement_month")
            or request.query_params.get("month")
            or ""
        ).strip()
        if not settlement_month:
            user_tz = get_user_timezone_from_request(
                request, location_id=effective_location_id
            )
            settlement_month = get_user_today(user_tz).strftime("%Y-%m")
        else:
            try:
                year, mon = [int(x) for x in settlement_month.split("-")]
                if not (1 <= mon <= 12):
                    raise ValueError
            except (ValueError, TypeError):
                return Response(
                    {"error": "settlement_month must be in YYYY-MM format"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        outstanding_map = get_outstanding_advances_bulk(user_ids, settlement_month)

        result = [
            {
                "id": str(u.id),
                "name": u.name,
                "email": u.email,
                "phone_no": u.phone_no,
                "employee_code": u.employee_code,
                "role": u.role,
                "location_id": str(u.location_id) if u.location_id else None,
                "location_name": getattr(u.location, "name", None),
                "has_payroll_profile": bool(getattr(u, "has_payroll_profile", False)),
                "payroll_profile_id": str(u.payroll_profile_id) if getattr(u, "payroll_profile_id", None) else None,
                "default_field_config_id": (
                    str(profile_map[str(u.id)].default_field_config_id)
                    if profile_map.get(str(u.id)) and profile_map[str(u.id)].default_field_config_id
                    else None
                ),
                "default_template_id": (
                    str(profile_map[str(u.id)].default_template_id)
                    if profile_map.get(str(u.id)) and profile_map[str(u.id)].default_template_id
                    else None
                ),
                "outstanding_advance": str(outstanding_map.get(str(u.id), Decimal("0"))),
                "settlement_month": settlement_month,
            }
            for u in users
        ]
        return Response(result, status=status.HTTP_200_OK)

    @action(detail=False, methods=["get"], url_path="bulk-ready")
    def bulk_ready(self, request):
        """
        Check whether selected location has required payroll setup for bulk generation:
        - template exists
        - active field config exists
        - at least one visible non-deleted field in active config
        """
        requested_location_id = request.query_params.get("location_id")
        if getattr(request.user, "is_superuser", False):
            effective_location_id = requested_location_id
        else:
            effective_location_id = str(getattr(request.user, "location_id", "") or "")

        if not effective_location_id:
            return Response(
                {
                    "ready": False,
                    "location_id": None,
                    "has_template": False,
                    "template_id": None,
                    "has_active_field_config": False,
                    "active_field_config_id": None,
                    "has_visible_fields": False,
                    "message": "Location is required",
                },
                status=status.HTTP_200_OK,
            )

        template_exists = PayslipTemplate.objects.filter(
            location_id=effective_location_id,
            is_deleted=False,
        ).exists()
        active_config = PayslipFieldConfig.objects.filter(
            location_id=effective_location_id,
            is_deleted=False,
            is_active=True,
        ).order_by("config_name").first()
        visible_fields_exists = False
        if active_config:
            visible_fields_exists = PayslipField.objects.filter(
                field_config=active_config,
                is_deleted=False,
                is_visible=True,
            ).exists()

        ready = bool(template_exists and active_config and visible_fields_exists)
        msg = (
            "Ready for bulk payslip generation"
            if ready
            else "Template/active field config/visible fields missing for this location"
        )
        return Response(
            {
                "ready": ready,
                "location_id": effective_location_id,
                "has_template": template_exists,
                "template_id": str(
                    PayslipTemplate.objects.filter(
                        location_id=effective_location_id,
                        is_deleted=False,
                    ).values_list("id", flat=True).first()
                ) if template_exists else None,
                "has_active_field_config": bool(active_config),
                "active_field_config_id": str(active_config.id) if active_config else None,
                "has_visible_fields": bool(visible_fields_exists),
                "message": msg,
            },
            status=status.HTTP_200_OK,
        )


class PayslipTemplateViewSet(AdminOnlyMixin, viewsets.ModelViewSet):
    queryset = PayslipTemplate.objects.select_related("location").filter(is_deleted=False)
    serializer_class = PayslipTemplateSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        location_id = self.request.query_params.get("location_id")
        if location_id:
            qs = qs.filter(location_id=location_id)
        return qs

    def perform_create(self, serializer):
        actor = self.request.user
        has_logo = "company_logo" in serializer.validated_data
        location = serializer.validated_data.get("location")
        org_id = getattr(location, "id", None) if location is not None else None
        action = "upload" if has_logo else "create"
        audit_payslip_attempt(
            action,
            actor=actor,
            template_id=None,
            org_id=org_id,
            has_logo=has_logo,
        )
        from authapp.permission_catalog import require_any_detailed_permission

        require_any_detailed_permission(
            self.request,
            [
                ("Payslip", "payslip_template", None, "create"),
                ("Payslip", "salary_setup", None, "create_default_config"),
            ],
        )
        instance = serializer.save(created_by=actor, modified_by=actor)
        audit_payslip_success(
            action,
            actor=actor,
            template_id=getattr(instance, "id", None),
            org_id=getattr(instance, "location_id", None) or org_id,
            has_logo=bool(getattr(instance, "company_logo", None)),
        )

    def perform_update(self, serializer):
        actor = self.request.user
        has_logo = "company_logo" in serializer.validated_data
        instance = serializer.instance
        org_id = getattr(instance, "location_id", None)
        location = serializer.validated_data.get("location")
        if location is not None:
            org_id = getattr(location, "id", None)
        action = "upload" if has_logo else "update"
        audit_payslip_attempt(
            action,
            actor=actor,
            template_id=getattr(instance, "id", None),
            org_id=org_id,
            has_logo=has_logo,
        )
        from authapp.permission_catalog import require_detailed_permission

        require_detailed_permission(self.request, "Payslip", tab="payslip_template", action="edit")
        instance = serializer.save(modified_by=actor)
        audit_payslip_success(
            action,
            actor=actor,
            template_id=getattr(instance, "id", None),
            org_id=getattr(instance, "location_id", None) or org_id,
            has_logo=bool(getattr(instance, "company_logo", None)),
        )

    def perform_destroy(self, instance):
        instance.is_deleted = True
        instance.modified_by = self.request.user
        instance.save(update_fields=["is_deleted", "modified_by", "modified_on"])


class PayslipFieldConfigViewSet(AdminOnlyMixin, viewsets.ModelViewSet):
    queryset = PayslipFieldConfig.objects.select_related("location").filter(is_deleted=False)
    serializer_class = PayslipFieldConfigSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        location_id = self.request.query_params.get("location_id")
        if location_id:
            qs = qs.filter(location_id=location_id)
        return qs

    def perform_create(self, serializer):
        from authapp.permission_catalog import require_detailed_permission

        require_detailed_permission(self.request, "Payslip", tab="salary_setup", action="add_template")
        serializer.save(created_by=self.request.user, modified_by=self.request.user)

    def perform_update(self, serializer):
        from authapp.permission_catalog import require_detailed_permission

        require_detailed_permission(self.request, "Payslip", tab="salary_setup", action="edit_template")
        serializer.save(modified_by=self.request.user)

    def perform_destroy(self, instance):
        from authapp.permission_catalog import require_detailed_permission

        require_detailed_permission(self.request, "Payslip", tab="salary_setup", action="delete_template")
        instance.is_deleted = True
        instance.modified_by = self.request.user
        instance.save(update_fields=["is_deleted", "modified_by", "modified_on"])

    @action(detail=False, methods=["post"], url_path="create-default")
    def create_default(self, request):
        """
        Create a basic default config for a location if none exists.
        """
        from authapp.permission_catalog import require_detailed_permission

        require_detailed_permission(request, "Payslip", tab="salary_setup", action="create_default_config")
        location_id = request.data.get("location_id")
        if not location_id:
            return Response({"error": "location_id is required"}, status=status.HTTP_400_BAD_REQUEST)

        existing = PayslipFieldConfig.objects.filter(
            location_id=location_id,
            is_deleted=False,
        ).first()
        if existing:
            return Response({"error": "Field config already exists for this location"}, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            PayslipTemplate.objects.get_or_create(
                location_id=location_id,
                defaults={
                    "company_name": "GTMS",
                    "header_text": "Payslip",
                    "created_by": request.user,
                    "modified_by": request.user,
                    "is_deleted": False,
                },
            )
            config = PayslipFieldConfig.objects.create(
                location_id=location_id,
                config_name="Default Salary Config",
                description="Default salary setup",
                is_active=True,
                created_by=request.user,
            )
            defaults = [
                ("Basic Salary", "BASIC", "EARNING", "PERCENTAGE", "60", 1),
                ("House Rent Allowance", "HRA", "EARNING", "PERCENTAGE", "20", 2),
                ("Conveyance", "CONVEYANCE", "EARNING", "PERCENTAGE", "10", 3),
                ("Medical", "MEDICAL", "EARNING", "PERCENTAGE", "10", 4),
                ("Provident Fund", "PF", "DEDUCTION", "FORMULA", "BASIC * Decimal('0.12')", 5),
                ("Professional Tax", "PT", "DEDUCTION", "FIXED", "200", 6),
                ("Absent Deduction", "ABSENT_DEDUCTION", "DEDUCTION", "FORMULA", "(gross_salary / month_days) * absent_days", 7),
                ("Month Days", "MONTH_DAYS", "INFO", "FORMULA", "month_days", 8),
                ("Working Days", "WORKING_DAYS", "INFO", "FORMULA", "working_days", 9),
                ("Present Days", "PRESENT_DAYS", "INFO", "FORMULA", "present_days", 10),
                ("Half Days", "HALF_DAYS", "INFO", "FORMULA", "half_days", 11),
                ("Absent Days", "ABSENT_DAYS", "INFO", "FORMULA", "absent_days", 12),
                ("Paid Days", "PAID_DAYS", "INFO", "FORMULA", "paid_days", 13),
            ]
            for field_name, field_code, field_type, value_type, value, display_order in defaults:
                PayslipField.objects.create(
                    field_config=config,
                    field_name=field_name,
                    field_code=field_code,
                    field_type=field_type,
                    value_type=value_type,
                    value=value,
                    display_order=display_order,
                    is_visible=True,
                )

        return Response(PayslipFieldConfigSerializer(config).data, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=["post"], url_path="bootstrap-default")
    def bootstrap_default(self, request):
        """
        Ensure payslip setup for a location:
        1) default template
        2) default field-config
        3) default fields if missing
        """
        from authapp.permission_catalog import require_detailed_permission

        require_detailed_permission(request, "Payslip", tab="salary_setup", action="create_default_config")
        location_id = request.data.get("location_id")
        if not location_id:
            return Response({"error": "location_id is required"}, status=status.HTTP_400_BAD_REQUEST)

        template, template_created = PayslipTemplate.objects.get_or_create(
            location_id=location_id,
            defaults={
                "company_name": "GTMS",
                "header_text": "Payslip",
                "created_by": request.user,
                "modified_by": request.user,
                "is_deleted": False,
            },
        )
        if template.is_deleted:
            template.is_deleted = False
            template.modified_by = request.user
            template.save(update_fields=["is_deleted", "modified_by", "modified_on"])
            template_created = True

        config = PayslipFieldConfig.objects.filter(
            location_id=location_id,
            is_deleted=False,
            config_name="Default Salary Config",
        ).first()
        config_created = False
        if not config:
            config = PayslipFieldConfig.objects.create(
                location_id=location_id,
                config_name="Default Salary Config",
                description="Default salary setup",
                is_active=True,
                created_by=request.user,
                modified_by=request.user,
            )
            config_created = True

        default_fields = [
            ("Basic Salary", "BASIC", "EARNING", "PERCENTAGE", "60", 1),
            ("House Rent Allowance", "HRA", "EARNING", "PERCENTAGE", "20", 2),
            ("Conveyance", "CONVEYANCE", "EARNING", "PERCENTAGE", "10", 3),
            ("Medical", "MEDICAL", "EARNING", "PERCENTAGE", "10", 4),
            ("Provident Fund", "PF", "DEDUCTION", "FORMULA", "BASIC * Decimal('0.12')", 5),
            ("Professional Tax", "PT", "DEDUCTION", "FIXED", "200", 6),
            ("Absent Deduction", "ABSENT_DEDUCTION", "DEDUCTION", "FORMULA", "(gross_salary / month_days) * absent_days", 7),
            ("Month Days", "MONTH_DAYS", "INFO", "FORMULA", "month_days", 8),
            ("Working Days", "WORKING_DAYS", "INFO", "FORMULA", "working_days", 9),
            ("Present Days", "PRESENT_DAYS", "INFO", "FORMULA", "present_days", 10),
            ("Half Days", "HALF_DAYS", "INFO", "FORMULA", "half_days", 11),
            ("Absent Days", "ABSENT_DAYS", "INFO", "FORMULA", "absent_days", 12),
            ("Paid Days", "PAID_DAYS", "INFO", "FORMULA", "paid_days", 13),
        ]
        created_field_codes = []
        for field_name, field_code, field_type, value_type, value, display_order in default_fields:
            field_obj, was_created = PayslipField.objects.get_or_create(
                field_config=config,
                field_code=field_code,
                defaults={
                    "field_name": field_name,
                    "field_type": field_type,
                    "value_type": value_type,
                    "value": value,
                    "display_order": display_order,
                    "is_visible": True,
                    "is_deleted": False,
                },
            )
            # If default row exists but was soft-deleted, restore it.
            if not was_created and field_obj.is_deleted:
                field_obj.is_deleted = False
                field_obj.field_name = field_name
                field_obj.field_type = field_type
                field_obj.value_type = value_type
                field_obj.value = value
                field_obj.display_order = display_order
                field_obj.is_visible = True
                field_obj.save(
                    update_fields=[
                        "is_deleted",
                        "field_name",
                        "field_type",
                        "value_type",
                        "value",
                        "display_order",
                        "is_visible",
                        "modified_on",
                    ]
                )
                created_field_codes.append(field_code)
            if was_created:
                created_field_codes.append(field_code)

        visible_fields_count = PayslipField.objects.filter(
            field_config=config,
            is_deleted=False,
            is_visible=True,
        ).count()

        return Response(
            {
                "message": "Bootstrap completed",
                "location_id": location_id,
                "template_created": template_created,
                "field_config_created": config_created,
                "created_fields": created_field_codes,
                "template_id": str(template.id),
                "field_config_id": str(config.id),
                "visible_fields_count": visible_fields_count,
            },
            status=status.HTTP_200_OK,
        )

    @action(detail=False, methods=["post"], url_path="bootstrap-hourly")
    def bootstrap_hourly(self, request):
        """
        Ensure a simple hourly payslip setup for a location.
        Hourly wages are calculated from exact worked minutes:
        hourly_rate * worked_minutes / 60.
        """
        from authapp.permission_catalog import require_detailed_permission

        require_detailed_permission(request, "Payslip", tab="salary_setup", action="create_default_config")
        location_id = request.data.get("location_id")
        if not location_id:
            return Response({"error": "location_id is required"}, status=status.HTTP_400_BAD_REQUEST)

        template, template_created = PayslipTemplate.objects.get_or_create(
            location_id=location_id,
            defaults={
                "company_name": "GTMS",
                "header_text": "Payslip",
                "created_by": request.user,
                "modified_by": request.user,
                "is_deleted": False,
            },
        )
        if template.is_deleted:
            template.is_deleted = False
            template.modified_by = request.user
            template.save(update_fields=["is_deleted", "modified_by", "modified_on"])
            template_created = True

        config = PayslipFieldConfig.objects.filter(
            location_id=location_id,
            is_deleted=False,
            config_name="Hourly Salary Config",
        ).first()
        config_created = False
        if not config:
            config = PayslipFieldConfig.objects.create(
                location_id=location_id,
                config_name="Hourly Salary Config",
                description="Hourly salary setup using attendance worked minutes",
                is_active=True,
                created_by=request.user,
                modified_by=request.user,
            )
            config_created = True

        hourly_fields = [
            ("Hourly Wages", "HOURLY_WAGES", "EARNING", "FORMULA", "(hourly_rate * worked_minutes) / Decimal('60')", 1),
            ("Hourly Rate", "HOURLY_RATE", "INFO", "FORMULA", "hourly_rate", 2),
            ("Worked Minutes", "WORKED_MINUTES", "INFO", "FORMULA", "worked_minutes", 3),
            ("Paid Hours", "PAID_HOURS", "INFO", "FORMULA", "paid_hours", 4),
            ("Present Days", "PRESENT_DAYS", "INFO", "FORMULA", "present_days", 5),
            ("Paid Days", "PAID_DAYS", "INFO", "FORMULA", "paid_days", 6),
        ]
        created_field_codes = []
        for field_name, field_code, field_type, value_type, value, display_order in hourly_fields:
            field_obj, was_created = PayslipField.objects.get_or_create(
                field_config=config,
                field_code=field_code,
                defaults={
                    "field_name": field_name,
                    "field_type": field_type,
                    "value_type": value_type,
                    "value": value,
                    "display_order": display_order,
                    "is_visible": True,
                    "is_deleted": False,
                },
            )
            if not was_created and field_obj.is_deleted:
                field_obj.is_deleted = False
                field_obj.field_name = field_name
                field_obj.field_type = field_type
                field_obj.value_type = value_type
                field_obj.value = value
                field_obj.display_order = display_order
                field_obj.is_visible = True
                field_obj.save(
                    update_fields=[
                        "is_deleted",
                        "field_name",
                        "field_type",
                        "value_type",
                        "value",
                        "display_order",
                        "is_visible",
                        "modified_on",
                    ]
                )
                created_field_codes.append(field_code)
            if was_created:
                created_field_codes.append(field_code)

        visible_fields_count = PayslipField.objects.filter(
            field_config=config,
            is_deleted=False,
            is_visible=True,
        ).count()

        return Response(
            {
                "message": "Hourly bootstrap completed",
                "location_id": location_id,
                "template_created": template_created,
                "field_config_created": config_created,
                "created_fields": created_field_codes,
                "template_id": str(template.id),
                "field_config_id": str(config.id),
                "visible_fields_count": visible_fields_count,
            },
            status=status.HTTP_200_OK,
        )


class PayslipFieldViewSet(AdminOnlyMixin, viewsets.ModelViewSet):
    queryset = PayslipField.objects.select_related("field_config").filter(is_deleted=False)
    serializer_class = PayslipFieldSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        field_config_id = self.request.query_params.get("field_config_id")
        if field_config_id:
            qs = qs.filter(field_config_id=field_config_id)
        return qs.order_by("display_order", "field_name")

    def perform_create(self, serializer):
        from authapp.permission_catalog import require_detailed_permission

        require_detailed_permission(self.request, "Payslip", tab="salary_setup", action="add_field")
        super().perform_create(serializer)

    def perform_update(self, serializer):
        from authapp.permission_catalog import require_detailed_permission

        require_detailed_permission(self.request, "Payslip", tab="salary_setup", action="edit_field")
        super().perform_update(serializer)

    def perform_destroy(self, instance):
        from authapp.permission_catalog import require_detailed_permission

        require_detailed_permission(self.request, "Payslip", tab="salary_setup", action="delete_field")
        instance.is_deleted = True
        instance.save(update_fields=["is_deleted", "modified_on"])

    @action(detail=False, methods=["post"], url_path="bulk-upsert")
    def bulk_upsert(self, request):
        """
        Bulk create/update fields for one field config.
        Accepts: { field_config_id, fields: [{id?, field_name, field_code, field_type, value_type, value, display_order, is_visible}] }
        """
        from authapp.permission_catalog import require_detailed_permission

        require_detailed_permission(request, "Payslip", tab="salary_setup", action="save_pending_fields")
        field_config_id = request.data.get("field_config_id")
        fields = request.data.get("fields")
        if not field_config_id:
            return Response({"error": "field_config_id is required"}, status=status.HTTP_400_BAD_REQUEST)
        if not isinstance(fields, list) or len(fields) == 0:
            return Response({"error": "fields must be a non-empty list"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            field_config = PayslipFieldConfig.objects.get(id=field_config_id, is_deleted=False)
        except PayslipFieldConfig.DoesNotExist:
            return Response({"error": "Field config not found"}, status=status.HTTP_404_NOT_FOUND)

        upserted = []
        failed = []
        with transaction.atomic():
            for idx, raw in enumerate(fields):
                row = dict(raw or {})
                row["field_config"] = field_config.id
                field_id = row.get("id")
                try:
                    if field_id:
                        instance = PayslipField.objects.filter(id=field_id, field_config=field_config, is_deleted=False).first()
                        if not instance:
                            failed.append({"index": idx, "field_name": row.get("field_name"), "reason": "Field not found"})
                            continue
                        serializer = PayslipFieldSerializer(instance, data=row, partial=True)
                    else:
                        serializer = PayslipFieldSerializer(data=row)

                    if serializer.is_valid():
                        obj = serializer.save()
                        upserted.append(PayslipFieldSerializer(obj).data)
                    else:
                        failed.append(
                            {
                                "index": idx,
                                "field_name": row.get("field_name"),
                                "reason": "; ".join(
                                    [f"{k}: {', '.join([str(vv) for vv in v]) if isinstance(v, list) else v}" for k, v in serializer.errors.items()]
                                ),
                            }
                        )
                except Exception as exc:
                    failed.append({"index": idx, "field_name": row.get("field_name"), "reason": str(exc)})

        return Response(
            {
                "message": f"{len(upserted)} upserted, {len(failed)} failed",
                "upserted_count": len(upserted),
                "failed_count": len(failed),
                "upserted": upserted,
                "failed": failed,
            },
            status=status.HTTP_200_OK,
        )


class PayslipRecordViewSet(AdminOnlyMixin, viewsets.ModelViewSet):
    queryset = PayslipRecord.objects.select_related("user", "location", "payroll_profile", "template", "field_config").all()
    serializer_class = PayslipRecordSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        month = self.request.query_params.get("month")
        location_id = self.request.query_params.get("location_id")
        user_id = self.request.query_params.get("user_id") or self.request.query_params.get("id") or self.request.query_params.get("guard")
        status_q = self.request.query_params.get("status")
        if month:
            qs = qs.filter(month=month)
        if location_id:
            qs = qs.filter(location_id=location_id)
        if user_id:
            qs = qs.filter(user_id=user_id)
        if status_q:
            qs = qs.filter(status=status_q)
        
        # New advanced filters
        role = self.request.query_params.get("role")
        search = self.request.query_params.get("search")
        
        if role and role.lower() != 'all':
            qs = qs.filter(user__role__iexact=role)
        
        if search:
            qs = qs.filter(
                Q(user__name__icontains=search) | 
                Q(user__employee_code__icontains=search)
            )
            
        return qs

    def _resolve_template(self, location_id, template_id):
        if template_id:
            return PayslipTemplate.objects.filter(
                id=template_id,
                location_id=location_id,
                is_deleted=False,
            ).first()
        return PayslipTemplate.objects.filter(location_id=location_id, is_deleted=False).first()

    def _resolve_field_config(self, location_id, field_config_id):
        if field_config_id:
            return PayslipFieldConfig.objects.filter(
                id=field_config_id,
                location_id=location_id,
                is_deleted=False,
            ).first()
        return PayslipFieldConfig.objects.filter(location_id=location_id, is_deleted=False, is_active=True).order_by("config_name").first()

    # Enforce workflow APIs instead of generic CRUD mutations for records.
    def create(self, request, *args, **kwargs):
        return Response({"error": "Use /records/generate/ to create payslip records"}, status=status.HTTP_405_METHOD_NOT_ALLOWED)

    def update(self, request, *args, **kwargs):
        return Response({"error": "Direct update is not allowed; use workflow actions"}, status=status.HTTP_405_METHOD_NOT_ALLOWED)

    def partial_update(self, request, *args, **kwargs):
        return Response({"error": "Direct patch is not allowed; use workflow actions"}, status=status.HTTP_405_METHOD_NOT_ALLOWED)

    def destroy(self, request, *args, **kwargs):
        return Response({"error": "Direct delete is not allowed for payslip records"}, status=status.HTTP_405_METHOD_NOT_ALLOWED)

    def _can_edit_record(self, record):
        return record.status in ("DRAFT", "APPROVED")

    def _save_pdf_snapshot(self, record):
        """
        Save/replace record PDF in media storage and persist path in record.pdf_file.
        """
        pdf_bytes = build_simple_payslip_pdf_bytes(record)
        filename = f"payslip_{record.user_id}_{record.month}.pdf"

        # Delete old file when regenerating
        if record.pdf_file and getattr(record.pdf_file, "name", None):
            record.pdf_file.delete(save=False)

        record.pdf_file.save(filename, ContentFile(pdf_bytes), save=False)

    def _generate_for_user(self, *, employee, month, field_config_id, template_id, request, advance_recovery=None):
        profile = EmployeePayrollProfile.objects.filter(user=employee, is_active=True).first()
        if not profile:
            return None, {"error": "Active payroll profile not found for employee"}, status.HTTP_400_BAD_REQUEST

        preferred_template_id = template_id or profile.default_template_id
        template = self._resolve_template(profile.location_id, preferred_template_id)
        if not template:
            return None, {"error": "Payslip template not found for location"}, status.HTTP_400_BAD_REQUEST

        preferred_field_config_id = field_config_id or profile.default_field_config_id
        field_config = self._resolve_field_config(profile.location_id, preferred_field_config_id)
        if not field_config:
            return None, {"error": "Payslip field config not found for location"}, status.HTTP_400_BAD_REQUEST

        salary_type = profile.salary_type or "monthly"
        user_tz = get_user_timezone_from_request(request, location_id=profile.location_id)
        if salary_type == "hourly":
            attendance_snapshot = calculate_hourly_attendance_from_master(
                employee,
                month,
                user_tz,
                location_id=profile.location_id,
            )
        else:
            attendance_snapshot = calculate_attendance_from_master(employee, month, user_tz)

        fields = PayslipField.objects.filter(field_config=field_config, is_deleted=False, is_visible=True).order_by("display_order")
        calc = calculate_salary_fields(
            profile.gross_salary,
            fields,
            attendance_snapshot,
            salary_type=salary_type,
            hourly_rate=profile.hourly_rate,
        )

        monthly_net = calc["net_pay"]
        outstanding = get_outstanding_advance(employee.id, month)
        quick_paid = get_quick_paid_total(employee.id, month)
        advance_given = get_advance_given_total(employee.id, month)
        advance_recovered_so_far = get_advance_recovered_total(employee.id, month)

        settlement_base = (monthly_net - quick_paid).quantize(Decimal("0.01"))
        if advance_recovery is not None:
            requested_recovery = _to_decimal(advance_recovery, "0")
        elif outstanding > Decimal("0") and settlement_base > Decimal("0"):
            requested_recovery = min(outstanding, settlement_base)
        else:
            requested_recovery = Decimal("0")

        try:
            recovery_amt = validate_advance_recovery(
                outstanding, settlement_base, requested_recovery
            )
        except ValueError as exc:
            return None, {"error": str(exc)}, status.HTTP_400_BAD_REQUEST

        final_net = monthly_net - recovery_amt - quick_paid

        field_values = dict(calc["field_values"])
        field_values["QUICK_PAY_PAID"] = str(quick_paid.quantize(Decimal("0.01")))
        field_values["ADVANCE_GIVEN"] = str(advance_given.quantize(Decimal("0.01")))
        field_values["ADVANCE_RECOVERED_PRIOR"] = str(advance_recovered_so_far.quantize(Decimal("0.01")))
        field_values["OUTSTANDING_ADVANCE"] = str(outstanding.quantize(Decimal("0.01")))
        field_values["ADVANCE_RECOVERY"] = str(recovery_amt.quantize(Decimal("0.01")))
        field_values["MONTHLY_NET_BEFORE_SETTLEMENT"] = str(monthly_net.quantize(Decimal("0.01")))
        field_values["FINAL_NET_PAY"] = str(final_net.quantize(Decimal("0.01")))

        with transaction.atomic():
            existing = PayslipRecord.objects.filter(user=employee, month=month).first()
            if existing and existing.status == "PAID":
                return None, {"error": "This month is already marked as PAID. You cannot regenerate this payslip."}, status.HTTP_400_BAD_REQUEST

            payload = {
                "location": profile.location,
                "payroll_profile": profile,
                "field_config": field_config,
                "template": template,
                "month_days": attendance_snapshot["month_days"],
                "working_days": attendance_snapshot["working_days"],
                "present_days": attendance_snapshot["present_days"],
                "half_days": attendance_snapshot["half_days"],
                "absent_days": attendance_snapshot["absent_days"],
                "paid_days": attendance_snapshot["paid_days"],
                "salary_type": salary_type,
                "gross_salary": profile.gross_salary,
                "hourly_rate": profile.hourly_rate,
                "worked_minutes": attendance_snapshot.get("worked_minutes", 0),
                "paid_hours": attendance_snapshot.get("paid_hours", Decimal("0")),
                "total_earnings": calc["total_earnings"],
                "total_deductions": calc["total_deductions"],
                "net_pay": final_net.quantize(Decimal("0.01")),
                "field_values": field_values,
                "attendance_snapshot": {
                    k: str(v) if hasattr(v, "quantize") else v for k, v in attendance_snapshot.items()
                },
                "generated_by": request.user,
                "status": existing.status if existing else "DRAFT",
            }

            if existing:
                if not self._can_edit_record(existing):
                    return None, {"error": "This payslip cannot be edited in current state."}, status.HTTP_400_BAD_REQUEST
                reverse_monthly_recoveries(existing.id)
                for key, value in payload.items():
                    setattr(existing, key, value)
                self._save_pdf_snapshot(existing)
                existing.save()
                record = existing
            else:
                record = PayslipRecord.objects.create(user=employee, month=month, **payload)
                self._save_pdf_snapshot(record)
                record.save(update_fields=["pdf_file"])

            if recovery_amt > Decimal("0"):
                from datetime import datetime

                year, mon = month.split("-")
                recovery_date = datetime(int(year), int(mon), 1).date()
                apply_advance_recoveries_fifo(
                    user_id=employee.id,
                    settlement_month=month,
                    recovery_amount=recovery_amt,
                    source_type="MONTHLY_PAYSLIP",
                    source_id=record.id,
                    recovery_date=recovery_date,
                    acting_user=request.user,
                    notes=f"Monthly payslip {month}",
                )
        return record, None, None

    @action(detail=False, methods=["post"], url_path="generate")
    def generate(self, request):
        actor = request.user
        action = "generate"
        audit_ids = ids_from_request_data(request.data, actor=actor)
        audit_payslip_attempt(action, actor=actor, **audit_ids)

        serializer = PayslipGenerateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        audit_ids = ids_from_request_data(data, actor=actor)

        try:
            employee = User.objects.get(id=data["user_id"], is_deleted=False)
        except User.DoesNotExist:
            audit_payslip_failed(
                action, actor=actor, reason="employee not found", **audit_ids
            )
            return Response({"error": "Employee not found"}, status=status.HTTP_404_NOT_FOUND)

        record, err, err_status = self._generate_for_user(
            employee=employee,
            month=data["month"],
            field_config_id=data.get("field_config_id"),
            template_id=data.get("template_id"),
            request=request,
            advance_recovery=data.get("advance_recovery"),
        )
        if err:
            audit_payslip_failed(
                action,
                actor=actor,
                reason=short_failure_reason(err),
                employee_id=getattr(employee, "id", None),
                org_id=getattr(employee, "location_id", None),
                month=data.get("month"),
            )
            return Response(err, status=err_status)

        audit_payslip_success(action, actor=actor, **ids_from_record(record, actor=actor))
        return Response(PayslipRecordSerializer(record).data, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=["post"], url_path="generate-bulk")
    def generate_bulk(self, request):
        actor = request.user
        action = "generate-bulk"
        audit_ids = ids_from_request_data(request.data, actor=actor)
        audit_payslip_attempt(
            action,
            actor=actor,
            month=audit_ids.get("month"),
            org_id=audit_ids.get("org_id"),
            generated_count=0,
            skipped_count=0,
        )

        serializer = PayslipBulkGenerateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        generated = []
        skipped = []

        def _stringify_reason(err_payload):
            if isinstance(err_payload, dict):
                if "error" in err_payload and isinstance(err_payload["error"], str):
                    return err_payload["error"]
                flat_bits = []
                for key, value in err_payload.items():
                    if isinstance(value, (list, tuple)):
                        flat_bits.append(f"{key}: {', '.join([str(v) for v in value])}")
                    else:
                        flat_bits.append(f"{key}: {value}")
                return "; ".join(flat_bits) if flat_bits else "Validation failed"
            return str(err_payload or "Validation failed")

        for user_id in data["user_ids"]:
            try:
                employee = User.objects.get(id=user_id, is_deleted=False)
            except User.DoesNotExist:
                skipped.append({"user_id": str(user_id), "employee_name": None, "reason": "Employee not found"})
                continue

            record, err, _err_status = self._generate_for_user(
                employee=employee,
                month=data["month"],
                field_config_id=data.get("field_config_id"),
                template_id=data.get("template_id"),
                request=request,
                advance_recovery=data.get("advance_recovery"),
            )
            if err:
                skipped.append(
                    {
                        "user_id": str(user_id),
                        "employee_name": employee.name,
                        "reason": _stringify_reason(err),
                    }
                )
            else:
                generated.append(PayslipRecordSerializer(record).data)

        audit_payslip_success(
            action,
            actor=actor,
            month=data.get("month"),
            org_id=data.get("location_id"),
            generated_count=len(generated),
            skipped_count=len(skipped),
        )
        return Response(
            {
                "generated_count": len(generated),
                "skipped_count": len(skipped),
                "generated": generated,
                "skipped": skipped,
                "message": f"{len(generated)} generated, {len(skipped)} skipped",
            },
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=["post"], url_path="mark-paid")
    def mark_paid(self, request, pk=None):
        from authapp.permission_catalog import require_detailed_permission

        require_detailed_permission(request, "Payslip", tab="records", nested_tab="monthly_payslips", action="mark_paid")
        actor = request.user
        action = "mark-paid"
        try:
            record = PayslipRecord.objects.get(pk=pk)
        except PayslipRecord.DoesNotExist:
            audit_payslip_attempt(action, actor=actor, record_id=pk)
            audit_payslip_failed(action, actor=actor, reason="not found", record_id=pk)
            return Response({"error": "Payslip record not found"}, status=status.HTTP_404_NOT_FOUND)

        audit_ids = ids_from_record(record, actor=actor)
        audit_payslip_attempt(action, actor=actor, **audit_ids)

        serializer = PayslipMarkPaidSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        if record.status == "PAID":
            audit_payslip_failed(action, actor=actor, reason="already paid", **audit_ids)
            return Response({"error": "Payslip is already marked as PAID"}, status=status.HTTP_400_BAD_REQUEST)
        if record.status != "APPROVED":
            audit_payslip_failed(action, actor=actor, reason="not approved", **audit_ids)
            return Response({"error": "Only APPROVED payslip can be marked as PAID"}, status=status.HTTP_400_BAD_REQUEST)

        record.paid_amount = data["paid_amount"]
        record.paid_on = data.get("paid_on") or timezone.now()
        record.payment_mode = data.get("payment_mode")
        record.payment_ref_no = data.get("payment_ref_no")
        record.payment_notes = data.get("payment_notes")
        record.status = "PAID"
        record.paid_marked_by = request.user
        self._save_pdf_snapshot(record)
        record.save()

        audit_payslip_success(action, actor=actor, **ids_from_record(record, actor=actor))
        return Response(PayslipRecordSerializer(record).data, status=status.HTTP_200_OK)

    @action(detail=True, methods=["post"], url_path="approve")
    def approve(self, request, pk=None):
        from authapp.permission_catalog import require_detailed_permission

        require_detailed_permission(request, "Payslip", tab="records", nested_tab="monthly_payslips", action="approve")
        actor = request.user
        action = "approve"
        try:
            record = PayslipRecord.objects.get(pk=pk)
        except PayslipRecord.DoesNotExist:
            audit_payslip_attempt(action, actor=actor, record_id=pk)
            audit_payslip_failed(action, actor=actor, reason="not found", record_id=pk)
            return Response({"error": "Payslip record not found"}, status=status.HTTP_404_NOT_FOUND)

        audit_ids = ids_from_record(record, actor=actor)
        audit_payslip_attempt(action, actor=actor, **audit_ids)

        serializer = PayslipApproveSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        if record.status == "PAID":
            audit_payslip_failed(action, actor=actor, reason="already paid", **audit_ids)
            return Response({"error": "PAID payslip cannot be approved again"}, status=status.HTTP_400_BAD_REQUEST)
        if record.status == "APPROVED":
            audit_payslip_failed(action, actor=actor, reason="already approved", **audit_ids)
            return Response({"error": "Payslip is already APPROVED"}, status=status.HTTP_400_BAD_REQUEST)

        record.status = "APPROVED"
        record.approved_on = timezone.now()
        record.approved_by = request.user
        if data.get("notes"):
            record.notes = data.get("notes")
        self._save_pdf_snapshot(record)
        record.save()
        audit_payslip_success(action, actor=actor, **ids_from_record(record, actor=actor))
        return Response(PayslipRecordSerializer(record).data, status=status.HTTP_200_OK)

    @action(detail=True, methods=["post"], url_path="reopen")
    def reopen(self, request, pk=None):
        """
        Move APPROVED back to DRAFT.
        PAID records remain locked.
        """
        from authapp.permission_catalog import require_detailed_permission

        require_detailed_permission(request, "Payslip", tab="records", nested_tab="monthly_payslips", action="reopen")
        actor = request.user
        action = "reopen"
        try:
            record = PayslipRecord.objects.get(pk=pk)
        except PayslipRecord.DoesNotExist:
            audit_payslip_attempt(action, actor=actor, record_id=pk)
            audit_payslip_failed(action, actor=actor, reason="not found", record_id=pk)
            return Response({"error": "Payslip record not found"}, status=status.HTTP_404_NOT_FOUND)

        audit_ids = ids_from_record(record, actor=actor)
        audit_payslip_attempt(action, actor=actor, **audit_ids)

        serializer = PayslipReopenSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        if record.status == "PAID":
            audit_payslip_failed(action, actor=actor, reason="cannot reopen", **audit_ids)
            return Response({"error": "PAID payslip cannot be reopened"}, status=status.HTTP_400_BAD_REQUEST)
        if record.status == "DRAFT":
            audit_payslip_failed(action, actor=actor, reason="already draft", **audit_ids)
            return Response({"error": "Payslip is already in DRAFT"}, status=status.HTTP_400_BAD_REQUEST)

        record.status = "DRAFT"
        record.approved_on = None
        record.approved_by = None
        if data.get("notes"):
            record.notes = data.get("notes")
        self._save_pdf_snapshot(record)
        record.save()
        audit_payslip_success(action, actor=actor, **ids_from_record(record, actor=actor))
        return Response(PayslipRecordSerializer(record).data, status=status.HTTP_200_OK)

    @action(detail=True, methods=["get"], url_path="download")
    def download(self, request, pk=None):
        from authapp.permission_catalog import require_any_detailed_permission

        require_any_detailed_permission(
            request,
            [
                ("Payslip", "records", "monthly_payslips", "view_pdf"),
                ("Payslip", "records", "monthly_payslips", "download_pdf"),
            ],
        )
        try:
            record = PayslipRecord.objects.get(pk=pk)
        except PayslipRecord.DoesNotExist:
            return Response({"error": "Payslip record not found"}, status=status.HTTP_404_NOT_FOUND)

        # Always regenerate from current template/profile data so latest
        # logo/header/footer changes are reflected in View/Download.
        self._save_pdf_snapshot(record)
        record.save(update_fields=["pdf_file", "modified_on"])

        try:
            file_handle = record.pdf_file.open("rb")
        except Exception:
            return Response({"error": "Unable to open payslip PDF"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

        download_name = f"payslip_{record.month}_{record.user_id}.pdf"
        return FileResponse(file_handle, as_attachment=True, filename=download_name, content_type="application/pdf")

    @action(detail=True, methods=["post"], url_path="edit-attendance")
    def edit_attendance(self, request, pk=None):
        from authapp.permission_catalog import require_detailed_permission

        require_detailed_permission(request, "Payslip", tab="records", nested_tab="monthly_payslips", action="edit_attendance")
        try:
            record = PayslipRecord.objects.get(pk=pk)
        except PayslipRecord.DoesNotExist:
            return Response({"error": "Payslip record not found"}, status=status.HTTP_404_NOT_FOUND)

        if not self._can_edit_record(record):
            return Response({"error": "This payslip cannot be edited in current state."}, status=status.HTTP_400_BAD_REQUEST)
        if record.salary_type == "hourly":
            return Response(
                {"error": "Hourly payslips are calculated from worked minutes and cannot be edited with day-based attendance."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = PayslipRecordAttendanceEditSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        present_days = Decimal(data["present_days"])
        half_days = Decimal(data["half_days"])
        absent_days = Decimal(data["absent_days"])
        working_days = present_days + absent_days + (half_days * Decimal("0.5"))
        paid_days = present_days + (half_days * Decimal("0.5"))

        month_days = Decimal(str(record.month_days or 0))
        if working_days > month_days:
            return Response(
                {
                    "error": (
                        f"Invalid days: present + absent + (half x 0.5) ({working_days}) "
                        f"cannot exceed month days ({month_days})."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        attendance_snapshot = {
            "month_days": record.month_days,
            "working_days": working_days,
            "present_days": present_days,
            "half_days": half_days,
            "absent_days": absent_days,
            "paid_days": paid_days,
        }

        fields = PayslipField.objects.filter(
            field_config=record.field_config,
            is_deleted=False,
            is_visible=True,
        ).order_by("display_order")
        calc = calculate_salary_fields(
            record.gross_salary,
            fields,
            attendance_snapshot,
            salary_type=record.salary_type,
            hourly_rate=record.hourly_rate,
        )

        with transaction.atomic():
            record.working_days = working_days
            record.present_days = present_days
            record.half_days = half_days
            record.absent_days = absent_days
            record.paid_days = paid_days
            record.total_earnings = calc["total_earnings"]
            record.total_deductions = calc["total_deductions"]
            record.net_pay = calc["net_pay"]
            record.field_values = calc["field_values"]
            record.attendance_snapshot = {
                k: str(v) if hasattr(v, "quantize") else v for k, v in attendance_snapshot.items()
            }
            self._save_pdf_snapshot(record)
            record.save()

        return Response(PayslipRecordSerializer(record).data, status=status.HTTP_200_OK)


class HourlyWageSummaryReportView(AdminOnlyMixin, APIView):
    """Read-only Quick Pay Report export (today, this month, or custom date range)."""

    def _build_context(self, request):
        params = request.query_params
        location_id = params.get("location_id")
        if not location_id:
            if getattr(request.user, "is_superuser", False):
                raise ValueError("location_id is required")
            location_id = str(getattr(request.user, "location_id", "") or "")
        if not location_id:
            raise ValueError("location_id is required")

        date_filter = params.get("date_filter", "today")
        user_tz = get_user_timezone_from_request(request, location_id=location_id)
        start_date, end_date = resolve_quick_pay_date_range(
            date_filter,
            params.get("start_date"),
            params.get("end_date"),
            user_tz,
        )
        user_ids_raw = params.get("user_ids")
        user_ids = None
        if user_ids_raw:
            user_ids = [part.strip() for part in str(user_ids_raw).split(",") if part.strip()]

        field_config_overrides = None
        field_config_map_raw = params.get("field_config_map")
        if field_config_map_raw:
            import json

            try:
                parsed = json.loads(field_config_map_raw)
            except json.JSONDecodeError as exc:
                raise ValueError("field_config_map must be valid JSON") from exc
            if isinstance(parsed, dict):
                field_config_overrides = {
                    str(user_id): str(config_id)
                    for user_id, config_id in parsed.items()
                    if user_id and config_id
                }

        advance_recovery_overrides = None
        advance_recovery_map_raw = params.get("advance_recovery_map")
        if advance_recovery_map_raw:
            import json

            try:
                parsed_recovery = json.loads(advance_recovery_map_raw)
            except json.JSONDecodeError as exc:
                raise ValueError("advance_recovery_map must be valid JSON") from exc
            if isinstance(parsed_recovery, dict):
                advance_recovery_overrides = {
                    str(user_id): parsed_recovery[user_id]
                    for user_id in parsed_recovery
                    if user_id is not None
                }

        context = gather_quick_pay_report_context(
            location_id=location_id,
            start_date=start_date,
            end_date=end_date,
            user_tz=user_tz,
            acting_user=request.user,
            search=params.get("search"),
            role=params.get("role"),
            date_filter=date_filter,
            user_ids=user_ids,
            field_config_overrides=field_config_overrides,
            advance_recovery_overrides=advance_recovery_overrides,
        )
        if not context.get("hourly_rows") and not context.get("monthly_rows"):
            raise ValueError(
                "No quick pay data found for the selected period. "
                "Ensure employees have active payroll profiles and attendance in the period."
            )
        return context, start_date, end_date

    def get(self, request, export_format):
        try:
            context, start_date, end_date = self._build_context(request)
            persist = str(request.query_params.get("persist", "true")).lower() not in ("false", "0", "no")
            if export_format == "excel":
                from .hourly_wage_summary_excel import generate_hourly_wage_summary_excel_internal

                result = generate_hourly_wage_summary_excel_internal(context)
                content_type = (
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                )
                ext = "xlsx"
            elif export_format == "pdf":
                from .hourly_wage_summary_pdf import generate_hourly_wage_summary_pdf_internal

                result = generate_hourly_wage_summary_pdf_internal(context)
                content_type = "application/pdf"
                ext = "pdf"
            else:
                return Response({"error": "Invalid export format"}, status=status.HTTP_400_BAD_REQUEST)

            if persist:
                from .advance_services import persist_quick_pay_disbursements

                location_id = request.query_params.get("location_id")
                if not location_id and not getattr(request.user, "is_superuser", False):
                    location_id = str(getattr(request.user, "location_id", "") or "")

                all_rows = (context.get("hourly_rows") or []) + (context.get("monthly_rows") or [])
                field_config_by_user = {}
                salary_type_by_user = {}
                attendance_by_user = {}
                for row in all_rows:
                    uid = str(row.get("user_id"))
                    if row.get("field_config_id"):
                        field_config_by_user[uid] = row.get("field_config_id")
                    salary_type_by_user[uid] = row.get("salary_type") or "monthly"
                    attendance_by_user[uid] = row.get("attendance_snapshot") or {}

                persist_quick_pay_disbursements(
                    rows=all_rows,
                    location_id=location_id,
                    settlement_month=context.get("settlement_month") or settlement_month_from_date(end_date),
                    period_start=start_date,
                    period_end=end_date,
                    date_filter=request.query_params.get("date_filter", "today"),
                    export_format=export_format,
                    acting_user=request.user,
                    field_config_by_user=field_config_by_user,
                    salary_type_by_user=salary_type_by_user,
                    attendance_by_user=attendance_by_user,
                )

            with open(result["file_path"], "rb") as fh:
                content = fh.read()
            if start_date == end_date:
                period_slug = start_date.strftime("%Y%m%d")
            else:
                period_slug = f"{start_date.strftime('%Y%m%d')}_{end_date.strftime('%Y%m%d')}"
            filename = f"quick_pay_report_{period_slug}.{ext}"
            response = HttpResponse(content, content_type=content_type)
            response["Content-Disposition"] = f'attachment; filename="{filename}"'
            return response
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as exc:
            return Response(
                {"error": f"Failed to generate quick pay report: {exc}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

