from rest_framework import serializers

from .models import ApiAuditLog, ExecutionDebugLog, UserDevice


class AuditUserBriefSerializer(serializers.Serializer):
    id = serializers.UUIDField(allow_null=True)
    email = serializers.CharField(allow_null=True, allow_blank=True)
    name = serializers.CharField(allow_null=True, allow_blank=True)
    employee_code = serializers.CharField(allow_null=True, allow_blank=True)


class AuditDeviceSummarySerializer(serializers.ModelSerializer):
    class Meta:
        model = UserDevice
        fields = (
            "id",
            "device_id",
            "client_type",
            "platform",
            "os_version",
            "browser_name",
            "browser_version",
            "app_version",
        )


class ExecutionDebugLogSerializer(serializers.ModelSerializer):
    class Meta:
        model = ExecutionDebugLog
        fields = (
            "id",
            "step_order",
            "created_at",
            "log_level",
            "module_name",
            "function_name",
            "message",
            "context_data",
        )


def _user_brief(user):
    if user is None:
        return None
    return {
        "id": getattr(user, "id", None),
        "email": getattr(user, "email", None) or "",
        "name": getattr(user, "name", None) or getattr(user, "get_full_name", lambda: "")() or "",
        "employee_code": getattr(user, "employee_code", None) or "",
    }


def _employee_code(user):
    if user is None:
        return None
    code = getattr(user, "employee_code", None) or ""
    return code or None


def _device_summary(device):
    if device is None:
        return None
    return AuditDeviceSummarySerializer(device).data


class ApiAuditLogListSerializer(serializers.ModelSerializer):
    user = serializers.SerializerMethodField()
    employee_code = serializers.SerializerMethodField()
    device = serializers.SerializerMethodField()

    class Meta:
        model = ApiAuditLog
        fields = (
            "request_id",
            "created_at",
            "http_method",
            "endpoint",
            "status_code",
            "duration_ms",
            "user",
            "employee_code",
            "ip_address",
            "device",
        )

    def get_user(self, obj):
        return _user_brief(obj.user)

    def get_employee_code(self, obj):
        return _employee_code(obj.user)

    def get_device(self, obj):
        return _device_summary(obj.user_device)


class ApiAuditLogDetailSerializer(serializers.ModelSerializer):
    user = serializers.SerializerMethodField()
    employee_code = serializers.SerializerMethodField()
    device = serializers.SerializerMethodField()
    debug_steps = serializers.SerializerMethodField()

    class Meta:
        model = ApiAuditLog
        fields = (
            "request_id",
            "created_at",
            "http_method",
            "endpoint",
            "status_code",
            "duration_ms",
            "user",
            "employee_code",
            "ip_address",
            "device",
            "request_payload",
            "response_payload",
            "debug_steps",
        )

    def get_user(self, obj):
        return _user_brief(obj.user)

    def get_employee_code(self, obj):
        return _employee_code(obj.user)

    def get_device(self, obj):
        return _device_summary(obj.user_device)

    def get_debug_steps(self, obj):
        steps = (
            ExecutionDebugLog.objects.filter(request_id=obj.request_id)
            .order_by("step_order", "created_at")
        )
        return ExecutionDebugLogSerializer(steps, many=True).data
