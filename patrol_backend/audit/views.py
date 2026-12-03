from __future__ import annotations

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


def _parse_dt(value: str | None):
    if not value:
        return None
    value = value.strip()
    dt = parse_datetime(value)
    if dt is not None:
        return dt
    d = parse_date(value)
    if d is not None:
        from datetime import datetime, time

        from django.utils import timezone as dj_tz

        dt = datetime.combine(d, time.min)
        if dj_tz.is_aware(dj_tz.now()):
            dt = dj_tz.make_aware(dt, dj_tz.get_current_timezone())
        return dt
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


def filter_audit_logs(qs, params):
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

    date_from = _parse_dt(params.get("date_from"))
    if date_from is not None:
        qs = qs.filter(created_at__gte=date_from)

    date_to = _parse_dt(params.get("date_to"))
    if date_to is not None:
        # If date-only (midnight), include the whole day by treating as end-of-day
        raw_to = (params.get("date_to") or "").strip()
        if "T" not in raw_to and " " not in raw_to and len(raw_to) <= 10:
            from datetime import datetime, time, timedelta

            from django.utils import timezone as dj_tz

            end = datetime.combine(date_to.date(), time.max)
            if dj_tz.is_aware(dj_tz.now()):
                end = dj_tz.make_aware(end, dj_tz.get_current_timezone())
            # time.max can be awkward; use next-day exclusive if needed
            qs = qs.filter(created_at__lt=end + timedelta(microseconds=1))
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
        qs = ApiAuditLog.objects.select_related("user", "user_device").order_by("-created_at")
        qs = filter_audit_logs(qs, request.query_params)
        page_qs, pagination = paginate_queryset(qs, request)
        data = ApiAuditLogListSerializer(page_qs, many=True).data
        logging_enabled = bool(getattr(settings, "AUDIT_API_LOGGING_ENABLED", False))
        return _ok(
            "Audit logs fetched",
            data,
            pagination=pagination,
            audit_logging_enabled=logging_enabled,
        )


class ApiAuditLogDetailView(APIView):
    """GET /audit/logs/<request_id>/ — Super Admin detail + execution steps."""

    permission_classes = [permissions.IsAuthenticated, IsSuperAdmin]

    def get(self, request, request_id):
        try:
            log = (
                ApiAuditLog.objects.select_related("user", "user_device")
                .get(request_id=request_id)
            )
        except (ApiAuditLog.DoesNotExist, ValueError):
            return _err("Audit log not found.", code=status.HTTP_404_NOT_FOUND)
        data = ApiAuditLogDetailSerializer(log).data
        return _ok("Audit log detail fetched", data)
