from django.urls import path

from .views import (
    VehicleJobCheckInView,
    VehicleJobCheckOutView,
    VehicleJobDetailView,
    VehicleJobExportPdfView,
    VehicleJobExportView,
    VehicleJobListView,
)

urlpatterns = [
    path("jobs/checkin/", VehicleJobCheckInView.as_view(), name="vehicle-jobs-checkin"),
    path("jobs/export/", VehicleJobExportView.as_view(), name="vehicle-jobs-export"),
    path("jobs/export-pdf/", VehicleJobExportPdfView.as_view(), name="vehicle-jobs-export-pdf"),
    path("jobs/", VehicleJobListView.as_view(), name="vehicle-jobs-list"),
    path("jobs/<uuid:job_id>/checkout/", VehicleJobCheckOutView.as_view(), name="vehicle-jobs-checkout"),
    path("jobs/<uuid:job_id>/", VehicleJobDetailView.as_view(), name="vehicle-jobs-detail"),
]
