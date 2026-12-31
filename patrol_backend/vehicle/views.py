"""Vehicle Management APIs — check-in, list, detail, checkout, export."""

from django.db import transaction
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from authapp.permission_catalog import require_detailed_permission
from authapp.site_access import assert_caller_can_access_site

from .exports import generate_vehicle_jobs_excel, generate_vehicle_jobs_pdf
from .models import VehicleJob, VehicleJobPhoto
from .serializers import VehicleJobSerializer
from .utils import (
    collect_uploaded_photos,
    filtered_jobs,
    normalize_vehicle_number,
    require_site,
)

PAGE = "Vehicle Management"


def _error(exc):
    if isinstance(exc, ValidationError):
        detail = exc.detail
        if isinstance(detail, dict):
            payload = dict(detail)
            first = next(iter(detail.values()), None)
            if isinstance(first, (list, tuple)) and first:
                payload.setdefault("error", str(first[0]))
            elif first:
                payload.setdefault("error", str(first))
            return Response(payload, status=status.HTTP_400_BAD_REQUEST)
        return Response({"error": detail}, status=status.HTTP_400_BAD_REQUEST)
    if isinstance(exc, PermissionDenied):
        return Response({"error": str(exc)}, status=status.HTTP_403_FORBIDDEN)
    if isinstance(exc, ValueError):
        return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    raise exc


def _job_qs():
    return VehicleJob.objects.select_related(
        "location", "site", "checkin_by", "checkout_by"
    ).prefetch_related("photos")


def _assert_job_access(request, job):
    if job.site_id:
        assert_caller_can_access_site(request.user, job.site)
        return
    if getattr(request.user, "is_superuser", False):
        return
    user_loc = getattr(request.user, "location_id", None)
    if not user_loc or str(job.location_id) != str(user_loc):
        raise PermissionDenied("You are not allowed to use this site.")


def _payload(job, request):
    return VehicleJobSerializer(job, context={"request": request}).data


def _save_photos(job, files, stage, user):
    created = []
    for uploaded in files:
        created.append(
            VehicleJobPhoto.objects.create(
                job=job,
                stage=stage,
                image=uploaded,
                uploaded_by=user,
            )
        )
    return created


class VehicleJobCheckInView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    @transaction.atomic
    def post(self, request):
        try:
            require_detailed_permission(request, PAGE, action="checkin")
            site = require_site(request, required=True)
            vehicle_number = normalize_vehicle_number(request.data.get("vehicle_number"))
            if not vehicle_number:
                raise ValidationError({"vehicle_number": ["This field is required."]})

            photos = collect_uploaded_photos(request)
            if not photos:
                raise ValidationError({"photos": ["At least one check-in photo is required."]})

            open_job = (
                VehicleJob.objects.select_for_update()
                .filter(
                    site=site,
                    vehicle_number=vehicle_number,
                    status=VehicleJob.STATUS_CHECKED_IN,
                )
                .first()
            )
            if open_job:
                return Response(
                    {
                        "error": (
                            "This vehicle already has an open check-in at this site. "
                            "Check it out before checking in again."
                        ),
                        "open_job_id": str(open_job.id),
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            job = VehicleJob.objects.create(
                location=site.location,
                site=site,
                vehicle_number=vehicle_number,
                customer_name=(request.data.get("customer_name") or "").strip(),
                phone=(request.data.get("phone") or "").strip(),
                checkin_remarks=(request.data.get("checkin_remarks") or request.data.get("remarks") or "").strip(),
                status=VehicleJob.STATUS_CHECKED_IN,
                checkin_at=timezone.now(),
                checkin_by=request.user,
            )
            _save_photos(job, photos, VehicleJobPhoto.STAGE_CHECKIN, request.user)
            job = _job_qs().get(id=job.id)
            return Response(_payload(job, request), status=status.HTTP_201_CREATED)
        except (ValidationError, PermissionDenied, ValueError) as exc:
            return _error(exc)


class VehicleJobListView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        try:
            require_detailed_permission(request, PAGE, action="view")
            qs = filtered_jobs(request)
            return Response(VehicleJobSerializer(qs, many=True, context={"request": request}).data)
        except (ValidationError, PermissionDenied, ValueError) as exc:
            return _error(exc)


class VehicleJobDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, job_id):
        try:
            require_detailed_permission(request, PAGE, action="view")
            job = _job_qs().filter(id=job_id).first()
            if not job:
                return Response({"error": "Job not found"}, status=status.HTTP_404_NOT_FOUND)
            _assert_job_access(request, job)
            return Response(_payload(job, request))
        except (ValidationError, PermissionDenied, ValueError) as exc:
            return _error(exc)


class VehicleJobCheckOutView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    @transaction.atomic
    def post(self, request, job_id):
        try:
            require_detailed_permission(request, PAGE, action="checkout")
            job = (
                VehicleJob.objects.select_for_update()
                .select_related("site", "location")
                .filter(id=job_id)
                .first()
            )
            if not job:
                return Response({"error": "Job not found"}, status=status.HTTP_404_NOT_FOUND)
            _assert_job_access(request, job)
            if job.status != VehicleJob.STATUS_CHECKED_IN:
                raise ValidationError({"status": "Only a checked-in job can be checked out."})

            photos = collect_uploaded_photos(request)
            if not photos:
                raise ValidationError({"photos": ["At least one checkout photo is required."]})

            job.checkout_remarks = (
                request.data.get("checkout_remarks") or request.data.get("remarks") or ""
            ).strip()
            job.status = VehicleJob.STATUS_CHECKED_OUT
            job.checkout_at = timezone.now()
            job.checkout_by = request.user
            job.save(
                update_fields=[
                    "checkout_remarks",
                    "status",
                    "checkout_at",
                    "checkout_by",
                ]
            )
            _save_photos(job, photos, VehicleJobPhoto.STAGE_CHECKOUT, request.user)
            job = _job_qs().get(id=job.id)
            return Response(_payload(job, request))
        except (ValidationError, PermissionDenied, ValueError) as exc:
            return _error(exc)


class VehicleJobExportView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        try:
            require_detailed_permission(request, PAGE, action="export")
            qs = filtered_jobs(request)
            return generate_vehicle_jobs_excel(qs, request)
        except (ValidationError, PermissionDenied, ValueError) as exc:
            return _error(exc)


class VehicleJobExportPdfView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        try:
            require_detailed_permission(request, PAGE, action="export")
            qs = filtered_jobs(request)
            response = generate_vehicle_jobs_pdf(qs, request)
            if not isinstance(response, HttpResponse):
                raise TypeError("PDF export must return HttpResponse")
            return response
        except (ValidationError, PermissionDenied, ValueError) as exc:
            return _error(exc)
