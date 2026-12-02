from django.contrib import admin

from .models import ApiAuditLog, ExecutionDebugLog, UserDevice


class ReadOnlyAdminMixin:
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        # Tamper-evident: no deletes via admin for normal ops.
        return False


@admin.register(UserDevice)
class UserDeviceAdmin(ReadOnlyAdminMixin, admin.ModelAdmin):
    list_display = (
        "id",
        "user",
        "client_type",
        "platform",
        "device_id",
        "app_version",
        "last_seen_at",
    )
    list_filter = ("client_type", "platform")
    search_fields = ("device_id", "app_version", "user__email", "user__id")
    readonly_fields = [f.name for f in UserDevice._meta.fields]


@admin.register(ApiAuditLog)
class ApiAuditLogAdmin(ReadOnlyAdminMixin, admin.ModelAdmin):
    list_display = (
        "id",
        "request_id",
        "http_method",
        "endpoint",
        "status_code",
        "duration_ms",
        "user",
        "created_at",
    )
    list_filter = ("http_method", "status_code")
    search_fields = ("request_id", "endpoint", "user__email", "ip_address")
    readonly_fields = [f.name for f in ApiAuditLog._meta.fields]
    date_hierarchy = "created_at"


@admin.register(ExecutionDebugLog)
class ExecutionDebugLogAdmin(ReadOnlyAdminMixin, admin.ModelAdmin):
    list_display = (
        "id",
        "request_id",
        "step_order",
        "log_level",
        "module_name",
        "function_name",
        "created_at",
    )
    list_filter = ("log_level",)
    search_fields = ("request_id", "message", "module_name", "function_name")
    readonly_fields = [f.name for f in ExecutionDebugLog._meta.fields]
    date_hierarchy = "created_at"
