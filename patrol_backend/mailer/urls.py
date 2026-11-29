from django.urls import path

from .views import MailHealthView

urlpatterns = [
    path("health/", MailHealthView.as_view(), name="mail-health"),
]
