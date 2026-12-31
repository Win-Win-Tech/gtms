"""Vehicle number, date filters, and photo helpers."""

from datetime import datetime, timedelta

from django.db.models import Q
from rest_framework.exceptions import ValidationError

from patrol_backend.utils.timezone_utils import (
    convert_date_range_to_utc,
    get_user_timezone_from_request,
    get_user_today,
)


def normalize_vehicle_number(value):
    """Strip, uppercase, and remove spaces before compare/store."""
    text = str(value or "").strip().upper()
    return "".join(text.split())


def collect_uploaded_photos(request):
    files = []
    for key in ("photos", "photo", "images", "image"):
        files.extend(request.FILES.getlist(key))
    # Deduplicate by object identity while preserving order
    seen = set()
    unique = []
    for f in files:
        ident = id(f)
        if ident in seen:
            continue
        seen.add(ident)
        unique.append(f)
    return unique


def require_site(request, *, required=True):
    from authapp.site_access import assert_caller_can_access_site, get_site_or_error

    site_id = None
    if hasattr(request, "data"):
        try:
            site_id = request.data.get("site_id")
        except Exception:
            site_id = None
    if not site_id:
        site_id = request.query_params.get("site_id")
    if not site_id or str(site_id).lower() in ("all", "null", "undefined"):
        if required:
            raise ValidationError({"site_id": ["This field is required."]})
        return None
    site = get_site_or_error(site_id)
    assert_caller_can_access_site(request.user, site)
    return site


def apply_vehicle_site_filter(queryset, request):
    from authapp.site_access import (
        allowed_site_ids,
        assert_caller_can_access_site,
        get_site_or_error,
        is_org_admin,
    )
    from rest_framework.exceptions import PermissionDenied

    caller = request.user
    raw_site = request.query_params.get("site_id") or None
    site_id = None if not raw_site or str(raw_site).lower() in ("all", "null", "undefined") else raw_site
    location_id = request.query_params.get("location_id") or request.query_params.get("location") or None
    org_id = location_id if location_id and location_id != "All" else None
    if not org_id:
        org_id = getattr(caller, "location_id", None)

    if site_id:
        site = get_site_or_error(site_id)
        assert_caller_can_access_site(caller, site)
        if org_id and str(site.location_id) != str(org_id):
            raise ValidationError({"site_id": "Site does not belong to that organisation."})
        if not caller.is_superuser and caller.location_id:
            if str(site.location_id) != str(caller.location_id):
                raise PermissionDenied("Site does not belong to your organisation.")
        return queryset.filter(site_id=site.id)

    if caller.is_superuser:
        if org_id:
            return queryset.filter(location_id=org_id)
        return queryset

    if is_org_admin(caller) or getattr(caller, "all_org_sites", False):
        if not org_id:
            return queryset.none()
        return queryset.filter(location_id=org_id)

    if not org_id:
        return queryset.none()

    allowed = allowed_site_ids(caller)
    return queryset.filter(Q(location_id=org_id) & Q(site_id__in=allowed))


def apply_checkin_date_filter(queryset, request, location_id, date_filter, start_date=None, end_date=None):
    """Filter jobs by check-in activity day in the requester timezone."""
    user_tz = get_user_timezone_from_request(request, location_id=location_id)
    user_today = get_user_today(user_tz)
    date_filter = (date_filter or "today").lower()

    if date_filter in ("all", ""):
        return queryset

    def _apply(range_start, range_end):
        start_utc, end_utc = convert_date_range_to_utc(range_start, range_end, user_tz)
        return queryset.filter(checkin_at__gte=start_utc, checkin_at__lte=end_utc)

    if date_filter == "today":
        return _apply(user_today, user_today)

    if date_filter in ("week", "this_week"):
        start_week = user_today - timedelta(days=user_today.weekday())
        end_week = start_week + timedelta(days=6)
        return _apply(start_week, end_week)

    if date_filter in ("month", "this_month"):
        start_of_month = user_today.replace(day=1)
        if user_today.month == 12:
            end_of_month = user_today.replace(year=user_today.year + 1, month=1, day=1) - timedelta(days=1)
        else:
            end_of_month = user_today.replace(month=user_today.month + 1, day=1) - timedelta(days=1)
        return _apply(start_of_month, end_of_month)

    if date_filter == "custom" and start_date and end_date:
        try:
            start_obj = datetime.strptime(str(start_date)[:10], "%Y-%m-%d").date()
            end_obj = datetime.strptime(str(end_date)[:10], "%Y-%m-%d").date()
            return _apply(start_obj, end_obj)
        except ValueError as exc:
            raise ValueError("Invalid date format. Use YYYY-MM-DD.") from exc

    if start_date and end_date:
        try:
            start_obj = datetime.strptime(str(start_date)[:10], "%Y-%m-%d").date()
            end_obj = datetime.strptime(str(end_date)[:10], "%Y-%m-%d").date()
            return _apply(start_obj, end_obj)
        except ValueError as exc:
            raise ValueError("Invalid date format. Use YYYY-MM-DD.") from exc

    return _apply(user_today, user_today)


def filtered_jobs(request):
    from .models import VehicleJob

    qs = VehicleJob.objects.select_related(
        "location", "site", "checkin_by", "checkout_by"
    ).prefetch_related("photos")

    qs = apply_vehicle_site_filter(qs, request)

    search = (request.query_params.get("search") or "").strip()
    if search:
        compact = normalize_vehicle_number(search)
        qs = qs.filter(
            Q(vehicle_number__icontains=compact)
            | Q(vehicle_number__icontains=search)
            | Q(customer_name__icontains=search)
            | Q(phone__icontains=search)
        )

    status_filter = (request.query_params.get("status") or "").strip().lower()
    if status_filter and status_filter != "all":
        if status_filter not in (VehicleJob.STATUS_CHECKED_IN, VehicleJob.STATUS_CHECKED_OUT):
            raise ValidationError({"status": "Invalid status. Choose checked_in or checked_out."})
        qs = qs.filter(status=status_filter)

    location_id = request.query_params.get("location_id") or request.query_params.get("location")
    if not location_id or str(location_id) == "All":
        location_id = getattr(request.user, "location_id", None)

    date_filter = request.query_params.get("date_filter")
    start_date = request.query_params.get("start_date")
    end_date = request.query_params.get("end_date")
    if not date_filter and start_date and end_date:
        date_filter = "custom"
    if not date_filter:
        date_filter = "today"
    qs = apply_checkin_date_filter(qs, request, location_id, date_filter, start_date, end_date)
    return qs
