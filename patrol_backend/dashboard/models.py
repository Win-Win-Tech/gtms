from django.db import models
import uuid
from django.conf import settings
from django.utils import timezone

# Create your models here.
class AttendanceCheckin(models.Model):
    STATUS_CHOICES = [
        ("present", "Present"),
        ("late", "Late"),
        ("absent", "Absent"),
        ("checked_out", "Checked Out"),
    ]
    PA_STATUS_CHOICES = [
        ("P", "Present"),
        ("HP", "Half Day Present"),
        ("OW", "On Work"),
        ("M", "Missed Checkout"),
        ("LD", "Less Duration"),
        ("A", "Absent"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    guard = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="attendance_records"
    )
    assignment = models.ForeignKey(
        "scheduler.Assignment",
        on_delete=models.CASCADE,
        related_name="attendance_records"
    )
    shift = models.ForeignKey(
        "scheduler.Shift",
        on_delete=models.CASCADE,
        related_name="attendance_records"
    )
    org_location = models.ForeignKey(
        "scheduler.Location",
        on_delete=models.CASCADE,
        related_name="attendance_records"
    )
    # Logical shift-start date in business timezone (used for report bucketing).
    shift_date = models.DateField(null=True, blank=True, db_index=True)

    checkin_time = models.DateTimeField(null=True, blank=True)
    checkout_time = models.DateTimeField(null=True, blank=True)

    # V3 summary fields (latest event metadata + computed duration)
    # - checkin_time/checkout_time are kept for backward compatibility
    # - last_checkin_time/last_checkout_time represent the latest events within the shift window
    last_checkin_time = models.DateTimeField(null=True, blank=True)
    last_checkout_time = models.DateTimeField(null=True, blank=True)
    duration_minutes = models.IntegerField(null=True, blank=True)
    checkin_count = models.IntegerField(default=0)
    checkout_count = models.IntegerField(default=0)
    # Working-duration based attendance mark for web P/A/OW view.
    # - computed from CheckInLog pairs inside the shift window
    # - set after checkout (while check-in only, may remain null)
    pa_status = models.CharField(
        max_length=3,
        choices=PA_STATUS_CHOICES,
        null=True,
        blank=True,
        db_index=True,
    )
    site = models.ForeignKey(
        "scheduler.LocationSite",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="attendance_records"
    )

    worked_on_public_holiday = models.BooleanField(default=False, db_index=True)
    public_holiday_name = models.CharField(max_length=255, null=True, blank=True)

    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    radius_m = models.IntegerField(default=50)

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="absent")
    remarks = models.TextField(null=True, blank=True)
    od_remarks = models.TextField(null=True, blank=True)

    # Latest check-in / check-out images for quick UI display (event-level audit remains in CheckInLog.image)
    checkin_image = models.ImageField(upload_to="attendance_checkins/", null=True, blank=True)
    checkout_image = models.ImageField(upload_to="attendance_checkouts/", null=True, blank=True)

    created_on = models.DateTimeField(auto_now_add=True)
    modified_on = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="attendance_checkins_created",
    )
    modified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="attendance_checkins_modified",
    )
    edited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="attendance_edits",
    )
    edited_on = models.DateTimeField(null=True, blank=True, db_index=True)
    edit_reason = models.TextField(null=True, blank=True)
    is_regularised = models.BooleanField(default=False, db_index=True)

    def save(self, *args, **kwargs):
        """Auto update status based on checkin/checkout"""
        if self.checkin_time:
            shift_start = self.shift.start_time
            if self.checkin_time.time() > shift_start:
                self.status = "late"
            else:
                self.status = "present"

        if self.checkout_time:
            self.status = "checked_out"

        # If no checkin at all → absent
        if not self.checkin_time and not self.checkout_time:
            self.status = "absent"

        super().save(*args, **kwargs)

    def _str_(self):
        return f"{self.guard} - {self.shift} [{self.status}]"

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["guard", "assignment", "shift", "org_location", "shift_date"],
                condition=models.Q(shift_date__isnull=False),
                name="uniq_attendance_guard_shift_day",
            ),
        ]
        indexes = [
            models.Index(fields=["guard", "shift_date"], name="att_guard_shiftdate_idx"),
        ]


class ActiveCheckInLogManager(models.Manager):
    """Default manager returning only non-deleted punches so soft-deleted rows never affect totals."""

    def get_queryset(self):
        return super().get_queryset().filter(is_deleted=False)


class CheckInLog(models.Model):
    objects = ActiveCheckInLogManager()
    all_objects = models.Manager()
    guard = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    assignment = models.ForeignKey("scheduler.Assignment", on_delete=models.CASCADE)
    shift = models.ForeignKey("scheduler.Shift", on_delete=models.CASCADE)
    org_location = models.ForeignKey("scheduler.Location", on_delete=models.CASCADE)
    timestamp = models.DateTimeField(auto_now_add=True)
    type = models.CharField(max_length=10, choices=[("checkin", "Check-In"), ("checkout", "Check-Out")])
    latitude = models.DecimalField(max_digits=9, decimal_places=6)
    longitude = models.DecimalField(max_digits=9, decimal_places=6)
    site = models.ForeignKey(
        "scheduler.LocationSite",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="checkin_logs"
    )

    # Optional proof image for each checkin/checkout event
    image = models.ImageField(upload_to="attendance_checkinlog/", null=True, blank=True)

    AUTO_CHECKOUT_TYPE_SHIFT_END = "shift_end"
    AUTO_CHECKOUT_TYPE_BOUNDARY_BREACH = "boundary_breach"
    AUTO_CHECKOUT_TYPE_CHOICES = [
        (AUTO_CHECKOUT_TYPE_SHIFT_END, "Shift end"),
        (AUTO_CHECKOUT_TYPE_BOUNDARY_BREACH, "Boundary breach"),
    ]
    AUTO_CHECKOUT_TYPE_LABELS = {
        AUTO_CHECKOUT_TYPE_SHIFT_END: "Shift end",
        AUTO_CHECKOUT_TYPE_BOUNDARY_BREACH: "Boundary breach",
    }

    # Auto-checkout audit tracking
    is_auto_checkout = models.BooleanField(default=False, db_index=True)
    auto_checkout_reason = models.CharField(max_length=255, null=True, blank=True)
    auto_checkout_type = models.CharField(
        max_length=32,
        choices=AUTO_CHECKOUT_TYPE_CHOICES,
        null=True,
        blank=True,
        db_index=True,
    )

    # Regularisation & soft-delete audit tracking
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="checkin_logs_created",
    )
    modified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="checkin_logs_modified",
    )
    edited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="checkin_logs_edited",
    )
    edited_on = models.DateTimeField(null=True, blank=True)
    edit_reason = models.TextField(null=True, blank=True)
    is_regularised = models.BooleanField(default=False, db_index=True)
    original_timestamp = models.DateTimeField(null=True, blank=True)
    is_deleted = models.BooleanField(default=False, db_index=True)
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="checkin_logs_deleted",
    )
    deleted_on = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.guard} - {self.type} (auto={self.is_auto_checkout}) @ {self.timestamp}"


class AttendanceWeekOff(models.Model):
    """
    Stored week-off marks (W) per user (user_id), location (location_id), and calendar date.
    Used by monthly week-off Excel upload and listing (separate from check-in derived P/A).
    """

    SOURCE_CHOICES = [
        ("excel_upload", "Excel upload"),
        ("api", "API"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="attendance_weekoffs",
    )
    location = models.ForeignKey(
        "scheduler.Location",
        on_delete=models.CASCADE,
        related_name="attendance_weekoffs",
    )
    weekoff_date = models.DateField(db_index=True)
    mark = models.CharField(max_length=3, default="W")
    source = models.CharField(
        max_length=20,
        choices=SOURCE_CHOICES,
        default="excel_upload",
        db_index=True,
    )
    upload_batch_id = models.UUIDField(null=True, blank=True, db_index=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="attendance_weekoffs_created",
    )
    created_on = models.DateTimeField(auto_now_add=True)
    modified_on = models.DateTimeField(auto_now=True)
    modified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="attendance_weekoffs_modified",
    )
    edited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="attendance_weekoffs_edited",
    )
    edited_on = models.DateTimeField(null=True, blank=True)
    edit_reason = models.TextField(null=True, blank=True)
    is_regularised = models.BooleanField(default=False, db_index=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "location", "weekoff_date"],
                name="uniq_attendance_weekoff_user_location_date",
            ),
        ]
        indexes = [
            models.Index(fields=["location", "weekoff_date"]),
            models.Index(fields=["user", "weekoff_date"]),
        ]

    def __str__(self):
        return f"{self.user_id} @ {self.location_id} {self.weekoff_date} [{self.mark}]"


class PublicHoliday(models.Model):
    """Site + optional vendor public holiday. vendor=NULL means the whole site."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org_location = models.ForeignKey(
        "scheduler.Location",
        on_delete=models.CASCADE,
        related_name="public_holidays",
    )
    site = models.ForeignKey(
        "scheduler.LocationSite",
        on_delete=models.CASCADE,
        related_name="public_holidays",
    )
    vendor = models.ForeignKey(
        "scheduler.Vendor",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="public_holidays",
    )
    holiday_date = models.DateField(db_index=True)
    name = models.CharField(max_length=255)

    created_on = models.DateTimeField(auto_now_add=True)
    modified_on = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="public_holidays_created",
    )
    modified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="public_holidays_modified",
    )

    class Meta:
        indexes = [
            models.Index(fields=["site", "holiday_date", "vendor"], name="ph_site_date_vendor_idx"),
            models.Index(fields=["org_location", "holiday_date"], name="ph_org_date_idx"),
        ]

    def __str__(self):
        vendor_bit = f" / {self.vendor_id}" if self.vendor_id else " / all"
        return f"{self.holiday_date} {self.name} @ {self.site_id}{vendor_bit}"


class EditReasonHistory(models.Model):
    """Common chronological history of regularisation & edit reasons across entities."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    entity_type = models.CharField(max_length=32, db_index=True)
    target_id = models.CharField(max_length=64, db_index=True)
    attendance_checkin = models.ForeignKey(
        "dashboard.AttendanceCheckin",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="edit_reason_history",
    )
    assignment_id = models.UUIDField(null=True, blank=True, db_index=True)
    target_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="edit_reason_history_subject",
    )
    org_location = models.ForeignKey(
        "scheduler.Location",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="edit_reason_history",
    )
    site = models.ForeignKey(
        "scheduler.LocationSite",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="edit_reason_history",
    )
    action = models.CharField(max_length=48, db_index=True)
    target_date = models.DateField(null=True, blank=True, db_index=True)
    reason = models.TextField()
    performed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="edit_reason_history_performed",
    )
    performed_on = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        indexes = [
            models.Index(fields=["entity_type", "target_id", "-performed_on"]),
            models.Index(fields=["target_user", "target_date", "-performed_on"]),
            models.Index(fields=["org_location", "-performed_on"]),
        ]

    def __str__(self):
        return f"{self.entity_type}:{self.action} ({self.target_id})"
