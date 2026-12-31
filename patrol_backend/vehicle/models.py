import os
import uuid

from django.conf import settings
from django.db import models

_VEHICLE_PHOTO_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}


def vehicle_job_photo_upload_to(instance, filename):
    """Store each photo under a unique name so two uploads of vehicle.jpeg cannot collide."""
    ext = os.path.splitext(filename or "")[1].lower()
    if ext not in _VEHICLE_PHOTO_EXTENSIONS:
        ext = ".jpg"
    job_id = instance.job_id or "unassigned"
    return f"vehicle_jobs/{job_id}/{uuid.uuid4().hex}{ext}"


class VehicleJob(models.Model):
    STATUS_CHECKED_IN = "checked_in"
    STATUS_CHECKED_OUT = "checked_out"
    STATUS_CHOICES = (
        (STATUS_CHECKED_IN, "Checked In"),
        (STATUS_CHECKED_OUT, "Checked Out"),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    location = models.ForeignKey(
        "scheduler.Location",
        on_delete=models.CASCADE,
        related_name="vehicle_jobs",
    )
    site = models.ForeignKey(
        "scheduler.LocationSite",
        on_delete=models.CASCADE,
        related_name="vehicle_jobs",
    )
    vehicle_number = models.CharField(max_length=64, db_index=True)
    customer_name = models.CharField(max_length=255, blank=True, default="")
    phone = models.CharField(max_length=32, blank=True, default="")
    checkin_remarks = models.TextField(blank=True, default="")
    checkout_remarks = models.TextField(blank=True, default="")
    status = models.CharField(
        max_length=16,
        choices=STATUS_CHOICES,
        default=STATUS_CHECKED_IN,
        db_index=True,
    )
    checkin_at = models.DateTimeField()
    checkin_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="vehicle_jobs_checked_in",
    )
    checkout_at = models.DateTimeField(null=True, blank=True)
    checkout_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="vehicle_jobs_checked_out",
    )

    class Meta:
        ordering = ["-checkin_at"]
        indexes = [
            models.Index(fields=["site", "vehicle_number", "status"]),
            models.Index(fields=["location", "checkin_at"]),
            models.Index(fields=["site", "checkin_at"]),
            models.Index(fields=["status", "checkin_at"]),
        ]

    def __str__(self):
        return f"{self.vehicle_number} ({self.status})"


class VehicleJobPhoto(models.Model):
    STAGE_CHECKIN = "checkin"
    STAGE_CHECKOUT = "checkout"
    STAGE_CHOICES = (
        (STAGE_CHECKIN, "Check-in"),
        (STAGE_CHECKOUT, "Check-out"),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    job = models.ForeignKey(
        VehicleJob,
        on_delete=models.CASCADE,
        related_name="photos",
    )
    stage = models.CharField(max_length=16, choices=STAGE_CHOICES)
    image = models.ImageField(upload_to=vehicle_job_photo_upload_to)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="vehicle_job_photos_uploaded",
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["uploaded_at"]
        indexes = [
            models.Index(fields=["job", "stage"]),
        ]

    def __str__(self):
        return f"{self.stage} photo for {self.job_id}"
