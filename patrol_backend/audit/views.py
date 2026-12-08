from __future__ import annotations

from datetime import datetime, time, timedelta, timezone as dt_timezone

from django.conf import settings
from django.db.models import Q
from django.utils.dateparse import parse_date, parse_datetime
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import ApiAuditLog
from .pagination import paginate_queryset
from .permissions import IsSuperAdmin
from .serializers import ApiAuditLogDetailSerializer, ApiAuditLogListSerializer
from .timezone_utils import make_aware_in_tz, resolve_client_timezone


def _ok(message, data=None, code=status.HTTP_200_OK, **extra):
    payload = {"status": "success", "message": message, "data": data}
    if extra:
        payload.update(extra)
    return Response(payload, status=code)


def _err(message, data=None, code=status.HTTP_400_BAD_REQUEST):
    return Response(
        {"status": "error", "message": message, "data": data},
        status=code,
    )


def _parse_dt(value: str | None, client_tz):
    """
    Parse date/datetime from the browser.

    - Aware values (ISO with offset / Z): keep instant, normalize to UTC.
    - Naive values: interpret as client_tz wall clock, then convert to UTC.
    - Date-only: start of that local day in client_tz → UTC.
    """
    if not value:
        return None
    value = value.strip()
    dt = parse_datetime(value)
    if dt is not None:
        if dt.tzinfo is None:
            dt = make_aware_in_tz(dt, client_tz)
        return dt.astimezone(dt_timezone.utc)
    d = parse_date(value)
    if d is not None:
        local = make_aware_in_tz(datetime.combine(d, time.min), client_tz)
        return local.astimezone(dt_timezone.utc)
    return None


def _status_class_filter(qs, raw: str):
    """
    Exact status_code, or class shorthand: 2xx / 4xx / 5xx.
    """
    raw = (raw or "").strip().lower()
    if not raw:
        return qs
    if raw.endswith("xx") and len(raw) == 3 and raw[0].isdigit():
        hundreds = int(raw[0])
        return qs.filter(status_code__gte=hundreds * 100, status_code__lt=hundreds * 100 + 100)
    try:
        code = int(raw)
    except (TypeError, ValueError):
        return qs
    return qs.filter(status_code=code)


def _organization_filter(qs, params):
    """
    Filter by user's location (organization).

    Params accepted: organization, organization_id, location_id, location
    Special values for no-org logs: none | no_org | null | -
    """
    raw = (
        params.get("organization")
        or params.get("organization_id")
        or params.get("location_id")
        or params.get("location")
        or ""
    ).strip()
    if not raw:
        return qs
    key = raw.lower()
    if key in {"none", "no_org", "no-org", "null", "-"}:
        return qs.filter(Q(user__isnull=True) | Q(user__location__isnull=True))
    return qs.filter(user__location_id=raw)


def _truthy(raw: str) -> bool:
    return (raw or "").strip().lower() in {"1", "true", "yes", "on", "include"}


def _include_superadmin_logs(params) -> bool:
    """
    Default False: hide Super Admin actor logs.
    Opt-in via include_superadmin=true|1|yes|include
    or superadmin_logs=include.
    """
    if "include_superadmin" in params:
        return _truthy(params.get("include_superadmin"))
    mode = (params.get("superadmin_logs") or "").strip().lower()
    if mode in {"include", "included", "show", "all"}:
        return True
    if mode in {"exclude", "excluded", "hide", "none"}:
        return False
    return False


def _superadmin_actor_q():
    return Q(user__is_superuser=True) | Q(
        user__role__iexact="superadmin"
    ) | Q(user__role__iexact="super_admin")


def filter_audit_logs(qs, params, client_tz=None):
    from zoneinfo import ZoneInfo

    client_tz = client_tz or ZoneInfo("UTC")

    # Default: exclude Super Admin logs unless explicitly included.
    if not _include_superadmin_logs(params):
        qs = qs.exclude(_superadmin_actor_q())

    request_id = (params.get("request_id") or "").strip()
    if request_id:
        qs = qs.filter(request_id=request_id)

    user_id = (params.get("user_id") or "").strip()
    if user_id:
        qs = qs.filter(user_id=user_id)

    user_q = (params.get("user") or params.get("user_email") or "").strip()
    if user_q:
        qs = qs.filter(
            Q(user__email__icontains=user_q) | Q(user__name__icontains=user_q)
        )

    # employee_code on authapp.User; employee_id accepted as alias (not user UUID)
    employee_code = (
        params.get("employee_code") or params.get("employee_id") or ""
    ).strip()
    if employee_code:
        qs = qs.filter(user__employee_code__icontains=employee_code)

    qs = _organization_filter(qs, params)

    http_method = (params.get("http_method") or "").strip().upper()
    if http_method:
        qs = qs.filter(http_method=http_method)

    status_raw = (params.get("status_code") or params.get("status") or "").strip()
    if status_raw:
        qs = _status_class_filter(qs, status_raw)

    endpoint = (params.get("endpoint") or "").strip()
    if endpoint:
        qs = qs.filter(endpoint__icontains=endpoint)

    ip_address = (params.get("ip_address") or "").strip()
    if ip_address:
        qs = qs.filter(ip_address=ip_address)

    date_from = _parse_dt(params.get("date_from"), client_tz)
    if date_from is not None:
        qs = qs.filter(created_at__gte=date_from)

    date_to_raw = (params.get("date_to") or "").strip()
    date_to = _parse_dt(date_to_raw, client_tz)
    if date_to is not None:
        # Date-only → inclusive end of that local day (converted to UTC).
        if "T" not in date_to_raw and " " not in date_to_raw and len(date_to_raw) <= 10:
            local_day = make_aware_in_tz(
                datetime.combine(parse_date(date_to_raw), time.max),
                client_tz,
            )
            end_utc = local_day.astimezone(dt_timezone.utc)
            qs = qs.filter(created_at__lt=end_utc + timedelta(microseconds=1))
        else:
            qs = qs.filter(created_at__lte=date_to)

    client_type = (params.get("client_type") or "").strip().lower()
    if client_type:
        qs = qs.filter(user_device__client_type__iexact=client_type)

    device_id = (params.get("device_id") or "").strip()
    if device_id:
        qs = qs.filter(user_device__device_id=device_id)

    return qs


class ApiAuditLogListView(APIView):
    """GET /audit/logs/ — Super Admin paginated Approach-1 API ledger."""

    permission_classes = [permissions.IsAuthenticated, IsSuperAdmin]

    def get(self, request):
        client_tz, tz_name = resolve_client_timezone(request, request.query_params)
        qs = ApiAuditLog.objects.select_related(
            "user", "user__location", "user_device"
        ).order_by("-created_at")
        qs = filter_audit_logs(qs, request.query_params, client_tz=client_tz)
        page_qs, pagination = paginate_queryset(qs, request)
        data = ApiAuditLogListSerializer(
            page_qs, many=True, context={"client_tz": client_tz}
        ).data
        logging_enabled = bool(getattr(settings, "AUDIT_API_LOGGING_ENABLED", False))
        return _ok(
            "Audit logs fetched",
            data,
            pagination=pagination,
            audit_logging_enabled=logging_enabled,
            timezone=tz_name,
        )


class ApiAuditLogDetailView(APIView):
    """GET /audit/logs/<request_id>/ — Super Admin detail + execution steps."""

    permission_classes = [permissions.IsAuthenticated, IsSuperAdmin]

    def get(self, request, request_id):
        client_tz, tz_name = resolve_client_timezone(request, request.query_params)
        try:
            log = (
                ApiAuditLog.objects.select_related(
                    "user", "user__location", "user_device"
                ).get(request_id=request_id)
            )
        except (ApiAuditLog.DoesNotExist, ValueError):
            return _err("Audit log not found.", code=status.HTTP_404_NOT_FOUND)
        data = ApiAuditLogDetailSerializer(
            log, context={"client_tz": client_tz}
        ).data
        return _ok("Audit log detail fetched", data, timezone=tz_name)
