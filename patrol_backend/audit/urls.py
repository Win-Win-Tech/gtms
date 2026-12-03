from django.urls import path

from .views import ApiAuditLogDetailView, ApiAuditLogListView

urlpatterns = [
    path("logs/", ApiAuditLogListView.as_view(), name="audit-logs-list"),
    path(
        "logs/<uuid:request_id>/",
        ApiAuditLogDetailView.as_view(),
        name="audit-logs-detail",
    ),
]
