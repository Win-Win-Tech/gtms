import uuid
import pytz
from django.db import models
from django.utils.timezone import now
from django.contrib.auth.models import AbstractBaseUser, PermissionsMixin, BaseUserManager
from django.conf import settings
from django.db.models.signals import post_save
from django.dispatch import receiver
from scheduler.models import Location  

class Role(models.Model):
    name = models.CharField(max_length=100)
    location = models.ForeignKey(Location, on_delete=models.CASCADE, null=True, blank=True, related_name='roles')
    is_default = models.BooleanField(default=False, help_text="True if this is a system default role (Admin, SO, FO, Guard)")
    is_allow_webapp = models.BooleanField(default=False, help_text="True if this role allows web panel access")
    is_allow_edit = models.BooleanField(
        default=False,
        help_text="If true, users with this role see edit/delete actions in the web panel",
    )
    is_allow_create = models.BooleanField(
        default=False,
        help_text="If true, users with this role see create/add actions in the web panel",
    )
    pages = models.JSONField(default=list, blank=True, help_text="List of menu strings (e.g., ['Dashboard', 'Users'])")
    page_access = models.JSONField(
        default=dict,
        blank=True,
        help_text="Optional page, tab, and action permission map. Empty {} means legacy mode.",
    )

    class Meta:
        unique_together = ('name', 'location')

    def __str__(self):
        return f"{self.name} - {self.location.name if self.location else 'Global'}"

    def save(self, *args, **kwargs):
        if self.name:
            self.name = self.name.lower().strip()
        super().save(*args, **kwargs)


class UserManager(BaseUserManager):
    def create_user(self, email, password=None, **extra_fields):
       
        email = self.normalize_email(email)
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault('role', 'admin')
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        return self.create_user(email, password, **extra_fields)


class User(AbstractBaseUser, PermissionsMixin):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    aadhar_no = models.CharField(max_length=20, blank=True, null=True, unique=True)
    email = models.EmailField(max_length=255, unique=True, null=True)
    name = models.CharField(max_length=255, blank=True)
    phone_no = models.CharField(max_length=20, blank=True, null=True, unique=True)
    
    # Role is sent from the frontend, dynamically driven by the Role table
    role = models.CharField(max_length=32, default='guard')
    
    location = models.ForeignKey(
        Location,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="users"
    )
    vendor = models.ForeignKey(
        'scheduler.Vendor',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="users"
    )
    employee_code = models.CharField(max_length=64, null=True, blank=True)
    face_photo = models.ImageField(
        upload_to="user_faces/",
        null=True,
        blank=True,
        help_text="Reference photo for face attendance (enrollment)",
    )
    face_encoding = models.BinaryField(
        null=True,
        blank=True,
        help_text="128-d face_recognition encoding (float64 bytes); computed from face_photo",
    )
    timezone = models.CharField(
        max_length=50,
        default='Asia/Kolkata',
        help_text="User's timezone (e.g., 'Asia/Kolkata', 'America/New_York')"
    )
    all_org_sites = models.BooleanField(
        default=False,
        help_text="If true, user can access every site in their organisation (no UserSite rows needed).",
    )
    is_consent_submitted = models.BooleanField(
        default=False,
        help_text="True if user submitted mobile app location and camera consent form",
    )
    consent_submitted_on = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Timestamp when user submitted consent form",
    )
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)

    # Audit fields
    created_on = models.DateTimeField(auto_now_add=True)
    modified_on = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        'self',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='user_created'
    )
    modified_by = models.ForeignKey(
        'self',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='user_modified'
    )
    edited_by = models.ForeignKey(
        'self',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='user_edits'
    )
    edited_on = models.DateTimeField(null=True, blank=True)
    edit_reason = models.TextField(null=True, blank=True)

    # Soft delete fields
    is_deleted = models.BooleanField(default=False)
    deleted_on = models.DateTimeField(null=True, blank=True)
    deleted_by = models.ForeignKey(
        'self',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='user_deleted'
    )

    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = []

    objects = UserManager()

    @classmethod
    def get_by_roles(cls, role_names):
        # role_names should be a list of lowercase strings
        lower_roles = [r.lower().strip() for r in role_names]
        return cls.objects.filter(role__in=lower_roles, is_deleted=False)

    def delete(self, user=None, using=None, keep_parents=False):
        """Override delete method for soft delete"""
        self.is_deleted = True
        self.deleted_on = now()
        if user:
            self.deleted_by = user
        self.save()

    def save(self, *args, **kwargs):
        """Override save to sync timezone for location users when admin timezone changes"""
        if self.role:
            self.role = self.role.lower().strip()
            
        is_update = self.pk is not None
        old_timezone = None
        location_to_sync = None
        
        is_admin = self.role and self.role.lower() == 'admin'
        
        if is_update and is_admin:
            try:
                old_instance = User.objects.get(pk=self.pk)
                old_timezone = old_instance.timezone
                location_to_sync = old_instance.location
            except User.DoesNotExist:
                pass
        
        super().save(*args, **kwargs)
        
        # If admin's timezone changed, update all users in same location
        if is_update and is_admin and location_to_sync:
            if old_timezone != self.timezone and self.timezone:
                # Update all non-admin users in this location
                User.objects.filter(
                    location=location_to_sync,
                    role__in=['guard', 'so', 'fo'],
                    is_deleted=False
                ).exclude(id=self.id).update(timezone=self.timezone)

    def __str__(self):
        role_name = self.role if self.role else "No Role"
        return f"{self.email} ({role_name})"

    class Meta:
        unique_together = ('location', 'employee_code')
        indexes = [
            models.Index(fields=['is_deleted']),
        ]


class UserSite(models.Model):
    """Which sites this user may access (when all_org_sites is false)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="user_sites",
    )
    site = models.ForeignKey(
        "scheduler.LocationSite",
        on_delete=models.CASCADE,
        related_name="user_sites",
    )
    created_on = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("user", "site")
        indexes = [
            models.Index(fields=["user", "site"]),
        ]

    def __str__(self):
        return f"{self.user_id} → {self.site_id}"


@receiver(post_save, sender=Role)
def propagate_new_global_role(sender, instance, created, **kwargs):
    """When a global role template is created, copy it to all existing locations."""
    if created and instance.location is None:
        # SUPPORT is global-only (no org/site); do not copy into organisations.
        if (instance.name or "").strip().lower() == "support":
            return
        for loc in Location.objects.filter(is_deleted=False):
            local_role, _ = Role.objects.get_or_create(
                name=instance.name,
                location=loc,
                defaults={
                    'is_default': instance.is_default,
                    'is_allow_webapp': instance.is_allow_webapp,
                    'is_allow_edit': instance.is_allow_edit,
                    'is_allow_create': instance.is_allow_create,
                    'pages': instance.pages,
                    'page_access': instance.page_access or {},
                }
            )
            copy_role_report_column_configs(instance, local_role)


class RoleReportColumnConfig(models.Model):
    """Per-role report column visibility configuration (separate from Role.page_access)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    role = models.ForeignKey(
        Role,
        on_delete=models.CASCADE,
        related_name="report_column_configs",
    )
    report_key = models.CharField(max_length=64, default="attendance_report", db_index=True)
    enabled = models.BooleanField(default=False)
    columns = models.JSONField(default=dict, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="report_column_configs_created",
    )
    modified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="report_column_configs_modified",
    )
    created_on = models.DateTimeField(auto_now_add=True)
    modified_on = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("role", "report_key")
        indexes = [
            models.Index(fields=["report_key", "enabled"]),
        ]

    def __str__(self):
        state = "enabled" if self.enabled else "disabled"
        return f"{self.role} - {self.report_key} ({state})"


def copy_role_report_column_configs(source_role, target_role, *, actor=None):
    """Idempotently copy RoleReportColumnConfig rows from source_role to target_role."""
    if not source_role or not target_role or source_role.pk == target_role.pk:
        return
    for cfg in RoleReportColumnConfig.objects.filter(role=source_role):
        RoleReportColumnConfig.objects.get_or_create(
            role=target_role,
            report_key=cfg.report_key,
            defaults={
                "enabled": bool(cfg.enabled),
                "columns": dict(cfg.columns or {}),
                "created_by": actor,
                "modified_by": actor,
            },
        )


class AuthLoginSession(models.Model):
    """
    Optional login/logout session ledger (Option B).

    Rows are written only when AUTH_SESSION_LOGGING_ENABLED is True.
    Never stores raw access/refresh tokens — only refresh_jti for pairing.
    No request_id (that belongs to Approach-1 ApiAuditLog only).
    """

    END_MANUAL_LOGOUT = "manual_logout"
    END_TOKEN_EXPIRE = "token_expire"
    END_CLIENT_TEARDOWN = "client_teardown"
    END_SUPERSEDED = "superseded"
    END_EXPIRED_UNCLOSED = "expired_unclosed"
    END_UNKNOWN = "unknown"
    END_REASON_CHOICES = (
        (END_MANUAL_LOGOUT, "Manual logout"),
        (END_TOKEN_EXPIRE, "Token expire"),
        (END_CLIENT_TEARDOWN, "Client teardown"),
        (END_SUPERSEDED, "Superseded"),
        (END_EXPIRED_UNCLOSED, "Expired unclosed"),
        (END_UNKNOWN, "Unknown"),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="auth_login_sessions",
    )
    # Snapshots at login time (survive user edits / soft-delete)
    employee_code = models.CharField(max_length=64, blank=True, default="")
    email = models.CharField(max_length=255, blank=True, default="")
    name = models.CharField(max_length=255, blank=True, default="")
    role = models.CharField(max_length=32, blank=True, default="")

    logged_in_at = models.DateTimeField()
    logged_out_at = models.DateTimeField(null=True, blank=True)
    end_reason = models.CharField(
        max_length=32,
        choices=END_REASON_CHOICES,
        blank=True,
        default="",
    )

    client_type = models.CharField(max_length=16, blank=True, default="")
    device_id = models.CharField(max_length=255, blank=True, default="")
    platform = models.CharField(max_length=32, blank=True, default="")
    app_version = models.CharField(max_length=64, blank=True, default="")
    ip_address = models.GenericIPAddressField(null=True, blank=True)

    user_device = models.ForeignKey(
        "audit.UserDevice",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="auth_login_sessions",
    )
    # Pair logout / blacklist to this session — never store raw tokens.
    refresh_jti = models.CharField(max_length=64, blank=True, default="", db_index=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "auth_sessions"
        ordering = ["-logged_in_at"]
        indexes = [
            models.Index(fields=["user", "logged_in_at"], name="auth_sess_user_login_idx"),
            models.Index(
                fields=["employee_code", "logged_in_at"],
                name="auth_sess_emp_login_idx",
            ),
            # Open-session lookups: same user+device still open (logged_out_at IS NULL)
            models.Index(
                fields=["user", "device_id", "logged_out_at"],
                name="auth_sess_open_lookup_idx",
            ),
        ]

    def __str__(self):
        state = "open" if self.logged_out_at is None else "closed"
        return f"{self.email or self.user_id} [{state}] {self.logged_in_at}"

    @property
    def is_open(self):
        return self.logged_out_at is None

    @property
    def duration_seconds(self):
        if self.logged_out_at is None or self.logged_in_at is None:
            return None
        return max(0, int((self.logged_out_at - self.logged_in_at).total_seconds()))
