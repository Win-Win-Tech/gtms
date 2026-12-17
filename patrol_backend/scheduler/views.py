import uuid

from rest_framework import viewsets, status as http_status
from django.db.models import Q, F
from .models import Location, LocationSite, Shift, Assignment, Checkpoint, SiteSetting, Vendor
from checkin.models import CheckIn
from .serializers import (
    LocationSerializer,
    ShiftSerializer,
    AssignmentSerializer,
    CheckpointSerializer,
    SiteSettingSerializer,
    LocationSiteSerializer,
    VendorSerializer,
)
from authapp.permission_catalog import require_any_detailed_permission, require_detailed_permission
from .audit_helpers import (
    audit_scheduler_attempt,
    audit_scheduler_failed,
    audit_scheduler_success,
)
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.permissions import AllowAny
from django.utils.timezone import now, make_aware
from rest_framework.exceptions import ValidationError
from datetime import datetime, timedelta
import pytz
import logging
from calendar import monthrange
from collections import defaultdict
from openpyxl import Workbook
from openpyxl.utils import get_column_letter
from django.http import HttpResponse
from patrol_backend.utils.timezone_utils import (
    get_user_timezone_from_request,
    get_user_today,
    get_user_now,
    combine_date_time_in_user_tz,
    to_user_timezone,
    convert_date_range_to_utc
)

logger = logging.getLogger(__name__)
from datetime import date


def _request_actor(request):
    user = getattr(request, "user", None)
    if user is not None and getattr(user, "is_authenticated", False):
        return user
    return None


def _parse_location_uuid(location_id):
    """
    Return (uuid|None, error_code|None).
    error_code is 'missing' or 'invalid' for null/all/undefined/non-UUID strings.
    """
    if location_id is None:
        return None, 'missing'
    s = str(location_id).strip()
    if not s or s.lower() in ('null', 'undefined', 'all', 'none'):
        return None, 'invalid'
    try:
        return uuid.UUID(s), None
    except (ValueError, TypeError, AttributeError):
        return None, 'invalid'


def _parse_version_tuple(raw):
    """Parse '1.2.3' / '1.2' / 'v1.0.0' into a comparable int tuple."""
    s = str(raw or "").strip().lstrip("vV")
    if not s:
        return None
    parts = []
    for piece in s.split("."):
        num = ""
        for ch in piece:
            if ch.isdigit():
                num += ch
            else:
                break
        if not num:
            return None
        parts.append(int(num))
    return tuple(parts) if parts else None


def _truthy_setting(value):
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


class AppVersionCheckView(APIView):
    """
    Public (no auth) app version check for mobile clients.

    GET/POST ?app_version=1.0.0  (or JSON body { "app_version": "1.0.0" })

    Compares client version with global SiteSetting key `app_version`.
    Also returns global `force_update` true/false.
    """

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        return self._check(request)

    def post(self, request):
        return self._check(request)

    def _check(self, request):
        client_version = (
            request.query_params.get("app_version")
            or request.data.get("app_version")
            or ""
        )
        client_version = str(client_version).strip()
        if not client_version:
            return Response(
                {"error": "app_version is required"},
                status=http_status.HTTP_400_BAD_REQUEST,
            )

        latest_raw = SiteSetting.get_setting("app_version", location_id=None, default_value="")
        force_raw = SiteSetting.get_setting("force_update", location_id=None, default_value="false")
        force_update = _truthy_setting(force_raw)

        client_tuple = _parse_version_tuple(client_version)
        latest_tuple = _parse_version_tuple(latest_raw)

        if client_tuple is None:
            return Response(
                {"error": "Invalid app_version format. Use like 1.0.0"},
                status=http_status.HTTP_400_BAD_REQUEST,
            )
        if latest_tuple is None:
            return Response(
                {
                    "error": "Server app_version is not configured",
                    "latest_version": latest_raw or None,
                    "force_update": force_update,
                },
                status=http_status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        # Client below server version → update needed
        update_required = client_tuple < latest_tuple
        up_to_date = client_tuple >= latest_tuple

        return Response(
            {
                "client_version": client_version,
                "latest_version": str(latest_raw).strip(),
                "update_required": update_required,
                "up_to_date": up_to_date,
                "force_update": force_update,
            },
            status=http_status.HTTP_200_OK,
        )


def _get_monthly_location_summary_data_v2(location_id, year, month, search=None, role=None, request=None, user_id=None, site_id=None, site_guard_ids=None):
    """
    Optimized helper to fetch monthly assignment summary for a location.
    Uses .values() to minimize DB load and object instantiation.
    """
    year = int(year)
    month = int(month)
    num_days = monthrange(year, month)[1]
    m_start = date(year, month, 1)
    m_end = date(year, month, num_days)
    
    # Generate full month days array (01-01 through 31-01, etc.)
    days = [f"{day:02d}-{month:02d}" for day in range(1, num_days + 1)]

    # Query using .values() for performance with large datasets
    aq = Assignment.objects.filter(
        shift__location_id=location_id,
        start_date__lte=m_end,
        end_date__gte=m_start,
        is_deleted=False
    )
    if user_id:
        aq = aq.filter(guard_id=user_id)

    if site_guard_ids is not None:
        aq = aq.filter(guard_id__in=site_guard_ids)
    elif site_id:
        from scheduler.models import AssignmentDailySite

        guard_ids_at_site = AssignmentDailySite.objects.filter(
            site_id=site_id,
            date__gte=m_start,
            date__lte=m_end,
        ).values_list("guard_id", flat=True).distinct()
        aq = aq.filter(guard_id__in=guard_ids_at_site)

    
    if search and str(search).strip():
        s = str(search).strip()
        aq = aq.filter(Q(guard__name__icontains=s) | Q(guard__employee_code__icontains=s))
    if role and str(role).strip().lower() not in ('', 'all'):
        aq = aq.filter(guard__role__iexact=str(role).strip().lower())

    # Direct values fetch to avoid model instantiation overhead
    # Using select_related equivalent in values via double underscores
    assignments_data = aq.values(
        'guard_id',
        'guard__name',
        'guard__employee_code',
        'guard__role',
        'shift__name',
        'shift__location__name',
        'start_date',
        'end_date'
    ).order_by('guard__name')

    # Build summary map
    summary_map = defaultdict(lambda: {
        'name': '',
        'employee_code': '',
        'designation': '',
        'location': '',
        **{day: '-' for day in days}
    })

    for row in assignments_data:
        gid = str(row['guard_id'])
        s_row = summary_map[gid]
        
        # Populate basic info once
        if not s_row['name']:
            s_row['name'] = row['guard__name']
            s_row['employee_code'] = row['guard__employee_code'] or ''
            s_row['designation'] = (row['guard__role'] or '').strip()
            s_row['location'] = row['shift__location__name']

        # Determine index range for assignment in this month
        # Convert start/end to month-local day integers
        overlap_start = max(row['start_date'], m_start)
        overlap_end = min(row['end_date'], m_end)
        
        shift_name = row['shift__name']
        for day_num in range(overlap_start.day, overlap_end.day + 1):
            key = f"{day_num:02d}-{month:02d}"
            s_row[key] = shift_name

    # Final sort by designation and name for consistency across JSON and Excel
    rows = list(summary_map.values())
    grouped_rows = defaultdict(list)
    for row in rows:
        rank = str(row.get('designation') or '').strip().upper() or "UNASSIGNED"
        grouped_rows[rank].append(row)

    sorted_rows = []
    for rank in sorted(grouped_rows.keys()):
        for row in sorted(grouped_rows[rank], key=lambda x: str(x.get('name') or '').upper()):
            sorted_rows.append(row)

    return {
        'headers': ['Name', 'Emp Code', 'Designation', 'Location'] + days,
        'rows': sorted_rows,
        'days': days,
        'year': year,
        'month': month,
        'location_name': Location.objects.filter(id=location_id).values_list('name', flat=True).first() or 'N/A'
    }


class LocationViewSet(viewsets.ModelViewSet):
    queryset = Location.objects.all()
    serializer_class = LocationSerializer

    def create(self, request, *args, **kwargs):
        actor = _request_actor(request)
        audit_scheduler_attempt("org", "create", actor=actor)
        try:
            require_detailed_permission(request, "Organization", tab="organization_list", action="create")
            response = super().create(request, *args, **kwargs)
        except Exception:
            audit_scheduler_failed("org", "create", actor=actor)
            raise
        org_id = None
        try:
            org_id = (response.data or {}).get("id")
        except Exception:
            org_id = None
        audit_scheduler_success("org", "create", actor=actor, org_id=org_id)
        return response

    def update(self, request, *args, **kwargs):
        actor = _request_actor(request)
        org_id = kwargs.get("pk")
        audit_scheduler_attempt("org", "update", actor=actor, org_id=org_id)
        try:
            require_detailed_permission(request, "Organization", tab="organization_list", action="edit")
            instance = self.get_object()
            data = request.data if hasattr(request, "data") else {}
            scan_keys = ("is_qr_scan_enable", "is_face_attendance_enabled", "is_ai_extraction_enabled")
            for sk in scan_keys:
                if sk in data:
                    raw_val = data.get(sk)
                    incoming = raw_val if isinstance(raw_val, bool) else str(raw_val).strip().lower() in ("true", "1", "yes")
                    if incoming != bool(getattr(instance, sk, False)):
                        require_detailed_permission(request, "Organization", tab="organization_list", action="scan_flags")
                        break
            response = super().update(request, *args, **kwargs)
        except Exception:
            audit_scheduler_failed("org", "update", actor=actor, org_id=org_id)
            raise
        try:
            org_id = (response.data or {}).get("id") or org_id
        except Exception:
            pass
        audit_scheduler_success("org", "update", actor=actor, org_id=org_id)
        return response

    def perform_create(self, serializer):
        # Save the new location
        instance = serializer.save(created_by=self.request.user)
        
        # Explicitly duplicate default roles for this new location
        try:
            from authapp.models import Role, copy_role_report_column_configs
            global_roles = Role.objects.filter(location__isnull=True)
            for g_role in global_roles:
                local_role, _ = Role.objects.get_or_create(
                    name=g_role.name,
                    location=instance,
                    defaults={
                        'is_default': g_role.is_default,
                        'is_allow_webapp': g_role.is_allow_webapp,
                        'is_allow_edit': g_role.is_allow_edit,
                        'is_allow_create': g_role.is_allow_create,
                        'pages': g_role.pages,
                        'page_access': g_role.page_access or {},
                    }
                )
                copy_role_report_column_configs(g_role, local_role, actor=self.request.user)
            logger.info(f"Successfully duplicated default roles for new organization: {instance.name}")
        except Exception as e:
            logger.error(f"Failed to duplicate roles for location {instance.id}: {str(e)}")

        try:
            from scheduler.site_setting_sync import sync_propagatable_settings_for_location

            created = sync_propagatable_settings_for_location(instance.id, user=self.request.user)
            if created:
                logger.info(
                    "Seeded %s site setting(s) for new organization: %s",
                    created,
                    instance.name,
                )
        except Exception as e:
            logger.error(f"Failed to seed site settings for location {instance.id}: {str(e)}")


    def get_queryset(self):
        try:
            queryset = Location.objects.filter(is_deleted=False)
            name = self.request.query_params.get('name')
            address = self.request.query_params.get('address')

            if name:
                queryset = queryset.filter(name__icontains=name)
            if address:
                queryset = queryset.filter(address__icontains=address)

            return queryset
        except Exception as e:
            logger.error(f"Error filtering locations: {e}", exc_info=True)
            return Location.objects.none()

    def perform_destroy(self, instance):
        require_detailed_permission(self.request, "Organization", tab="organization_list", action="delete")
        super().perform_destroy(instance)

    @action(detail=True, methods=['get', 'post'], url_path='sites')
    def sites(self, request, pk=None):
        location = self.get_object()
        if request.method == 'GET':
            sites = list(location.sites.filter(is_active=True))
            from patrol_backend.utils.consecutive_work import bulk_resolve_consecutive_work_settings

            consecutive_map = bulk_resolve_consecutive_work_settings(
                location.id,
                [s.id for s in sites],
            )
            serializer = LocationSiteSerializer(
                sites,
                many=True,
                context={"request": request, "consecutive_work_by_site": consecutive_map},
            )
            return Response(serializer.data)

        actor = _request_actor(request)
        audit_scheduler_attempt("site", "create", actor=actor, org_id=location.id)
        try:
            require_detailed_permission(request, "Organization", tab="sites", action="add_site")
            serializer = LocationSiteSerializer(data=request.data, context={"request": request})
            serializer.is_valid(raise_exception=True)
            site = serializer.save(location=location)
        except Exception:
            audit_scheduler_failed("site", "create", actor=actor, org_id=location.id)
            raise
        audit_scheduler_success(
            "site", "create", actor=actor, org_id=location.id, site_id=site.id
        )
        return Response(
            LocationSiteSerializer(site, context={"request": request}).data,
            status=http_status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=['patch', 'delete'], url_path=r'sites/(?P<site_id>[^/.]+)')
    def site_detail(self, request, pk=None, site_id=None):
        location = self.get_object()
        actor = _request_actor(request)
        site = location.sites.filter(id=site_id, is_active=True).first()
        if not site:
            if request.method != 'DELETE':
                audit_scheduler_failed(
                    "site", "update", actor=actor, org_id=location.id, site_id=site_id
                )
            return Response({'error': 'Site not found'}, status=http_status.HTTP_404_NOT_FOUND)

        if request.method == 'DELETE':
            require_detailed_permission(request, "Organization", tab="sites", action="deactivate_site")
            site.is_active = False
            site.save(update_fields=['is_active'])
            return Response(status=http_status.HTTP_204_NO_CONTENT)

        audit_scheduler_attempt(
            "site", "update", actor=actor, org_id=location.id, site_id=site.id
        )
        try:
            require_any_detailed_permission(
                request,
                [
                    ("Organization", "sites", None, "edit_site"),
                    ("Organization", "sites", None, "site_details_save"),
                    ("Organization", "sites", None, "boundary_map_edit"),
                ],
            )
            serializer = LocationSiteSerializer(
                site, data=request.data, partial=True, context={"request": request}
            )
            serializer.is_valid(raise_exception=True)
            serializer.save()
        except Exception:
            audit_scheduler_failed(
                "site", "update", actor=actor, org_id=location.id, site_id=site.id
            )
            raise
        audit_scheduler_success(
            "site", "update", actor=actor, org_id=location.id, site_id=site.id
        )
        return Response(LocationSiteSerializer(site, context={"request": request}).data)


class ShiftViewSet(viewsets.ModelViewSet):
    queryset = Shift.objects.all().prefetch_related('sites')
    serializer_class = ShiftSerializer

    def create(self, request, *args, **kwargs):
        actor = _request_actor(request)
        org_id = request.data.get("location") if hasattr(request, "data") else None
        audit_scheduler_attempt("shift", "create", actor=actor, org_id=org_id)
        try:
            require_detailed_permission(request, "Organization", tab="shifts", action="create")
            response = super().create(request, *args, **kwargs)
        except Exception:
            audit_scheduler_failed("shift", "create", actor=actor, org_id=org_id)
            raise
        shift_id = None
        try:
            shift_id = (response.data or {}).get("id")
            org_id = (response.data or {}).get("location") or org_id
        except Exception:
            pass
        audit_scheduler_success(
            "shift", "create", actor=actor, org_id=org_id, shift_id=shift_id
        )
        return response

    def update(self, request, *args, **kwargs):
        actor = _request_actor(request)
        shift_id = kwargs.get("pk")
        org_id = request.data.get("location") if hasattr(request, "data") else None
        audit_scheduler_attempt(
            "shift", "update", actor=actor, org_id=org_id, shift_id=shift_id
        )
        try:
            require_detailed_permission(request, "Organization", tab="shifts", action="edit")
            response = super().update(request, *args, **kwargs)
        except Exception:
            audit_scheduler_failed(
                "shift", "update", actor=actor, org_id=org_id, shift_id=shift_id
            )
            raise
        try:
            shift_id = (response.data or {}).get("id") or shift_id
            org_id = (response.data or {}).get("location") or org_id
        except Exception:
            pass
        audit_scheduler_success(
            "shift", "update", actor=actor, org_id=org_id, shift_id=shift_id
        )
        return response

    @action(detail=False, methods=['get'], url_path='by-location/(?P<location_id>[^/.]+)')
    def by_location(self, request, location_id=None):
        parsed, err = _parse_location_uuid(location_id)
        if err:
            return Response(
                {'error': 'Invalid location_id.', 'detail': 'A valid organisation UUID is required.'},
                status=http_status.HTTP_400_BAD_REQUEST,
            )
        try:
            shifts = Shift.objects.filter(
                location_id=parsed, is_deleted=False
            ).prefetch_related('sites')
            serializer = self.get_serializer(shifts, many=True)
            return Response(serializer.data)
        except Exception as e:
            logger.error(f"Error fetching shifts by location: {e}", exc_info=True)
            return Response({'error': 'Failed to retrieve shifts.'}, status=http_status.HTTP_500_INTERNAL_SERVER_ERROR)

    def perform_destroy(self, instance):
        require_detailed_permission(self.request, "Organization", tab="shifts", action="delete")
        super().perform_destroy(instance)


class VendorViewSet(viewsets.ModelViewSet):
    queryset = Vendor.objects.filter(is_deleted=False)
    serializer_class = VendorSerializer

    def get_queryset(self):
        qs = Vendor.objects.filter(is_deleted=False)
        location_id = self.request.query_params.get("location_id") or self.request.query_params.get("location")
        if location_id and str(location_id).strip().lower() not in ('', 'all'):
            parsed, err = _parse_location_uuid(location_id)
            if err:
                return Vendor.objects.none()
            qs = qs.filter(location_id=parsed)
        search = self.request.query_params.get("search")
        if search:
            qs = qs.filter(
                Q(name__icontains=search)
                | Q(contact_person__icontains=search)
                | Q(phone_no__icontains=search)
                | Q(email__icontains=search)
            )
        return qs.order_by("name")

    def perform_create(self, serializer):
        require_detailed_permission(self.request, "Organization", tab="vendors", action="create")
        user = self.request.user if getattr(self.request, "user", None) and self.request.user.is_authenticated else None
        serializer.save(created_by=user, modified_by=user)

    def perform_update(self, serializer):
        require_detailed_permission(self.request, "Organization", tab="vendors", action="edit")
        user = self.request.user if getattr(self.request, "user", None) and self.request.user.is_authenticated else None
        serializer.save(modified_by=user)

    def perform_destroy(self, instance):
        require_detailed_permission(self.request, "Organization", tab="vendors", action="delete")
        user = self.request.user if getattr(self.request, "user", None) and self.request.user.is_authenticated else None
        instance.delete(user=user)

    @action(detail=False, methods=['get'], url_path='by-location/(?P<location_id>[^/.]+)')
    def by_location(self, request, location_id=None):
        parsed, err = _parse_location_uuid(location_id)
        if err:
            return Response(
                {'error': 'Invalid location_id.', 'detail': 'A valid organisation UUID is required.'},
                status=http_status.HTTP_400_BAD_REQUEST,
            )
        try:
            vendors = Vendor.objects.filter(location_id=parsed, is_deleted=False).order_by("name")
            serializer = self.get_serializer(vendors, many=True)
            return Response(serializer.data)
        except Exception as e:
            logger.error(f"Error fetching vendors by location: {e}", exc_info=True)
            return Response({'error': 'Failed to retrieve vendors.'}, status=http_status.HTTP_500_INTERNAL_SERVER_ERROR)


class AssignmentViewSet(viewsets.ModelViewSet):
    queryset = Assignment.objects.all()
    serializer_class = AssignmentSerializer

    def clean(self):
        try:
            super().clean()
            if self.end_date < self.start_date:
                raise ValidationError("End date cannot be before start date.")

            overlapping = Assignment.objects.filter(
                guard=self.guard,
                start_date__lte=self.end_date,
                end_date__gte=self.start_date,
            ).exclude(id=self.id)

            if overlapping.exists():
                raise ValidationError(f"Guard {self.guard} already has an overlapping assignment.")
        except ValidationError as ve:
            raise ve
        except Exception as e:
            logger.error(f"Error during assignment validation: {e}", exc_info=True)
            raise ValidationError("Unexpected error during assignment validation.")

    @action(detail=False, methods=['post'], url_path='bulk-create')
    def bulk_create(self, request):
        assignments_data = request.data

        if not isinstance(assignments_data, list):
            return Response({"error": "Expected a list of assignments"}, status=status.HTTP_400_BAD_REQUEST)

        created = []
        errors = []

        for idx, data in enumerate(assignments_data):
            serializer = self.get_serializer(data=data)
            if serializer.is_valid():
                serializer.save()
                created.append(serializer.data)
            else:
                errors.append({
                    "index": idx,
                    "errors": serializer.errors,
                    "data": data
                })

        if errors:
            return Response({
                "created": created,
                "errors": errors
            }, status=status.HTTP_207_MULTI_STATUS)

        return Response({"created": created}, status=status.HTTP_201_CREATED)


    # @action(detail=False, methods=['get'], url_path='upcoming-checkpoints/(?P<user_id>[^/.]+)')
    # def upcoming_checkpoints(self, request, user_id=None):
    #     try:
    #         # 1. Timezone and Date Range Setup
    #         user_tz = get_user_timezone_from_request(request)
    #         today_initial = get_user_today(user_tz)
    #         yesterday_initial = today_initial - timedelta(days=1)

    #         from patrol_backend.utils.timezone_utils import convert_date_range_to_utc
    #         start_dt_user = datetime.combine(today_initial, datetime.min.time())
    #         end_dt_user = datetime.combine(today_initial, datetime.max.time())
    #         start_utc, end_utc = convert_date_range_to_utc(start_dt_user.date(), end_dt_user.date(), user_tz)
    #         end_utc = end_utc + timedelta(days=1)

    #         # 2. Fetch Assignments (Today + Overnight carry-overs)
    #         assignments = list(Assignment.objects.filter(
    #             start_date__lte=end_utc.date(),
    #             end_date__gte=start_utc.date(),
    #             guard_id=user_id
    #         ).select_related('shift', 'shift__location'))

    #         yesterday_assignments = list(Assignment.objects.filter(
    #             guard_id=user_id,
    #             end_date=yesterday_initial,
    #             shift__end_time__lte=F('shift__start_time')
    #         ).select_related('shift', 'shift__location'))

    #         all_assignments = assignments + yesterday_assignments

    #         # 3. COLLECT ALL SCANS (Fetch all scans in the period to match)
    #         all_checkins = list(CheckIn.objects.filter(
    #             guard_id=user_id,
    #             timestamp__gte=start_utc,
    #             timestamp__lt=end_utc
    #         ).order_by('timestamp'))

    #         used_checkin_ids = set()  # To track consumed physical scans
    #         result = []

    #         # 4. Process Each Assignment
    #         for assignment in all_assignments:
    #             location_id = assignment.shift.location_id if assignment.shift and assignment.shift.location else None
    #             assignment_tz = get_user_timezone_from_request(request, location_id=location_id) if location_id else user_tz

    #             today = get_user_today(assignment_tz)
    #             user_now = get_user_now(assignment_tz)
    #             user_now_utc = user_now.astimezone(pytz.UTC)
    #             yesterday = today - timedelta(days=1)

    #             shift = assignment.shift
    #             is_overnight = shift.end_time <= shift.start_time
    #             assignment_ended_yesterday = assignment.end_date == yesterday

    #             if assignment_ended_yesterday and is_overnight:
    #                 if user_now.time() >= shift.end_time:
    #                     continue

    #             # 5. Process Checkpoints in this Assignment
    #             for cp in assignment.checkpoints:
    #                 checkpoint_id_str = cp.get('checkpoint_id')
    #                 try:
    #                     checkpoint_id = uuid.UUID(checkpoint_id_str)
    #                 except (ValueError, TypeError):
    #                     continue

    #                 checkpoint_obj = Checkpoint.objects.filter(id=checkpoint_id).first()
    #                 if not checkpoint_obj:
    #                     continue

    #                 try:
    #                     checkpoint_time = datetime.strptime(cp['time'], '%H:%M').time()

    #                     # Determine actual calendar date for this instance
    #                     if is_overnight:
    #                         if checkpoint_time >= shift.start_time:
    #                             if assignment_ended_yesterday:
    #                                 continue
    #                             checkpoint_date = today
    #                         else:
    #                             if user_now.time() < shift.end_time:
    #                                 checkpoint_date = today
    #                             else:
    #                                 checkpoint_date = today + timedelta(days=1)
    #                                 if today > assignment.end_date:
    #                                     continue
    #                     else:
    #                         checkpoint_date = today

    #                     # Expected time in UTC
    #                     expected_dt_utc = combine_date_time_in_user_tz(checkpoint_date, checkpoint_time, assignment_tz)

    #                     # 6. SCAN CONSUMPTION MATCHING (Physical scans only)
    #                     is_checked_in = False
    #                     for scan in all_checkins:
    #                         # Only match physical scans (synced=True)
    #                         if (scan.checkpoint_id == checkpoint_id and
    #                             getattr(scan, 'synced', True) == True and
    #                             scan.id not in used_checkin_ids and
    #                             abs(scan.timestamp - expected_dt_utc) <= timedelta(minutes=allowed_delay)):

    #                             is_checked_in = True
    #                             used_checkin_ids.add(scan.id)
    #                             break

    #                     # 7. OVERDUE & SYNC LOGIC
    #                     is_overdue = user_now_utc > (expected_dt_utc + timedelta(minutes=15))

    #                     if is_checked_in:
    #                         status = 'completed'
    #                         synced = True
    #                     elif is_overdue:
    #                         status = 'completed'  # Per requirement: status is 'completed' for missed
    #                         synced = False        # But synced is false

    #                         # Optional: Auto-create missed record in DB if it doesn't exist
    #                         CheckIn.objects.get_or_create(
    #                             guard_id=user_id,
    #                             shift_id=shift.id,
    #                             checkpoint_id=checkpoint_id,
    #                             timestamp=expected_dt_utc,
    #                             defaults={
    #                                 'latitude': checkpoint_obj.latitude,
    #                                 'longitude': checkpoint_obj.longitude,
    #                                 'synced': False
    #                             }
    #                         )
    #                     else:
    #                         status = 'pending'
    #                         synced = None

    #                     # Convert UTC time to local for mobile display
    #                     display_time = expected_dt_utc.astimezone(assignment_tz).strftime('%H:%M')

    #                     # NEW: internal sort key (fixes overnight ordering)
    #                     sort_ts = expected_dt_utc.timestamp()

    #                 except Exception as e:
    #                     logger.warning(f"[UPCOMING_CHECKPOINTS_API] Error: {e}")
    #                     status = 'pending'
    #                     synced = None
    #                     display_time = cp.get('time')
    #                     sort_ts = float('inf')  # push bad records to end

    #                 result.append({
    #                     'assign_id': assignment.id,
    #                     'checkpoint_id': checkpoint_id,
    #                     'label': checkpoint_obj.label,
    #                     'time': display_time,
    #                     'lat': checkpoint_obj.latitude,
    #                     'lon': checkpoint_obj.longitude,
    #                     'qr': checkpoint_obj.data,
    #                     'shift_id': shift.id,
    #                     'status': status,
    #                     'synced': synced,

    #                     # NEW: used only for sorting
    #                     'sort_ts': sort_ts
    #                 })

    #         # 8. FINAL SORTING BY TIME (FIXED)
    #         result.sort(key=lambda x: x['sort_ts'])

    #         # OPTIONAL: remove internal field
    #         for r in result:
    #             r.pop('sort_ts', None)

    #         return Response(result)

    #     except Exception as e:
    #         logger.error(f"[UPCOMING_CHECKPOINTS_API] Global Error: {str(e)}", exc_info=True)
    #         return Response({'error': 'Failed to retrieve upcoming checkpoints.'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
   

    @action(detail=False, methods=['get'], url_path='upcoming-checkpoints/(?P<user_id>[^/.]+)')
    def upcoming_checkpoints(self, request, user_id=None):
        try:
            # 1. SETUP: Timezone and expanded Date Range (Yesterday + Today)
            from authapp.models import User
            user_obj = User.objects.filter(id=user_id).first()
            user_location_id = user_obj.location_id if user_obj else None
            user_tz = get_user_timezone_from_request(request, location_id=user_location_id)
            today_user = get_user_today(user_tz)
            yesterday_user = today_user - timedelta(days=1)
            user_now = get_user_now(user_tz)
            user_now_utc = user_now.astimezone(pytz.UTC)

            # Fetch allowed_delay from SiteSetting
            allowed_delay_raw = SiteSetting.get_setting('time', location_id=user_location_id, default_value='15')
            try:
                allowed_delay = int(allowed_delay_raw)
            except (ValueError, TypeError):
                allowed_delay = 15

            # Query window for scans: from start of yesterday to end of today
            from patrol_backend.utils.timezone_utils import convert_date_range_to_utc
            start_utc, _ = convert_date_range_to_utc(yesterday_user, yesterday_user, user_tz)
            _, end_utc = convert_date_range_to_utc(today_user, today_user, user_tz)
            end_utc = end_utc + timedelta(days=1)

            # 2. FETCH ASSIGNMENTS
            # Get any assignment that overlaps with yesterday or today
            assignments = list(Assignment.objects.filter(
                start_date__lte=today_user,
                end_date__gte=yesterday_user,
                guard_id=user_id
            ).select_related('shift', 'shift__location'))

            # 3. COLLECT SCANS (Yesterday + Today)
            all_checkins = list(CheckIn.objects.filter(
                guard_id=user_id,
                timestamp__gte=start_utc,
                timestamp__lt=end_utc
            ).order_by('timestamp'))

            used_checkin_ids = set() # To track consumed physical scans
            result = []

            # 4. PROCESS EACH ASSIGNMENT
            for assignment in assignments:
                shift = assignment.shift
                if not shift: continue
                is_overnight = shift.end_time <= shift.start_time
                
                # Check two logical shift cycles: 
                # Instance A (Started Yesterday) and Instance B (Starts Today)
                shift_start_dates = [yesterday_user, today_user]
                
                for shift_start_date in shift_start_dates:
                    # Basic check: is the assignment active on this start date?
                    if not (assignment.start_date <= shift_start_date <= assignment.end_date):
                        continue
                    
                    # --- SMART FILTERING RULES ---
                    # Rule 1: Yesterday's instance must be overnight to still be relevant today
                    if shift_start_date == yesterday_user and not is_overnight:
                        continue
                        
                    # Rule 2: If yesterday's overnight shift ended (e.g., at 06:00 AM) and it's now past that time
                    if shift_start_date == yesterday_user and is_overnight:
                        if user_now.date() == today_user and user_now.time() >= shift.end_time:
                            continue

                    # Rule 3: Hide "tonight's" shift instance if we are currently finishing "last night's" work
                    # This prevents seeing tonight's 21:30 slots while working at 02:00 AM.
                    if shift_start_date == today_user and is_overnight:
                        if user_now.date() == today_user and user_now.time() < shift.end_time:
                            continue

                    # 5. PROCESS CHECKPOINTS
                    for cp in (assignment.checkpoints or []):
                        checkpoint_id_str = cp.get('checkpoint_id')
                        try:
                            checkpoint_id = uuid.UUID(checkpoint_id_str)
                        except (ValueError, TypeError):
                            continue
                        
                        checkpoint_obj = Checkpoint.objects.filter(id=checkpoint_id).first()
                        if not checkpoint_obj: continue

                        checkpoint_time = datetime.strptime(cp['time'], '%H:%M').time()
                        
                        # Calculate the ACTUAL calendar date for this checkpoint instance
                        if is_overnight and checkpoint_time < shift.start_time:
                            # This checkpoint happens after midnight
                            checkpoint_date = shift_start_date + timedelta(days=1)
                        else:
                            # This checkpoint happens on the day the shift started
                            checkpoint_date = shift_start_date

                        # Expected time in UTC for matching and sorting
                        expected_dt_utc = combine_date_time_in_user_tz(checkpoint_date, checkpoint_time, user_tz)

                        # 6. SCAN CONSUMPTION MATCHING (Physical scans only)
                        # This handles multiple scans of the same checkpoint correctly.
                        is_checked_in = False
                        for scan in all_checkins:
                            # Match only physical scans (synced=True) that haven't been consumed
                            if (scan.checkpoint_id == checkpoint_id and
                                getattr(scan, 'synced', True) == True and 
                                scan.id not in used_checkin_ids and 
                                abs(scan.timestamp - expected_dt_utc) <= timedelta(minutes=allowed_delay)):
                                
                                is_checked_in = True
                                used_checkin_ids.add(scan.id)
                                break

                        # 7. OVERDUE & SYNC LOGIC
                        # Check if 15 minutes have passed since the expected time
                        is_overdue = user_now_utc > (expected_dt_utc + timedelta(minutes=allowed_delay))

                        if is_checked_in:
                            status, synced = 'completed', True
                        elif is_overdue:
                            status, synced = 'completed', False # status is 'completed' for overdue/missed
                            # Auto-create missed record in DB for reporting
                            CheckIn.objects.get_or_create(
                                guard_id=user_id,
                                shift_id=shift.id,
                                checkpoint_id=checkpoint_id,
                                timestamp=expected_dt_utc,
                                defaults={
                                    'latitude': checkpoint_obj.latitude,
                                    'longitude': checkpoint_obj.longitude,
                                    'synced': False
                                }
                            )
                        else:
                            status, synced = 'pending', None

                        result.append({
                            'assign_id': assignment.id,
                            'checkpoint_id': checkpoint_id,
                            'label': checkpoint_obj.label,
                            'time': expected_dt_utc.astimezone(user_tz).strftime('%H:%M'),
                            'lat': checkpoint_obj.latitude,
                            'lon': checkpoint_obj.longitude,
                            'qr': checkpoint_obj.data,
                            'shift_id': shift.id,
                            'status': status,
                            'synced': synced,
                            'sort_ts': expected_dt_utc.timestamp() # Internal field for chronological sorting
                        })

            # 8. FINAL CHRONOLOGICAL SORTING
            # This ensures that Jan 21 23:30 comes before Jan 22 01:00
            result.sort(key=lambda x: x['sort_ts'])
            
            # Remove internal sort key from final response
            for r in result:
                r.pop('sort_ts', None)
            
            return Response(result)

        except Exception as e:
            logger.error(f"[UPCOMING_CHECKPOINTS_API] Global Error: {str(e)}", exc_info=True)
            return Response({'error': 'Failed to retrieve upcoming checkpoints.'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


    @action(detail=False, methods=['get'], url_path='by-guard/(?P<guard_id>[^/.]+)')
    def by_guard(self, request, guard_id=None):
        try:
            assignments = Assignment.objects.filter(guard_id=guard_id, is_deleted=False)
            serializer = self.get_serializer(assignments, many=True)
            return Response(serializer.data)
        except Exception as e:
            logger.error(f"Error fetching assignments by guard: {e}", exc_info=True)
            return Response({'error': 'Failed to retrieve assignments.'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


    @action(detail=False, methods=['get'], url_path=r'monthly-location-summary/(?P<location_id>[^/.]+)/(?P<year>\d{4})/(?P<month>\d{1,2})')
    def monthly_location_summary(self, request, location_id=None, year=None, month=None):
        try:
            year = int(year)
            month = int(month)
            num_days = monthrange(year, month)[1]
            
            # Get user timezone - for superadmin viewing location-specific reports, uses location admin's timezone
            user_tz = get_user_timezone_from_request(request, location_id=location_id)
            # Note: This API shows shift assignments (schedules), not attendance records
            # So we always return the full month to show all scheduled shifts, including future dates
            
            # Always generate full month days array (01-01 through 31-01, etc.)
            days = [f"{day:02d}-{month:02d}" for day in range(1, num_days + 1)]

            search = request.query_params.get("search")
            role = request.query_params.get("role")
            user_id = request.query_params.get("user_id") or request.query_params.get("id") or request.query_params.get("guard")

            # Get all assignments for the location
            assignments = Assignment.objects.select_related('guard', 'shift', 'shift__location').filter(
                shift__location_id=location_id,
                start_date__lte=datetime(year, month, num_days),
                end_date__gte=datetime(year, month, 1),
                is_deleted=False
            )
            if user_id:
                assignments = assignments.filter(guard_id=user_id)
            elif search and str(search).strip():
                s = str(search).strip()
                assignments = assignments.filter(
                    Q(guard__name__icontains=s) | Q(guard__employee_code__icontains=s)
                )
            if role and str(role).strip().lower() not in ('', 'all'):
                assignments = assignments.filter(guard__role__iexact=str(role).strip().lower())

            # Build summary map keyed by guard id (avoids merging duplicate names)
            summary_map = defaultdict(lambda: {
                'name': '',
                'employee_code': '',
                'designation': '',
                'location': '',
                **{day: '-' for day in days}
            })

            for assignment in assignments:
                guard = assignment.guard
                gid = str(guard.id)
                location_name = assignment.shift.location.name
                shift_name = assignment.shift.name

                # Process all days in the month (not limited to today)
                for day in range(1, num_days + 1):
                    current_date = datetime(year, month, day).date()
                    if assignment.start_date <= current_date <= assignment.end_date:
                        key = f"{day:02d}-{month:02d}"
                        summary_map[gid]['name'] = guard.name
                        summary_map[gid]['employee_code'] = getattr(guard, 'employee_code', None) or ''
                        summary_map[gid]['designation'] = (getattr(guard, 'role', None) or '').strip()
                        summary_map[gid]['location'] = location_name
                        summary_map[gid][key] = shift_name

            # Convert to list format
            result = list(summary_map.values())
            return Response({
                'headers': ['Name', 'Emp Code', 'Designation', 'Location'] + days,
                'rows': result
            })

        except Exception as e:
            logger.error(f"Error generating location-based summary: {e}", exc_info=True)
            return Response({'error': 'Failed to generate summary.'}, status=http_status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'], url_path=r'monthly-location-summary-excel/(?P<location_id>[^/.]+)/(?P<year>\d{4})/(?P<month>\d{1,2})')
    def monthly_location_summary_excel(self, request, location_id=None, year=None, month=None):
        try:
            year = int(year)
            month = int(month)
            num_days = monthrange(year, month)[1]
            
            # Get user timezone - for superadmin viewing location-specific reports, uses location admin's timezone
            user_tz = get_user_timezone_from_request(request, location_id=location_id)
            # Note: This API shows shift assignments (schedules), not attendance records
            # So we always return the full month to show all scheduled shifts, including future dates
            
            # Always generate full month days array (01-01 through 31-01, etc.)
            days = [f"{day:02d}-{month:02d}" for day in range(1, num_days + 1)]

            search = request.query_params.get("search")
            role = request.query_params.get("role")
            user_id = request.query_params.get("user_id") or request.query_params.get("id") or request.query_params.get("guard")

            assignments = Assignment.objects.select_related('guard', 'shift', 'shift__location').filter(
                shift__location_id=location_id,
                start_date__lte=datetime(year, month, num_days),
                end_date__gte=datetime(year, month, 1),
                is_deleted=False
            )
            if user_id:
                assignments = assignments.filter(guard_id=user_id)
            elif search and str(search).strip():
                s = str(search).strip()
                assignments = assignments.filter(
                    Q(guard__name__icontains=s) | Q(guard__employee_code__icontains=s)
                )
            if role and str(role).strip().lower() not in ('', 'all'):
                assignments = assignments.filter(guard__role__iexact=str(role).strip().lower())

            summary_map = defaultdict(lambda: {
                'name': '',
                'employee_code': '',
                'designation': '',
                'location': '',
                **{day: '-' for day in days}
            })

            for assignment in assignments:
                guard = assignment.guard
                gid = str(guard.id)
                location_name = assignment.shift.location.name
                shift_name = assignment.shift.name

                # Process all days in the month (not limited to today)
                for day in range(1, num_days + 1):
                    current_date = datetime(year, month, day).date()
                    if assignment.start_date <= current_date <= assignment.end_date:
                        key = f"{day:02d}-{month:02d}"
                        summary_map[gid]['name'] = guard.name
                        summary_map[gid]['employee_code'] = getattr(guard, 'employee_code', None) or ''
                        summary_map[gid]['designation'] = (getattr(guard, 'role', None) or '').strip()
                        summary_map[gid]['location'] = location_name
                        summary_map[gid][key] = shift_name

            # Create Excel workbook
            wb = Workbook()
            ws = wb.active
            ws.title = f"{month:02d}-{year} Summary"

            headers = ['Name', 'Emp Code', 'Designation', 'Location'] + days
            ws.append(headers)

            grouped_rows = defaultdict(list)
            for row in summary_map.values():
                rank = str(row.get('designation') or '').strip().upper() or "UNASSIGNED"
                grouped_rows[rank].append(row)

            for rank in sorted(grouped_rows.keys()):
                for row in sorted(grouped_rows[rank], key=lambda x: str(x.get('name') or '').upper()):
                    ws.append([
                        row['name'],
                        row['employee_code'],
                        row['designation'],
                        row['location'],
                    ] + [row[day] for day in days])

            # Adjust column widths
            for i, column in enumerate(headers, 1):
                ws.column_dimensions[get_column_letter(i)].width = max(12, len(column) + 2)

            # Prepare response
            response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
            filename = f"monthly_summary_{location_id}_{year}_{month}.xlsx"
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            wb.save(response)
        except Exception as e:
            logger.error(f"Error generating Excel summary: {e}", exc_info=True)
            return Response({'error': 'Failed to generate Excel summary.'}, status=http_status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'], url_path=r'v2/monthly-location-summary/(?P<location_id>[^/.]+)/(?P<year>\d{4})/(?P<month>\d{1,2})')
    def monthly_location_summary_v2(self, request, location_id=None, year=None, month=None):
        try:
            user_id = request.query_params.get("user_id") or request.query_params.get("id") or request.query_params.get("guard")
            res = _get_monthly_location_summary_data_v2(
                location_id=location_id, 
                year=year, 
                month=month, 
                search=request.query_params.get("search"), 
                role=request.query_params.get("role"),
                request=request,
                user_id=user_id,
            )
            return Response({
                'headers': res['headers'],
                'rows': res['rows']
            })
        except Exception as e:
            logger.error(f"Error in monthly_location_summary_v2: {e}", exc_info=True)
            return Response({'error': str(e)}, status=http_status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'], url_path=r'v2/monthly-location-summary-excel/(?P<location_id>[^/.]+)/(?P<year>\d{4})/(?P<month>\d{1,2})')
    def monthly_location_summary_excel_v2(self, request, location_id=None, year=None, month=None):
        try:
            user_id = request.query_params.get("user_id") or request.query_params.get("id") or request.query_params.get("guard")
            res = _get_monthly_location_summary_data_v2(
                location_id=location_id, 
                year=year, 
                month=month, 
                search=request.query_params.get("search"), 
                role=request.query_params.get("role"),
                request=request,
                user_id=user_id,
            )
            
            wb = Workbook()
            ws = wb.active
            ws.title = f"{int(month):02d}-{year} Summary v2"
            ws.append(res['headers'])

            # Grouping and sorting for the report
            grouped_rows = defaultdict(list)
            for row in res['rows']:
                rank = str(row.get('designation') or '').strip().upper() or "UNASSIGNED"
                grouped_rows[rank].append(row)

            for rank in sorted(grouped_rows.keys()):
                for row in sorted(grouped_rows[rank], key=lambda x: str(x.get('name') or '').upper()):
                    ws.append([
                        row['name'],
                        row['employee_code'],
                        row['designation'],
                        row['location'],
                    ] + [row[day] for day in res['days']])

            for i, column in enumerate(res['headers'], 1):
                ws.column_dimensions[get_column_letter(i)].width = max(12, len(column) + 2)

            response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
            filename = f"monthly_summary_v2_{location_id}_{year}_{month}.xlsx"
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            wb.save(response)
            return response
        except Exception as e:
            logger.error(f"Error in monthly_location_summary_excel_v2: {e}", exc_info=True)
            return Response({'error': str(e)}, status=http_status.HTTP_500_INTERNAL_SERVER_ERROR)



class CheckpointViewSet(viewsets.ModelViewSet):
    queryset = Checkpoint.objects.all()
    serializer_class = CheckpointSerializer

    def perform_create(self, serializer):
        require_detailed_permission(self.request, "Organization", tab="checkpoints", action="create")
        super().perform_create(serializer)

    def perform_update(self, serializer):
        require_detailed_permission(self.request, "Organization", tab="checkpoints", action="edit")
        super().perform_update(serializer)

    def perform_destroy(self, instance):
        require_detailed_permission(self.request, "Organization", tab="checkpoints", action="delete")
        super().perform_destroy(instance)

    @action(detail=False, methods=['get'], url_path='by-location/(?P<location_id>[^/.]+)')
    def by_location(self, request, location_id=None):
        try:
            checkpoints = Checkpoint.objects.filter(location=location_id, is_deleted=False)
            serializer = self.get_serializer(checkpoints, many=True)
            return Response(serializer.data)
        except Exception as e:
            logger.error(f"Error fetching checkpoints by location: {e}", exc_info=True)
            return Response({'error': 'Failed to retrieve checkpoints.'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class SiteSettingViewSet(viewsets.ModelViewSet):
    queryset = SiteSetting.objects.all()
    serializer_class = SiteSettingSerializer

    def get_queryset(self):
        """Simple, fast queryset for retrieving settings."""
        queryset = SiteSetting.objects.filter(is_deleted=False)
        loc_param = self.request.query_params.get('location')
        queryset = queryset.filter(site_id__isnull=True)
        
        # 1. Superuser logic
        if self.request.user.is_superuser:
            if loc_param:
                if loc_param.lower() == 'null':
                    return queryset.filter(location__isnull=True)
                return queryset.filter(location_id=loc_param)
            
            # For detail actions, don't filter by location so lookup by ID works
            if self.action in ['retrieve', 'update', 'partial_update', 'destroy']:
                return queryset
                
            # Default to Global for Superuser list view
            return queryset.filter(location__isnull=True)

        # 2. Regular users are strictly bound to their location
        if getattr(self.request.user, 'location', None):
            return queryset.filter(location_id=self.request.user.location_id)
        
        # 3. Fallback: Show Global
        return queryset.filter(location__isnull=True)

    def list(self, request, *args, **kwargs):
        """Override list to trigger auto-sync for the current context."""
        user = request.user
        loc_param = request.query_params.get('location')
        
        # Target for sync: 
        # - If superuser and viewing a specific location
        # - If regular user with a location
        target_sync_id = None
        if user.is_superuser:
            if loc_param and loc_param.lower() != 'null':
                target_sync_id = loc_param
        elif getattr(user, 'location', None):
            target_sync_id = user.location_id

        if target_sync_id:
            try:
                self._sync_settings(target_sync_id, user)
            except Exception as e:
                # Log but don't crash the list view
                logger.error(f"[SITE_SETTING_SYNC_ERROR] {e}", exc_info=True)

        try:
            location_id, site_id, _site = self._settings_scope(request, from_body=False)
        except ValidationError:
            location_id, site_id = None, None

        base_qs = SiteSetting.objects.filter(is_deleted=False, site_id__isnull=True)
        if location_id:
            base_qs = base_qs.filter(location_id=location_id)
        elif getattr(user, "is_superuser", False):
            base_qs = base_qs.filter(location__isnull=True)
        elif getattr(user, "location_id", None):
            base_qs = base_qs.filter(location_id=user.location_id)
        else:
            base_qs = base_qs.filter(location__isnull=True)

        base_rows = list(base_qs.order_by("key"))
        if site_id:
            from scheduler.site_setting_values import overlay_site_setting_rows

            site_rows = list(
                SiteSetting.objects.filter(is_deleted=False, site_id=site_id)
            )
            paired = overlay_site_setting_rows(base_rows, site_rows)
            payload = []
            for row, inherited in paired:
                item = SiteSettingSerializer(row).data
                item["inherited"] = inherited
                item["scope"] = "org" if inherited and location_id else (
                    "global" if inherited else "site"
                )
                payload.append(item)
            return Response(payload)

        payload = SiteSettingSerializer(base_rows, many=True).data
        for item in payload:
            item["inherited"] = False
            item["scope"] = "org" if location_id else "global"
        return Response(payload)

    def _sync_settings(self, location_id, user):
        """Ensures location has overrides for every propagatable global key."""
        from scheduler.site_setting_sync import sync_propagatable_settings_for_location

        sync_propagatable_settings_for_location(location_id, user=user)

    def partial_update(self, request, *args, **kwargs):
        return super().partial_update(request, *args, **kwargs)



    def perform_create(self, serializer):
        require_detailed_permission(self.request, "Settings", action="add_key")
        user = self.request.user
        if not user.is_superuser:
            raise ValidationError("Only Super Admin can create new setting keys.")

        # Scope from request: "global_only" | "all_orgs" (default all_orgs for back-compat)
        scope = (self.request.data.get("create_scope") or "all_orgs").strip().lower()
        propagate = scope != "global_only"

        instance = serializer.save(
            created_by=user,
            location=None,
            propagate_to_orgs=propagate,
        )

        # Eagerly copy to every organisation when "All organisations" is selected
        if propagate:
            from scheduler.models import Location

            locs = Location.objects.all()
            existing_loc_ids = set(
                SiteSetting.objects.filter(
                    key=instance.key,
                    is_deleted=False,
                    location__isnull=False,
                ).values_list("location_id", flat=True)
            )
            to_create = [
                SiteSetting(
                    key=instance.key,
                    value=instance.value,
                    unit=instance.unit,
                    location=loc,
                    propagate_to_orgs=False,
                    created_by=user,
                )
                for loc in locs
                if loc.id not in existing_loc_ids
            ]
            if to_create:
                SiteSetting.objects.bulk_create(to_create, ignore_conflicts=True)

    def perform_update(self, serializer):
        require_detailed_permission(self.request, "Settings", action="edit_value")
        instance = self.get_object()
        user = self.request.user
        
        # 1. Prevent key name editing
        if 'key' in self.request.data and self.request.data['key'] != instance.key:
            raise ValidationError("Editing the 'key' name is not allowed.")
            
        # 2. Permission check: Location admins can only edit their own settings
        # 2. Permission check: Admin can edit anything, Location admins only their own
        if not user.is_superuser and user.location and instance.location_id != user.location_id:
            raise ValidationError("You do not have permission to edit settings for another location.")
            
        serializer.save(modified_by=user)

    def destroy(self, request, *args, **kwargs):
        require_detailed_permission(request, "Settings", action="delete_global_key")
        user = self.request.user
        instance = self.get_object()
        
        # Only Super Admin can delete settings
        # Only Super Admin can delete settings
        if not user.is_superuser:
            return Response({'error': 'Only Super Admin can delete settings.'}, status=http_status.HTTP_403_FORBIDDEN)
            
        try:
            instance.delete(user=request.user)
            return Response(status=http_status.HTTP_204_NO_CONTENT)
        except Exception as e:
            logger.error(f"Error deleting site setting: {e}", exc_info=True)
            return Response({'error': 'Failed to delete site setting.'}, status=http_status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'], url_path='bulk-create')
    def bulk_create(self, request):
        require_detailed_permission(request, "Settings", action="add_key")
        user = self.request.user
        if user.location:
            return Response({'error': 'Only Super Admin can bulk create setting keys.'}, status=http_status.HTTP_403_FORBIDDEN)
            
        try:
            serializer = SiteSettingSerializer(data=request.data, many=True)
            serializer.is_valid(raise_exception=True)
            # Ensure all are global
            serializer.save(created_by=user, location=None)
            return Response(serializer.data, status=http_status.HTTP_201_CREATED)
        except ValidationError as ve:
            return Response({'error': ve.message_dict}, status=http_status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error during bulk create: {e}", exc_info=True)
            return Response({'error': 'Failed to create site settings.'}, status=http_status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['patch'], url_path='bulk-update')
    def bulk_update(self, request):
        require_detailed_permission(request, "Settings", action="edit_value")
        user = self.request.user
        data = request.data
        if not isinstance(data, list):
            return Response({'detail': 'Expected a list of objects.'}, status=http_status.HTTP_400_BAD_REQUEST)

        updated_items = []
        try:
            for item in data:
                try:
                    instance = SiteSetting.objects.get(id=item.get('id'))
                except SiteSetting.DoesNotExist:
                    continue
                
                # Permission Check
                if user.location and instance.location_id != user.location_id:
                    continue # Skip settings that don't belong to the user
                
                # Prevent key change
                if 'key' in item and item['key'] != instance.key:
                    return Response({'error': f"Editing the 'key' name for '{instance.key}' is not allowed."}, 
                                   status=http_status.HTTP_400_BAD_REQUEST)

                serializer = SiteSettingSerializer(instance, data=item, partial=True)
                serializer.is_valid(raise_exception=True)
                serializer.save(modified_by=user)
                updated_items.append(serializer.data)

            return Response(updated_items, status=http_status.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error during bulk update: {e}", exc_info=True)
            return Response({'error': 'Failed to update site settings.'}, status=http_status.HTTP_500_INTERNAL_SERVER_ERROR)

    def _settings_scope(self, request, *, from_body=False):
        src = request.data if from_body else request.query_params
        raw_site = src.get("site_id") if from_body else src.get("site")
        if not raw_site:
            raw_site = src.get("site")
        raw_loc = src.get("location_id") if from_body else src.get("location")
        if not raw_loc:
            raw_loc = src.get("location")

        def _clean(value):
            if value is None:
                return None
            text = str(value).strip()
            if text.lower() in ("", "null", "undefined", "all", "none"):
                return None
            return text

        site_id = _clean(raw_site)
        location_id = _clean(raw_loc)
        user = request.user
        site = None
        if site_id:
            site = LocationSite.objects.filter(id=site_id, is_active=True).first()
            if not site:
                raise ValidationError({"site_id": "Site not found or inactive."})
            location_id = str(site.location_id)

        if not getattr(user, "is_superuser", False):
            user_location_id = getattr(user, "location_id", None)
            if not user_location_id:
                raise ValidationError("No organisation on this account.")
            location_id = str(user_location_id)
            if site and str(site.location_id) != location_id:
                raise ValidationError("Site is not in your organisation.")

        return location_id, (str(site.id) if site else None), site

    @staticmethod
    def _labour_law_payload(location_id, site_id, enabled, max_days, max_hours, inherited):
        return {
            "labour_law_limit_enabled": enabled,
            "max_consecutive_work_days": max_days,
            "max_monthly_work_hours": max_hours,
            "inherited": inherited,
            "scope": "site" if site_id else ("org" if location_id else "global"),
            "location_id": str(location_id) if location_id else None,
            "site_id": str(site_id) if site_id else None,
        }

    @action(detail=False, methods=["get", "put"], url_path="labour-law")
    def labour_law(self, request):
        """Read/write labour-law limits for header Site, or organisation default when Site is All."""
        from patrol_backend.utils.consecutive_work import (
            _parse_bool,
            resolve_labour_law_settings,
            upsert_org_labour_law_settings,
            upsert_site_consecutive_work_settings,
        )

        try:
            location_id, site_id, site = self._settings_scope(
                request, from_body=request.method == "PUT"
            )
        except ValidationError as exc:
            detail = exc.detail
            if isinstance(detail, dict):
                first = next(iter(detail.values()), "Invalid labour-law scope")
                detail = first[0] if isinstance(first, list) else first
            return Response({"error": str(detail)}, status=http_status.HTTP_400_BAD_REQUEST)

        if request.method == "GET":
            enabled, max_days, max_hours, inherited = resolve_labour_law_settings(
                location_id, site_id
            )
            return Response(
                self._labour_law_payload(
                    location_id, site_id, enabled, max_days, max_hours, inherited
                )
            )

        if request.method != "GET":
            require_detailed_permission(
                request, "Settings", action="save_labour_law_limits"
            )

        if "labour_law_limit_enabled" not in request.data:
            return Response(
                {"error": "labour_law_limit_enabled is required"},
                status=http_status.HTTP_400_BAD_REQUEST,
            )
        enabled = _parse_bool(request.data.get("labour_law_limit_enabled"), False)
        max_days = request.data.get("max_consecutive_work_days")
        max_hours = request.data.get("max_monthly_work_hours")
        user = request.user
        if site is not None:
            upsert_site_consecutive_work_settings(
                site,
                enabled=enabled,
                max_days=max_days,
                max_hours=max_hours,
                user=user,
            )
        else:
            upsert_org_labour_law_settings(
                location_id,
                enabled=enabled,
                max_days=max_days,
                max_hours=max_hours,
                user=user,
            )
        enabled, max_days, max_hours, inherited = resolve_labour_law_settings(
            location_id, site_id
        )
        return Response(
            self._labour_law_payload(
                location_id, site_id, enabled, max_days, max_hours, inherited
            )
        )

    @action(detail=False, methods=["put"], url_path="values")
    def upsert_values(self, request):
        """Save setting values for header Site, or organisation default when Site is All."""
        from scheduler.site_setting_values import upsert_setting_value

        try:
            location_id, site_id, _site = self._settings_scope(request, from_body=True)
        except ValidationError as exc:
            detail = exc.detail
            if isinstance(detail, dict):
                first = next(iter(detail.values()), "Invalid settings scope")
                detail = first[0] if isinstance(first, list) else first
            return Response({"error": str(detail)}, status=http_status.HTTP_400_BAD_REQUEST)

        items = request.data.get("items") if isinstance(request.data, dict) else request.data
        if not isinstance(items, list) or not items:
            return Response(
                {"error": "Expected items: [{key, value, unit}]"},
                status=http_status.HTTP_400_BAD_REQUEST,
            )

        boundary_keys = {
            "boundary_exit_buffer_m",
            "boundary_outside_buffer_min",
            "boundary_still_outside_reminder_min",
            "location_missing_timeout_min",
        }
        submitted_keys = {
            item.get("key")
            for item in items
            if isinstance(item, dict) and item.get("key")
        }
        if submitted_keys & boundary_keys:
            require_detailed_permission(
                request, "Settings", action="save_boundary_settings"
            )
        if submitted_keys - boundary_keys or not submitted_keys:
            require_detailed_permission(request, "Settings", action="edit_value")

        updated = []
        try:
            for item in items:
                if not isinstance(item, dict):
                    continue
                key = item.get("key")
                if not key:
                    continue
                row = upsert_setting_value(
                    key,
                    item.get("value"),
                    item.get("unit"),
                    location_id=location_id,
                    site_id=site_id,
                    user=request.user,
                )
                data = SiteSettingSerializer(row).data
                data["inherited"] = False
                data["scope"] = "site" if site_id else ("org" if location_id else "global")
                updated.append(data)
        except ValueError as exc:
            return Response({"error": str(exc)}, status=http_status.HTTP_400_BAD_REQUEST)

        return Response(updated, status=http_status.HTTP_200_OK)

    @action(detail=False, methods=['post'], url_path='bulk-delete')
    def bulk_delete(self, request):
        ids = request.data.get('ids', [])
        if not isinstance(ids, list):
           return Response({'detail': 'Expected a list of UUIDs in "ids".'}, status=status.HTTP_400_BAD_REQUEST)


from rest_framework import viewsets, permissions
from rest_framework.response import Response
from rest_framework import status
from .models import CheckpointTemplate, ChecklistItem, ChecklistTemplate
from .serializers import CheckpointTemplateSerializer, ChecklistItemSerializer, ChecklistTemplateSerializer

class CheckpointTemplateViewSet(viewsets.ModelViewSet):

    queryset = CheckpointTemplate.objects.filter(is_deleted=False)
    serializer_class = CheckpointTemplateSerializer
    permission_classes = [permissions.IsAuthenticated]

    @action(detail=False, methods=['get'], url_path='all')
    def get_all_templates(self, request):
        templates = CheckpointTemplate.objects.filter(is_deleted=False)
        result = [self._enrich_template(template) for template in templates]
        return Response(result, status=status.HTTP_200_OK)

    @action(detail=False, methods=['get'], url_path='by-shift-location/(?P<shift_id>[^/.]+)/(?P<location_id>[^/.]+)')
    def by_shift_and_location(self, request, shift_id=None, location_id=None):
        templates = CheckpointTemplate.objects.filter(
            shift_id=shift_id,
            location_id=location_id,
            is_deleted=False
        )
        if not templates.exists():
            return Response({"detail": "No templates found for this shift and location."}, status=status.HTTP_404_NOT_FOUND)

        result = [self._enrich_template(template) for template in templates]
        return Response(result, status=status.HTTP_200_OK)

    @action(detail=False, methods=['get'], url_path='by-location/(?P<location_id>[^/.]+)')
    def by_location(self, request, location_id=None):
        """
        Get all checkpoint templates for a specific location.
        
        URL: /checkpoint-templates/by-location/{location_id}/
        """
        templates = CheckpointTemplate.objects.filter(
            location_id=location_id,
            is_deleted=False
        )
        
        if not templates.exists():
            return Response(
                {"detail": "No templates found for this location."}, 
                status=status.HTTP_404_NOT_FOUND
            )
        
        result = [self._enrich_template(template) for template in templates]
        return Response(result, status=status.HTTP_200_OK)        

    @action(detail=False, methods=['get'], url_path='by-shift/(?P<shift_id>[^/.]+)')
    def by_shift(self, request, shift_id=None):
        templates = CheckpointTemplate.objects.filter(shift_id=shift_id, is_deleted=False)
        if not templates.exists():
            return Response({"detail": "No templates found for this shift."}, status=status.HTTP_404_NOT_FOUND)

        result = []
        for template in templates:
            enriched_checkpoints = []
            for item in template.checkpoints:
                checkpoint_id = item.get("checkpoint_id")
                time = item.get("time")
                checklist_template_id = item.get("checklist_template_id")

                checkpoint = Checkpoint.objects.filter(id=checkpoint_id, is_deleted=False).first()
                checklist_template = None
                if checklist_template_id:
                    checklist_template = ChecklistTemplate.objects.filter(
                        id=checklist_template_id,
                        is_deleted=False
                    ).first()

                if checkpoint:
                    enriched = {
                        "time": time,
                        "checkpoint": {
                            "id": str(checkpoint.id),
                            "label": checkpoint.label,
                            "type": checkpoint.type,
                            "data": checkpoint.data,
                            "latitude": checkpoint.latitude,
                            "longitude": checkpoint.longitude,
                            "location_id": checkpoint.location_id,
                        },
                    }
                    if checklist_template:
                        enriched["checklist_template_id"] = str(checklist_template.id)
                        enriched["checklist_template_name"] = checklist_template.name
                    enriched_checkpoints.append(enriched)

            result.append({
                "template_id": str(template.id),
                "template_name": template.template_name,
                "shift_id": str(template.shift_id),
                "checkpoints": enriched_checkpoints
            })

        return Response(result, status=status.HTTP_200_OK)

    def perform_create(self, serializer):
        require_detailed_permission(self.request, "Organization", tab="checkpoint_templates", action="create")
        serializer.save(created_by=self.request.user)
    
    def _enrich_template(self, template):
        enriched_checkpoints = []
        for item in template.checkpoints:
            checkpoint_id = item.get("checkpoint_id")
            time = item.get("time")
            checklist_template_id = item.get("checklist_template_id")

            checkpoint = Checkpoint.objects.filter(id=checkpoint_id, is_deleted=False).first()
            checklist_template = None
            if checklist_template_id:
                checklist_template = ChecklistTemplate.objects.filter(
                    id=checklist_template_id,
                    is_deleted=False
                ).first()

            if checkpoint:
                enriched = {
                    "time": time,
                    "checkpoint": {
                        "id": str(checkpoint.id),
                        "label": checkpoint.label,
                        "type": checkpoint.type,
                        "data": checkpoint.data,
                        "latitude": checkpoint.latitude,
                        "longitude": checkpoint.longitude,
                        "location_id": checkpoint.location_id,
                    },
                }
                if checklist_template:
                    enriched["checklist_template_id"] = str(checklist_template.id)
                    enriched["checklist_template_name"] = checklist_template.name
                enriched_checkpoints.append(enriched)

        return {
            "template_id": str(template.id),
            "template_name": template.template_name,
            "shift_id": str(template.shift_id),
            "location_id": str(template.location_id),
            "checkpoints": enriched_checkpoints
        }

    def perform_update(self, serializer):
        require_detailed_permission(self.request, "Organization", tab="checkpoint_templates", action="edit")
        serializer.save(modified_by=self.request.user)

    def perform_destroy(self, instance):
        require_detailed_permission(self.request, "Organization", tab="checkpoint_templates", action="delete")
        instance.delete(user=self.request.user)


class ChecklistItemViewSet(viewsets.ModelViewSet):
    """
    CRUD for checklist master items.
    """
    serializer_class = ChecklistItemSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        """
        Location-scoped + optional search.
        - Superadmin: can see all or filter by ?location_id=
        - Location admins/others: restricted to their own location only.
        """
        user = self.request.user
        qs = ChecklistItem.objects.filter(is_deleted=False)

        # Restrict by role/location
        user_location_id = getattr(user, 'location_id', None)
        is_super = getattr(user, 'role', None) in ['superadmin', 'super_admin'] or user.is_superuser

        param_location_id = self.request.query_params.get('location_id')

        if is_super:
            if param_location_id and param_location_id != 'All':
                qs = qs.filter(location_id=param_location_id)
        else:
            # Non-super users only see their own location's items
            if user_location_id:
                qs = qs.filter(location_id=user_location_id)
            else:
                qs = qs.none()

        # Simple search by label
        search = self.request.query_params.get('search')
        if search:
            qs = qs.filter(label__icontains=search)

        return qs

    def perform_create(self, serializer):
        require_detailed_permission(self.request, "Organization", tab="checklists", action="create")
        serializer.save(created_by=self.request.user)

    def perform_update(self, serializer):
        require_detailed_permission(self.request, "Organization", tab="checklists", action="edit")
        serializer.save(modified_by=self.request.user)

    def perform_destroy(self, instance):
        require_detailed_permission(self.request, "Organization", tab="checklists", action="delete")
        instance.delete(user=self.request.user)


class ChecklistTemplateViewSet(viewsets.ModelViewSet):
    """
    CRUD for checklist templates (groups of items).
    """
    serializer_class = ChecklistTemplateSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        """
        Location-scoped + optional search.
        - Superadmin: can see all or filter by ?location_id=
        - Location admins/others: restricted to their own location only.
        """
        user = self.request.user
        qs = ChecklistTemplate.objects.filter(is_deleted=False)

        user_location_id = getattr(user, 'location_id', None)
        is_super = getattr(user, 'role', None) in ['superadmin', 'super_admin'] or user.is_superuser

        param_location_id = self.request.query_params.get('location_id')

        if is_super:
            if param_location_id and param_location_id != 'All':
                qs = qs.filter(location_id=param_location_id)
        else:
            if user_location_id:
                qs = qs.filter(location_id=user_location_id)
            else:
                qs = qs.none()

        # Simple search by template name
        search = self.request.query_params.get('search')
        if search:
            qs = qs.filter(name__icontains=search)

        return qs

    def perform_create(self, serializer):
        require_detailed_permission(self.request, "Organization", tab="checklist_templates", action="create")
        serializer.save(created_by=self.request.user)

    def perform_update(self, serializer):
        require_detailed_permission(self.request, "Organization", tab="checklist_templates", action="edit")
        serializer.save(modified_by=self.request.user)

    def perform_destroy(self, instance):
        require_detailed_permission(self.request, "Organization", tab="checklist_templates", action="delete")
        instance.delete(user=self.request.user)

# from rest_framework.views import APIView
# from rest_framework.response import Response
# from rest_framework import status, permissions
# from .models import CheckpointTemplate, Checkpoint
# from .serializers import CheckpointTemplateSerializer
# from django.shortcuts import get_object_or_404

# class CheckpointTemplateByShiftView(APIView):
#     permission_classes = [permissions.IsAuthenticated]

#     def get(self, request, shift_id):
#         templates = CheckpointTemplate.objects.filter(shift_id=shift_id, is_deleted=False)
#         if not templates.exists():
#             return Response({"detail": "No templates found for this shift."}, status=status.HTTP_404_NOT_FOUND)

#         result = []
#         for template in templates:
#             enriched_checkpoints = []
#             for item in template.checkpoints:
#                 checkpoint_id = item.get("checkpoint_id")
#                 time = item.get("time")
#                 checkpoint = Checkpoint.objects.filter(id=checkpoint_id, is_deleted=False).first()
#                 if checkpoint:
#                     enriched_checkpoints.append({
#                         "time": time,
#                         "checkpoint": {
#                             "id": str(checkpoint.id),
#                             "label": checkpoint.label,
#                             "type": checkpoint.type,
#                             "data": checkpoint.data,
#                             "latitude": checkpoint.latitude,
#                             "longitude": checkpoint.longitude,
#                             "location_id": checkpoint.location_id,
#                         }
#                     })
#             result.append({
#                 "template_id": str(template.id),
#                 "template_name": template.template_name,
#                 "shift_id": str(template.shift_id),
#                 "checkpoints": enriched_checkpoints
#             })

#         return Response(result, status=status.HTTP_200_OK)