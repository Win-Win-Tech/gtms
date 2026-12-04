from rest_framework import serializers

from .models import AuthLoginSession


class AuthLoginSessionSerializer(serializers.ModelSerializer):
    duration_seconds = serializers.SerializerMethodField()
    status = serializers.SerializerMethodField()
    user_id = serializers.SerializerMethodField()
    user_device_id = serializers.SerializerMethodField()

    class Meta:
        model = AuthLoginSession
        fields = (
            "id",
            "user_id",
            "employee_code",
            "email",
            "name",
            "role",
            "logged_in_at",
            "logged_out_at",
            "duration_seconds",
            "status",
            "end_reason",
            "client_type",
            "device_id",
            "platform",
            "app_version",
            "ip_address",
            "user_device_id",
            "refresh_jti",
            "created_at",
            "updated_at",
        )

    def get_duration_seconds(self, obj):
        return obj.duration_seconds

    def get_status(self, obj):
        return "open" if obj.is_open else "closed"

    def get_user_id(self, obj):
        return str(obj.user_id) if obj.user_id else None

    def get_user_device_id(self, obj):
        return str(obj.user_device_id) if obj.user_device_id else None
