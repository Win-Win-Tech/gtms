from rest_framework import viewsets
from .models import TourLog, MissedCheckpoint, IncidentReport
from .serializers import TourLogSerializer, MissedCheckpointSerializer, IncidentReportSerializer
from .audit_helpers import (
    audit_tourlog_attempt,
    audit_tourlog_failed,
    audit_tourlog_success,
    ids_from_request_data,
)


def _request_actor(request):
    user = getattr(request, "user", None)
    if user is not None and getattr(user, "is_authenticated", False):
        return user
    return None


def _response_id(response):
    try:
        return (response.data or {}).get("id")
    except Exception:
        return None


class TourLogViewSet(viewsets.ModelViewSet):
    queryset = TourLog.objects.all()
    serializer_class = TourLogSerializer

    def get_serializer_context(self):
        """Add request to serializer context for timezone conversion"""
        context = super().get_serializer_context()
        context['request'] = self.request
        return context

    def create(self, request, *args, **kwargs):
        actor = _request_actor(request)
        ids = ids_from_request_data(getattr(request, "data", None))
        audit_tourlog_attempt("tour_log", "create", actor=actor, **ids)
        try:
            response = super().create(request, *args, **kwargs)
        except Exception:
            audit_tourlog_failed("tour_log", "create", actor=actor, **ids)
            raise
        tour_log_id = _response_id(response)
        audit_tourlog_success(
            "tour_log", "create", actor=actor, tour_log_id=tour_log_id, **ids
        )
        return response

    def update(self, request, *args, **kwargs):
        actor = _request_actor(request)
        tour_log_id = kwargs.get("pk")
        ids = ids_from_request_data(getattr(request, "data", None))
        audit_tourlog_attempt(
            "tour_log", "update", actor=actor, tour_log_id=tour_log_id, **ids
        )
        try:
            response = super().update(request, *args, **kwargs)
        except Exception:
            audit_tourlog_failed(
                "tour_log", "update", actor=actor, tour_log_id=tour_log_id, **ids
            )
            raise
        tour_log_id = _response_id(response) or tour_log_id
        audit_tourlog_success(
            "tour_log", "update", actor=actor, tour_log_id=tour_log_id, **ids
        )
        return response


class MissedCheckpointViewSet(viewsets.ModelViewSet):
    queryset = MissedCheckpoint.objects.all()
    serializer_class = MissedCheckpointSerializer
    
    def get_serializer_context(self):
        """Add request to serializer context for timezone conversion"""
        context = super().get_serializer_context()
        context['request'] = self.request
        return context

    def create(self, request, *args, **kwargs):
        actor = _request_actor(request)
        ids = ids_from_request_data(getattr(request, "data", None))
        audit_tourlog_attempt("missed_checkpoint", "create", actor=actor, **ids)
        try:
            response = super().create(request, *args, **kwargs)
        except Exception:
            audit_tourlog_failed("missed_checkpoint", "create", actor=actor, **ids)
            raise
        missed_checkpoint_id = _response_id(response)
        audit_tourlog_success(
            "missed_checkpoint",
            "create",
            actor=actor,
            missed_checkpoint_id=missed_checkpoint_id,
            **ids,
        )
        return response

    def update(self, request, *args, **kwargs):
        actor = _request_actor(request)
        missed_checkpoint_id = kwargs.get("pk")
        ids = ids_from_request_data(getattr(request, "data", None))
        audit_tourlog_attempt(
            "missed_checkpoint",
            "update",
            actor=actor,
            missed_checkpoint_id=missed_checkpoint_id,
            **ids,
        )
        try:
            response = super().update(request, *args, **kwargs)
        except Exception:
            audit_tourlog_failed(
                "missed_checkpoint",
                "update",
                actor=actor,
                missed_checkpoint_id=missed_checkpoint_id,
                **ids,
            )
            raise
        missed_checkpoint_id = _response_id(response) or missed_checkpoint_id
        audit_tourlog_success(
            "missed_checkpoint",
            "update",
            actor=actor,
            missed_checkpoint_id=missed_checkpoint_id,
            **ids,
        )
        return response


class IncidentReportViewSet(viewsets.ModelViewSet):
    queryset = IncidentReport.objects.all()
    serializer_class = IncidentReportSerializer
    
    def get_serializer_context(self):
        """Add request to serializer context for timezone conversion"""
        context = super().get_serializer_context()
        context['request'] = self.request
        return context

    def create(self, request, *args, **kwargs):
        actor = _request_actor(request)
        ids = ids_from_request_data(getattr(request, "data", None))
        audit_tourlog_attempt("incident_report", "create", actor=actor, **ids)
        try:
            response = super().create(request, *args, **kwargs)
        except Exception:
            audit_tourlog_failed("incident_report", "create", actor=actor, **ids)
            raise
        incident_id = _response_id(response)
        audit_tourlog_success(
            "incident_report",
            "create",
            actor=actor,
            incident_id=incident_id,
            **ids,
        )
        return response

    def update(self, request, *args, **kwargs):
        actor = _request_actor(request)
        incident_id = kwargs.get("pk")
        ids = ids_from_request_data(getattr(request, "data", None))
        audit_tourlog_attempt(
            "incident_report",
            "update",
            actor=actor,
            incident_id=incident_id,
            **ids,
        )
        try:
            response = super().update(request, *args, **kwargs)
        except Exception:
            audit_tourlog_failed(
                "incident_report",
                "update",
                actor=actor,
                incident_id=incident_id,
                **ids,
            )
            raise
        incident_id = _response_id(response) or incident_id
        audit_tourlog_success(
            "incident_report",
            "update",
            actor=actor,
            incident_id=incident_id,
            **ids,
        )
        return response
