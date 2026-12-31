"""
URL configuration for patrol_backend project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.urls import path, include, re_path
from django.conf import settings
from django.conf.urls.static import static
from django.views.static import serve


def serve_uploaded_media(request, path):
    """Serve MEDIA_ROOT using the current setting, including test overrides."""
    return serve(request, path, document_root=settings.MEDIA_ROOT)

urlpatterns = [
    path('', include('authapp.urls')),
    path('scheduler/', include('scheduler.urls')),
    path('checkin/', include('checkin.urls')),
    path('tourlog/', include('tourlog.urls')),
    path('dashboard/', include('dashboard.urls')),
    path('payslip/', include('payslip.urls')),
    path('incident/', include('incident.urls')),
    path('rollcall/', include('rollcall.urls')),
    path('visitors/', include('visitor.urls')),
    path('vehicles/', include('vehicle.urls')),
    path('notifications/', include('notifications.urls')),
    path('livetracking/', include('livetracking.urls')),
    path('reports/', include('reports.urls')),
    path('support/', include('support.urls')),
    path('audit/', include('audit.urls')),
]
# static() is a no-op when DEBUG is False. Local Daphne/runserver uses DEBUG=False,
# so uploaded visitor and vehicle images requested at /media/ would 404 without this.
urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
if (
    not settings.DEBUG
    and settings.MEDIA_URL
    and settings.MEDIA_ROOT
    and "://" not in str(settings.MEDIA_URL)
):
    media_prefix = str(settings.MEDIA_URL).lstrip("/")
    if media_prefix and not media_prefix.endswith("/"):
        media_prefix += "/"
    urlpatterns += [
        re_path(
            rf"^{media_prefix}(?P<path>.*)$",
            serve_uploaded_media,
        )
    ]

