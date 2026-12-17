from rest_framework import serializers
import pytz
from datetime import datetime, timedelta
from django.apps import apps
from .models import AttendanceCheckin, CheckInLog
from patrol_backend.utils.timezone_utils import (
    get_user_timezone_from_request,
    to_user_timezone,
    convert_date_range_to_utc,
)


def _get_site_setting_int_local(key, location_id=None, default_value=None, site_id=None):
    """Read integer SiteSetting value without importing dashboard.views."""
    try:
        SiteSetting = apps.get_model("scheduler", "SiteSetting")
        raw = SiteSetting.get_setting(
            key=key,
            location_id=location_id,
            site_id=site_id,
            default_value=default_value,
        )
        if raw is None:
            return default_value
        return int(raw)
    except Exception:
        return default_value


def _log_audit_meta(log, user_tz):
    """Extract regularisation audit metadata from a CheckInLog without raising on missing relations."""
    if log is None:
        return {
            "is_regularised": False,
            "edit_reason": None,
            "original_timestamp": None,
            "edited_by_name": None,
            "edited_on": None,
        }
    edited_by_name = None
    if getattr(log, "edited_by_id", None):
        edited_by_obj = getattr(log, "edited_by", None)
        edited_by_name = getattr(edited_by_obj, "name", None) if edited_by_obj else None
    orig_ts = getattr(log, "original_timestamp", None)
    edited_on = getattr(log, "edited_on", None)
    return {
        "is_regularised": bool(
            getattr(log, "is_regularised", False)
            or getattr(log, "edited_by_id", None)
            or edited_on
        ),
        "edit_reason": getattr(log, "edit_reason", None) or None,
        "original_timestamp": to_user_timezone(orig_ts, user_tz).isoformat() if orig_ts else None,
        "edited_by_name": edited_by_name,
        "edited_on": to_user_timezone(edited_on, user_tz).isoformat() if edited_on else None,
    }


def _build_log_pairs(logs, user_tz):
    """Pair checkin→checkout in order. Leftover checkouts (no open checkin, or not after it) stay unpaired."""
    pairs = []
    open_checkin = None
    open_checkin_log = None
    for log in logs:
        if log.type == "checkin":
            if open_checkin is not None:
                pairs.append(_log_pair_payload(
                    user_tz, checkin_log=open_checkin_log
                ))
            open_checkin = log.timestamp
            open_checkin_log = log
        elif log.type == "checkout":
            if open_checkin is not None and log.timestamp > open_checkin:
                duration_minutes = int((log.timestamp - open_checkin).total_seconds() // 60)
                pairs.append(_log_pair_payload(
                    user_tz,
                    checkin_log=open_checkin_log,
                    checkout_log=log,
                    duration_minutes=duration_minutes,
                ))
                open_checkin = None
                open_checkin_log = None
            else:
                pairs.append(_log_pair_payload(user_tz, checkout_log=log))

    if open_checkin is not None:
        pairs.append(_log_pair_payload(
            user_tz, checkin_log=open_checkin_log
        ))
    return pairs


def _log_pair_payload(
    user_tz,
    *,
    checkin_log=None,
    checkin_ts=None,
    checkin_id=None,
    checkout_log=None,
    duration_minutes=None,
):
    if checkin_log is not None:
        checkin_ts = checkin_log.timestamp
        checkin_id = checkin_log.id
    checkout_ts = checkout_log.timestamp if checkout_log is not None else None
    checkout_id = checkout_log.id if checkout_log is not None else None
    in_meta = _log_audit_meta(checkin_log, user_tz)
    out_meta = _log_audit_meta(checkout_log, user_tz)
    return {
        "id": str(checkin_id) if checkin_id else (str(checkout_id) if checkout_id else None),
        "checkin_id": str(checkin_id) if checkin_id else None,
        "checkout_id": str(checkout_id) if checkout_id else None,
        "checkin_time": to_user_timezone(checkin_ts, user_tz).isoformat() if checkin_ts else None,
        "checkout_time": to_user_timezone(checkout_ts, user_tz).isoformat() if checkout_ts else None,
        "duration_minutes": duration_minutes,
        "is_auto_checkout": bool(checkout_log and checkout_log.is_auto_checkout),
        "auto_checkout_type": (checkout_log.auto_checkout_type if checkout_log else None) or None,
        "auto_checkout_type_label": (
            CheckInLog.AUTO_CHECKOUT_TYPE_LABELS.get(checkout_log.auto_checkout_type)
            if checkout_log and checkout_log.auto_checkout_type
            else None
        ),
        "auto_checkout_reason": (checkout_log.auto_checkout_reason if checkout_log else None) or None,
        "is_regularised": bool(in_meta["is_regularised"] or out_meta["is_regularised"]),
        "edit_reason": out_meta["edit_reason"] or in_meta["edit_reason"],
        "original_timestamp": out_meta["original_timestamp"] or in_meta["original_timestamp"],
        "edited_by_name": out_meta["edited_by_name"] or in_meta["edited_by_name"],
        "edited_on": out_meta["edited_on"] or in_meta["edited_on"],
        "checkin_is_regularised": in_meta["is_regularised"],
        "checkin_edit_reason": in_meta["edit_reason"],
        "checkin_original_timestamp": in_meta["original_timestamp"],
        "checkin_edited_by_name": in_meta["edited_by_name"],
        "checkin_edited_on": in_meta["edited_on"],
        "checkout_is_regularised": out_meta["is_regularised"],
        "checkout_edit_reason": out_meta["edit_reason"],
        "checkout_original_timestamp": out_meta["original_timestamp"],
        "checkout_edited_by_name": out_meta["edited_by_name"],
        "checkout_edited_on": out_meta["edited_on"],
    }

class AttendanceCheckinSerializer(serializers.ModelSerializer):
    status = serializers.ReadOnlyField()

    class Meta:
        model = AttendanceCheckin
        fields = "__all__"
    
    def to_representation(self, instance):
        """Convert UTC datetimes to user timezone before serialization"""
        data = super().to_representation(instance)
        
        # Get user timezone from request context
        request = self.context.get('request')
        if request:
            user_tz = get_user_timezone_from_request(
                request,
                location_id=getattr(instance, "org_location_id", None)
                or request.query_params.get("location")
                or request.query_params.get("location_id"),
            )
            
            # Convert datetime fields to user timezone
            if instance.checkin_time:
                data['checkin_time'] = to_user_timezone(instance.checkin_time, user_tz).isoformat()
            
            if instance.checkout_time:
                data['checkout_time'] = to_user_timezone(instance.checkout_time, user_tz).isoformat()

            if instance.last_checkin_time:
                data['last_checkin_time'] = to_user_timezone(instance.last_checkin_time, user_tz).isoformat()

            if instance.last_checkout_time:
                data['last_checkout_time'] = to_user_timezone(instance.last_checkout_time, user_tz).isoformat()

            def _abs_media_url(file_field):
                if not file_field or not getattr(file_field, "name", None):
                    return None
                try:
                    u = file_field.url
                except Exception:
                    return None
                if request:
                    return request.build_absolute_uri(u)
                return u

            data['checkin_image'] = _abs_media_url(instance.checkin_image)
            data['checkout_image'] = _abs_media_url(instance.checkout_image)
            
            # Convert audit fields if needed
            if instance.created_on:
                data['created_on'] = to_user_timezone(instance.created_on, user_tz).isoformat()
            
            if instance.modified_on:
                data['modified_on'] = to_user_timezone(instance.modified_on, user_tz).isoformat()
        
        return data

        # serializers.py

# class AttendanceCheckinDashboardSerializer(serializers.ModelSerializer):
#     guard_name = serializers.CharField(source="guard.get_full_name", read_only=True)
#     shift_time = serializers.SerializerMethodField()

#     class Meta:
#         model = AttendanceCheckin
#         fields = [
#             "id", "guard_name", "checkin_time", "checkout_time", "status",
#             "remarks", "od_remarks", "org_location", "shift", "assignment", "shift_time"
#         ]

#     def get_shift_time(self, obj):
#         return f"{obj.shift.start_time}–{obj.shift.end_time}"

class AttendanceCheckinDashboardSerializer(serializers.ModelSerializer):
    guard_name = serializers.CharField(source="guard.name", read_only=True)
    shift_name = serializers.CharField(source="shift.name", read_only=True)
    location_name = serializers.CharField(source="org_location.name", read_only=True)
    shift_time = serializers.SerializerMethodField()

    class Meta:
        model = AttendanceCheckin
        fields = [
            "id",
            "guard_name",
            "checkin_time",
            "checkout_time",
            "status",
            "remarks",
            "od_remarks",
            "location_name",
            "shift_name",
            "assignment",
            "shift_time",
        ]

    def get_shift_time(self, obj):
        return f"{obj.shift.start_time}–{obj.shift.end_time}"
    
    def to_representation(self, instance):
        """Convert UTC datetimes to user timezone before serialization"""
        data = super().to_representation(instance)
        
        # Get user timezone from request context
        request = self.context.get('request')
        if request:
            user_tz = get_user_timezone_from_request(
                request,
                location_id=getattr(instance, "org_location_id", None)
                or request.query_params.get("location")
                or request.query_params.get("location_id"),
            )
            
            # Convert datetime fields to user timezone
            if instance.checkin_time:
                data['checkin_time'] = to_user_timezone(instance.checkin_time, user_tz).isoformat()
            
            if instance.checkout_time:
                data['checkout_time'] = to_user_timezone(instance.checkout_time, user_tz).isoformat()
        
        return data


class AttendanceCheckinDashboardV3Serializer(serializers.ModelSerializer):
    guard_name = serializers.CharField(source="guard.name", read_only=True)
    employee_code = serializers.CharField(source="guard.employee_code", read_only=True)
    user_role = serializers.CharField(source="guard.role", read_only=True)
    shift_name = serializers.CharField(source="shift.name", read_only=True)
    location_name = serializers.CharField(source="org_location.name", read_only=True)
    site_name = serializers.CharField(source="site.name", read_only=True)
    shift_time = serializers.SerializerMethodField()
    live_state = serializers.SerializerMethodField()
    log_pairs = serializers.SerializerMethodField()
    shift_date = serializers.DateField(read_only=True)
    checkin_image = serializers.SerializerMethodField()
    checkout_image = serializers.SerializerMethodField()

    class Meta:
        model = AttendanceCheckin
        fields = [
            "id",
            "guard",
            "guard_name",
            "employee_code",
            "user_role",
            "checkin_time",
            "checkout_time",
            "last_checkin_time",
            "last_checkout_time",
            "status",
            "duration_minutes",
            "checkin_count",
            "checkout_count",
            "live_state",
            "log_pairs",
            "pa_status",
            "remarks",
            "od_remarks",
            "location_name",
            "site",
            "site_name",
            "shift_name",
            "assignment",
            "shift_time",
            "shift_date",
            "checkin_image",
            "checkout_image",
        ]

    def get_shift_time(self, obj):
        return f"{obj.shift.start_time}–{obj.shift.end_time}"

    def get_live_state(self, obj):
        # Fallback to first checkin/checkout when denormalized last_* fields are stale.
        checkin_ref = obj.last_checkin_time or obj.checkin_time
        checkout_ref = obj.last_checkout_time or obj.checkout_time
        if checkin_ref and (not checkout_ref or checkin_ref > checkout_ref):
            return "checked_in"
        return "checked_out"

    def _abs_media_url(self, file_field):
        if not file_field or not getattr(file_field, "name", None):
            return None
        try:
            u = file_field.url
        except Exception:
            return None
        request = self.context.get("request")
        if request:
            return request.build_absolute_uri(u)
        return u

    def get_checkin_image(self, obj):
        return self._abs_media_url(obj.checkin_image)

    def get_checkout_image(self, obj):
        return self._abs_media_url(obj.checkout_image)

    def get_log_pairs(self, obj):
        request = self.context.get('request')
        if not request:
            return []
        user_tz = get_user_timezone_from_request(
            request,
            location_id=getattr(obj, "org_location_id", None)
            or request.query_params.get("location")
            or request.query_params.get("location_id"),
        )
        source_dt = obj.checkin_time or obj.created_on
        if not source_dt:
            return []
        shift_day = obj.shift_date or to_user_timezone(source_dt, user_tz).date()
        if obj.shift.end_time <= obj.shift.start_time and obj.shift_date is None:
            local_dt = to_user_timezone(source_dt, user_tz)
            if local_dt.time() < obj.shift.end_time:
                shift_day = shift_day - timedelta(days=1)
        shift_start_local = user_tz.localize(datetime.combine(shift_day, obj.shift.start_time))
        if obj.shift.end_time <= obj.shift.start_time:
            shift_end_local = user_tz.localize(datetime.combine(shift_day + timedelta(days=1), obj.shift.end_time))
        else:
            shift_end_local = user_tz.localize(datetime.combine(shift_day, obj.shift.end_time))
        
        # Use dynamic site setting for grace time (site → org → global)
        grace_minutes = _get_site_setting_int_local(
            key="shift_grace_time",
            location_id=getattr(obj.org_location, "id", None),
            default_value=30,
            site_id=getattr(obj, "site_id", None),
        )

        # Keep small grace so near-boundary events still appear in popup.
        search_start_utc = (shift_start_local - timedelta(minutes=grace_minutes)).astimezone(pytz.UTC)
        search_end_utc = (shift_end_local + timedelta(minutes=grace_minutes)).astimezone(pytz.UTC)

        logs = CheckInLog.objects.filter(
            guard=obj.guard,
            assignment=obj.assignment,
            shift=obj.shift,
            org_location=obj.org_location,
            timestamp__gte=search_start_utc,
            timestamp__lt=search_end_utc,
        ).order_by("timestamp")
        return _build_log_pairs(logs, user_tz)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get('request')
        if request:
            user_tz = get_user_timezone_from_request(
                request,
                location_id=getattr(instance, "org_location_id", None)
                or request.query_params.get("location")
                or request.query_params.get("location_id"),
            )
            if instance.checkin_time:
                data['checkin_time'] = to_user_timezone(instance.checkin_time, user_tz).isoformat()
            if instance.checkout_time:
                data['checkout_time'] = to_user_timezone(instance.checkout_time, user_tz).isoformat()
            if instance.last_checkin_time:
                data['last_checkin_time'] = to_user_timezone(instance.last_checkin_time, user_tz).isoformat()
            if instance.last_checkout_time:
                data['last_checkout_time'] = to_user_timezone(instance.last_checkout_time, user_tz).isoformat()
        return data


class AttendanceCheckinDashboardV4Serializer(serializers.ModelSerializer):
    """
    V4 Serializer optimized for performance:
    Accepts 'prefetched_logs' in context (grouped by guard_id) to avoid N+1 queries.
    """
    guard_name = serializers.CharField(source="guard.name", read_only=True)
    employee_code = serializers.CharField(source="guard.employee_code", read_only=True)
    user_role = serializers.CharField(source="guard.role", read_only=True)
    shift_name = serializers.CharField(source="shift.name", read_only=True)
    location_name = serializers.CharField(source="org_location.name", read_only=True)
    site_name = serializers.CharField(source="site.name", read_only=True)
    vendor_id = serializers.CharField(source="guard.vendor_id", read_only=True, default=None)
    vendor_name = serializers.CharField(source="guard.vendor.name", read_only=True, default="-")
    shift_time = serializers.SerializerMethodField()
    live_state = serializers.SerializerMethodField()
    log_pairs = serializers.SerializerMethodField()
    shift_date = serializers.DateField(read_only=True)
    checkin_image = serializers.SerializerMethodField()
    checkout_image = serializers.SerializerMethodField()
    is_regularised = serializers.SerializerMethodField()
    edited_by_name = serializers.SerializerMethodField()
    created_by_name = serializers.SerializerMethodField()
    modified_by_name = serializers.SerializerMethodField()

    class Meta:
        model = AttendanceCheckin
        fields = [
            "id",
            "guard",
            "guard_name",
            "employee_code",
            "user_role",
            "vendor_id",
            "vendor_name",
            "checkin_time",
            "checkout_time",
            "last_checkin_time",
            "last_checkout_time",
            "status",
            "duration_minutes",
            "checkin_count",
            "checkout_count",
            "live_state",
            "log_pairs",
            "pa_status",
            "remarks",
            "od_remarks",
            "location_name",
            "site",
            "site_name",
            "shift_name",
            "assignment",
            "shift_time",
            "shift_date",
            "checkin_image",
            "checkout_image",
            "is_regularised",
            "edit_reason",
            "edited_by",
            "edited_by_name",
            "edited_on",
            "created_by",
            "created_by_name",
            "modified_by",
            "modified_by_name",
        ]

    def _safe_user_name(self, obj, fk_attr):
        if not getattr(obj, f"{fk_attr}_id", None):
            return None
        user_obj = getattr(obj, fk_attr, None)
        return getattr(user_obj, "name", None) if user_obj else None

    def get_is_regularised(self, obj):
        return bool(
            getattr(obj, "is_regularised", False)
            or getattr(obj, "edited_by_id", None)
            or getattr(obj, "edited_on", None)
        )

    def get_edited_by_name(self, obj):
        return self._safe_user_name(obj, "edited_by")

    def get_created_by_name(self, obj):
        return self._safe_user_name(obj, "created_by")

    def get_modified_by_name(self, obj):
        return self._safe_user_name(obj, "modified_by")

    def get_shift_time(self, obj):
        return f"{obj.shift.start_time}–{obj.shift.end_time}"

    def get_live_state(self, obj):
        checkin_ref = obj.last_checkin_time or obj.checkin_time
        checkout_ref = obj.last_checkout_time or obj.checkout_time
        if checkin_ref and (not checkout_ref or checkin_ref > checkout_ref):
            return "checked_in"
        return "checked_out"

    def _abs_media_url(self, file_field):
        if not file_field or not getattr(file_field, "name", None):
            return None
        try:
            u = file_field.url
        except Exception:
            return None
        request = self.context.get("request")
        if request:
            return request.build_absolute_uri(u)
        return u

    def get_checkin_image(self, obj):
        return self._abs_media_url(obj.checkin_image)

    def get_checkout_image(self, obj):
        return self._abs_media_url(obj.checkout_image)

    def get_log_pairs(self, obj):
        request = self.context.get('request')
        if not request:
            return []
        
        user_tz = get_user_timezone_from_request(
            request,
            location_id=getattr(obj, "org_location_id", None)
            or request.query_params.get("location")
            or request.query_params.get("location_id"),
        )
        source_dt = obj.checkin_time or obj.created_on
        if not source_dt:
            return []
        
        shift_day = obj.shift_date or to_user_timezone(source_dt, user_tz).date()
        if obj.shift.end_time <= obj.shift.start_time and obj.shift_date is None:
            local_dt = to_user_timezone(source_dt, user_tz)
            if local_dt.time() < obj.shift.end_time:
                shift_day = shift_day - timedelta(days=1)
        
        shift_start_local = user_tz.localize(datetime.combine(shift_day, obj.shift.start_time))
        if obj.shift.end_time <= obj.shift.start_time:
            shift_end_local = user_tz.localize(datetime.combine(shift_day + timedelta(days=1), obj.shift.end_time))
        else:
            shift_end_local = user_tz.localize(datetime.combine(shift_day, obj.shift.end_time))
        
        grace_minutes = _get_site_setting_int_local(
            key="shift_grace_time",
            location_id=getattr(obj.org_location, "id", None),
            default_value=30,
            site_id=getattr(obj, "site_id", None),
        )

        search_start_utc = (shift_start_local - timedelta(minutes=grace_minutes)).astimezone(pytz.UTC)
        search_end_utc = (shift_end_local + timedelta(minutes=grace_minutes)).astimezone(pytz.UTC)

        # Optimization: use prefetched_logs from context if available
        prefetched_logs = self.context.get('prefetched_logs')
        if prefetched_logs is not None:
            # logs are grouped by guard_id in the view to reduce linear scanning
            guard_logs = prefetched_logs.get(obj.guard_id, [])
            logs = [
                log for log in guard_logs
                if log.assignment_id == obj.assignment_id and 
                   log.shift_id == obj.shift_id and 
                   log.org_location_id == obj.org_location_id and
                   search_start_utc <= log.timestamp < search_end_utc
            ]
            # Since logs are pre-sorted in the query, they remain sorted here.
        else:
            # Fallback to single query if not provided
            logs = CheckInLog.objects.filter(
                guard=obj.guard,
                assignment=obj.assignment,
                shift=obj.shift,
                org_location=obj.org_location,
                timestamp__gte=search_start_utc,
                timestamp__lt=search_end_utc,
            ).select_related("edited_by").order_by("timestamp")

        return _build_log_pairs(logs, user_tz)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get('request')
        if request:
            user_tz = get_user_timezone_from_request(
                request,
                location_id=getattr(instance, "org_location_id", None)
                or request.query_params.get("location")
                or request.query_params.get("location_id"),
            )
            if instance.checkin_time:
                data['checkin_time'] = to_user_timezone(instance.checkin_time, user_tz).isoformat()
            if instance.checkout_time:
                data['checkout_time'] = to_user_timezone(instance.checkout_time, user_tz).isoformat()
            if instance.last_checkin_time:
                data['last_checkin_time'] = to_user_timezone(instance.last_checkin_time, user_tz).isoformat()
            if instance.last_checkout_time:
                data['last_checkout_time'] = to_user_timezone(instance.last_checkout_time, user_tz).isoformat()
            if getattr(instance, 'edited_on', None):
                data['edited_on'] = to_user_timezone(instance.edited_on, user_tz).isoformat()
        return data


class AttendanceBoundaryEditSerializer(serializers.Serializer):
    attendance_id = serializers.UUIDField(required=True)
    first_checkin_time = serializers.CharField(required=False, allow_blank=False)
    last_checkout_time = serializers.CharField(required=False, allow_blank=False)
    reason = serializers.CharField(required=True, allow_blank=False, trim_whitespace=True)

    def validate(self, attrs):
        if not attrs.get("first_checkin_time") and not attrs.get("last_checkout_time"):
            raise serializers.ValidationError(
                {"non_field_errors": ["Provide first_checkin_time and/or last_checkout_time."]}
            )
        return attrs

class CheckInReportSerializer(serializers.Serializer):
    date = serializers.CharField()
    guard_id = serializers.UUIDField()
    guard_name = serializers.CharField()
    employee_code = serializers.CharField(allow_blank=True, required=False)
    designation = serializers.CharField(allow_blank=True, required=False)
    location_id = serializers.CharField(allow_null=True)
    location_name = serializers.CharField()
    shift_id = serializers.CharField(allow_null=True)
    shift_name = serializers.CharField()
    checkpoint_id = serializers.UUIDField()
    checkpoint_name = serializers.CharField()
    site_name = serializers.CharField(allow_blank=True, required=False)
    expected_time = serializers.DateTimeField(allow_null=True)
    actual_checkin_time = serializers.DateTimeField(allow_null=True)
    status = serializers.CharField()
    delay_minutes = serializers.IntegerField(allow_null=True)
    checkin_id = serializers.UUIDField(allow_null=True, required=False)
    scan_mode = serializers.CharField(required=False, allow_null=True)
    has_checklist = serializers.BooleanField(required=False)
    checklist_template_name = serializers.CharField(allow_null=True, required=False)
    checklist_remarks = serializers.CharField(allow_null=True, required=False)
    checklist_checked_count = serializers.IntegerField(allow_null=True, required=False)
    checklist_total_count = serializers.IntegerField(allow_null=True, required=False)
    checklist_answers = serializers.ListField(child=serializers.DictField(), allow_null=True, required=False)
