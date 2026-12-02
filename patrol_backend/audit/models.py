import uuid

from django.conf import settings
from django.db import models


class UserDevice(models.Model):
    CLIENT_MOBILE = "mobile"
    CLIENT_WEB = "web"
    CLIENT_CHOICES = (
        (CLIENT_MOBILE, "Mobile"),
        (CLIENT_WEB, "Web"),
    )

    PLATFORM_ANDROID = "Android"
    PLATFORM_IOS = "iOS"
    PLATFORM_WEB = "Web"
    PLATFORM_CHOICES = (
        (PLATFORM_ANDROID, "Android"),
        (PLATFORM_IOS, "iOS"),
        (PLATFORM_WEB, "Web"),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="audit_devices",
    )
    client_type = models.CharField(max_length=16, choices=CLIENT_CHOICES, blank=True, default="")
    platform = models.CharField(max_length=16, choices=PLATFORM_CHOICES, blank=True, default="")
    os_version = models.CharField(max_length=64, blank=True, default="")
    device_id = models.CharField(max_length=255, db_index=True)
    browser_name = models.CharField(max_length=64, blank=True, default="")
    browser_version = models.CharField(max_length=64, blank=True, default="")
    app_version = models.CharField(max_length=64, blank=True, default="")
    first_seen_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "user_devices"
        indexes = [
            models.Index(fields=["client_type", "platform"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "device_id", "app_version"],
                name="uniq_user_device_app_version",
            ),
        ]

    def __str__(self):
        return f"{self.client_type}/{self.platform} {self.device_id}@{self.app_version}"


class ApiAuditLog(models.Model):
    id = models.BigAutoField(primary_key=True)
    request_id = models.UUIDField(unique=True, db_index=True)
    user_device = models.ForeignKey(
        UserDevice,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="api_logs",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="api_audit_logs",
    )
    endpoint = models.CharField(max_length=512, db_index=True)
    http_method = models.CharField(max_length=16)
    request_payload = models.JSONField(null=True, blank=True)
    response_payload = models.JSONField(null=True, blank=True)
    status_code = models.PositiveSmallIntegerField(null=True, blank=True, db_index=True)
    duration_ms = models.PositiveIntegerField(null=True, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(db_index=True)

    class Meta:
        db_table = "api_audit_logs"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["user", "created_at"]),
            models.Index(fields=["endpoint", "status_code", "created_at"]),
        ]

    def __str__(self):
        return f"{self.http_method} {self.endpoint} [{self.status_code}] {self.request_id}"


class ExecutionDebugLog(models.Model):
    LEVEL_DEBUG = "DEBUG"
    LEVEL_INFO = "INFO"
    LEVEL_WARN = "WARN"
    LEVEL_ERROR = "ERROR"
    LEVEL_CHOICES = (
        (LEVEL_DEBUG, "DEBUG"),
        (LEVEL_INFO, "INFO"),
        (LEVEL_WARN, "WARN"),
        (LEVEL_ERROR, "ERROR"),
    )

    id = models.BigAutoField(primary_key=True)
    request_id = models.UUIDField(db_index=True)
    step_order = models.PositiveIntegerField()
    module_name = models.CharField(max_length=255, blank=True, default="")
    function_name = models.CharField(max_length=255, blank=True, default="")
    log_level = models.CharField(max_length=16, choices=LEVEL_CHOICES, default=LEVEL_INFO)
    message = models.TextField()
    context_data = models.JSONField(null=True, blank=True)
    # Explicit timestamp from audit_print time (not flush time).
    created_at = models.DateTimeField(db_index=True)

    class Meta:
        db_table = "execution_debug_logs"
        ordering = ["request_id", "step_order"]
        indexes = [
            models.Index(fields=["request_id", "step_order"]),
            models.Index(fields=["log_level", "created_at"]),
        ]

    def __str__(self):
        return f"{self.request_id}#{self.step_order} [{self.log_level}] {self.message[:60]}"
