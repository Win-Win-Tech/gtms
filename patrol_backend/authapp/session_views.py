"""Super Admin read APIs for auth login sessions (Phase 1 list + detail)."""

from __future__ import annotations

from django.utils.dateparse import parse_date, parse_datetime
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from audit.pagination import paginate_queryset
from audit.permissions import IsSuperAdmin

from .models import AuthLoginSession
from .session_logging import session_logging_enabled
from .session_serializers import AuthLoginSessionSerializer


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


def filter_auth_sessions(qs, params):
    user_id = (params.get("user_id") or "").strip()
    if user_id:
        qs = qs.filter(user_id=user_id)

    employee_code = (params.get("employee_code") or "").strip()
    if employee_code:
        qs = qs.filter(employee_code__icontains=employee_code)

    client_type = (params.get("client_type") or "").strip().lower()
    if client_type:
        qs = qs.filter(client_type__iexact=client_type)

    status_raw = (params.get("status") or "all").strip().lower()
    if status_raw == "open":
        qs = qs.filter(logged_out_at__isnull=True)
    elif status_raw == "closed":
        qs = qs.filter(logged_out_at__isnull=False)
    # "all" / anything else → no status filter

    date_from = _parse_dt(params.get("date_from"))
    if date_from is not None:
        qs = qs.filter(logged_in_at__gte=date_from)

    date_to = _parse_dt(params.get("date_to"))
    if date_to is not None:
        raw_to = (params.get("date_to") or "").strip()
        if "T" not in raw_to and " " not in raw_to and len(raw_to) <= 10:
            from datetime import datetime, time, timedelta

            from django.utils import timezone as dj_tz

            end = datetime.combine(date_to.date(), time.max)
            if dj_tz.is_aware(dj_tz.now()):
                end = dj_tz.make_aware(end, dj_tz.get_current_timezone())
            qs = qs.filter(logged_in_at__lt=end + timedelta(microseconds=1))
        else:
            qs = qs.filter(logged_in_at__lte=date_to)

    return qs


class AuthLoginSessionListView(APIView):
    """GET /auth/sessions/ — Super Admin paginated login sessions."""

    permission_classes = [permissions.IsAuthenticated, IsSuperAdmin]

    def get(self, request):
        qs = AuthLoginSession.objects.select_related("user", "user_device").order_by(
            "-logged_in_at"
        )
        qs = filter_auth_sessions(qs, request.query_params)
        page_qs, pagination = paginate_queryset(qs, request)
        data = AuthLoginSessionSerializer(page_qs, many=True).data
        return _ok(
            "Auth sessions fetched",
            data,
            pagination=pagination,
            auth_session_logging_enabled=session_logging_enabled(),
        )


class AuthLoginSessionDetailView(APIView):
    """GET /auth/sessions/<uuid:id>/ — Super Admin session detail."""

    permission_classes = [permissions.IsAuthenticated, IsSuperAdmin]

    def get(self, request, id):
        try:
            session = AuthLoginSession.objects.select_related("user", "user_device").get(
                id=id
            )
        except (AuthLoginSession.DoesNotExist, ValueError):
            return _err("Auth session not found.", code=status.HTTP_404_NOT_FOUND)
        data = AuthLoginSessionSerializer(session).data
        return _ok("Auth session detail fetched", data)
