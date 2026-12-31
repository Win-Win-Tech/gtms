"""One-off verification of Visitor v5 PDF/Excel exports. Do not commit."""
import os
import sys

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "patrol_backend.settings")

import django

django.setup()

from django.conf import settings

allowed = list(settings.ALLOWED_HOSTS or [])
for host in ("testserver", "localhost", "127.0.0.1"):
    if host not in allowed and "*" not in allowed:
        allowed.append(host)
settings.ALLOWED_HOSTS = allowed

from django.contrib.auth import get_user_model
from rest_framework.test import APIClient, APIRequestFactory, force_authenticate

from visitor.exports import generate_visitor_excel, generate_visitor_pdf
from visitor.models import VisitorEntry
from visitor.site_filter import apply_visitor_site_filter
from visitor.vehicle_movement_report import (
    generate_vehicle_movement_excel,
    generate_vehicle_movement_pdf,
)
from visitor.vehicle_overstay_report import (
    generate_vehicle_overstay_excel,
    generate_vehicle_overstay_pdf,
)
from visitor.views import _filtered_entries, _vehicle_movement_report_from_request, _vehicle_overstay_report_from_request
from visitor.views_v5 import (
    VisitorEntryExportPdfViewV5,
    VisitorEntryExportViewV5,
    VehicleMovementReportExportPdfViewV5,
    VehicleMovementReportExportViewV5,
    VehicleOverstayReportExportPdfViewV5,
    VehicleOverstayReportExportViewV5,
    _vehicle_movement_report_from_request_v5,
    _vehicle_overstay_report_from_request_v5,
)

User = get_user_model()


def pick_user():
    qs = User.objects.filter(is_active=True)
    for user in qs.filter(is_superuser=True).order_by("id")[:20]:
        return user
    for user in qs.order_by("id"):
        role = (getattr(user, "role", None) or "").strip().lower()
        if role in ("superadmin", "super_admin", "subsuperadmin", "sub_super_admin"):
            return user
    return qs.order_by("id").first()


def pick_location_id(user):
    loc = getattr(user, "location_id", None)
    if loc:
        return str(loc)
    entry = VisitorEntry.objects.exclude(location_id=None).order_by("-id").first()
    if entry and entry.location_id:
        return str(entry.location_id)
    return None


def body_bytes(response):
    if hasattr(response, "content"):
        return response.content or b""
    return b""


def summarize(label, response):
    data = body_bytes(response)
    ctype = ""
    if hasattr(response, "headers"):
        ctype = response.headers.get("Content-Type") or response.get("Content-Type") or ""
    elif hasattr(response, "get"):
        ctype = response.get("Content-Type") or ""
    starts_pdf = data[:4] == b"%PDF"
    starts_xlsx = data[:2] == b"PK"
    snippet = data[:80]
    is_json = snippet[:1] in (b"{", b"[")
    print(
        f"{label}: status={getattr(response, 'status_code', None)} "
        f"content_type={ctype!r} bytes={len(data)} starts_pdf={starts_pdf} "
        f"starts_xlsx={starts_xlsx} looks_json={is_json}"
    )
    if getattr(response, "status_code", None) != 200 or (label.endswith("pdf") and not starts_pdf):
        try:
            text = data[:300].decode("utf-8", errors="replace")
            print(f"  body_preview={text!r}")
        except Exception:
            pass
    return {
        "status": getattr(response, "status_code", None),
        "content_type": ctype,
        "starts_pdf": starts_pdf,
        "starts_xlsx": starts_xlsx,
        "bytes": len(data),
    }


def call_view(view_cls, user, path, params):
    factory = APIRequestFactory()
    request = factory.get(path, params, HTTP_HOST="localhost")
    force_authenticate(request, user=user)
    return view_cls.as_view()(request)


def main():
    user = pick_user()
    if not user:
        print("NO_USER")
        sys.exit(2)
    location_id = pick_location_id(user)
    print(f"auth_user_id={user.id} role={getattr(user, 'role', None)!r} superuser={bool(user.is_superuser)}")
    print(f"location_id_present={bool(location_id)} visitor_entries={VisitorEntry.objects.count()}")

    list_params = {"date_filter": "today"}
    if location_id:
        list_params["location_id"] = location_id
    report_params = {"date_filter": "today"}
    if location_id:
        report_params["location_id"] = location_id

    client = APIClient()
    client.defaults["HTTP_HOST"] = "localhost"
    client.force_authenticate(user=user)

    results = {}
    results["visitors_pdf_client"] = summarize(
        "visitors_pdf_client",
        client.get("/visitors/v5/entries/export-pdf/", list_params),
    )
    results["visitors_pdf_view"] = summarize(
        "visitors_pdf_view",
        call_view(
            VisitorEntryExportPdfViewV5,
            user,
            "/visitors/v5/entries/export-pdf/",
            list_params,
        ),
    )
    results["movement_pdf_client"] = summarize(
        "movement_pdf_client",
        client.get("/visitors/v5/reports/vehicle-movement/export-pdf/", report_params),
    )
    results["movement_pdf_view"] = summarize(
        "movement_pdf_view",
        call_view(
            VehicleMovementReportExportPdfViewV5,
            user,
            "/visitors/v5/reports/vehicle-movement/export-pdf/",
            report_params,
        ),
    )
    results["overstay_pdf_client"] = summarize(
        "overstay_pdf_client",
        client.get("/visitors/v5/reports/vehicle-overstay/export-pdf/", report_params),
    )
    results["overstay_pdf_view"] = summarize(
        "overstay_pdf_view",
        call_view(
            VehicleOverstayReportExportPdfViewV5,
            user,
            "/visitors/v5/reports/vehicle-overstay/export-pdf/",
            report_params,
        ),
    )
    results["visitors_excel"] = summarize(
        "visitors_excel",
        client.get("/visitors/v5/entries/export/", list_params),
    )
    results["movement_excel"] = summarize(
        "movement_excel",
        client.get("/visitors/v5/reports/vehicle-movement/export/", report_params),
    )
    results["overstay_excel"] = summarize(
        "overstay_excel",
        client.get("/visitors/v5/reports/vehicle-overstay/export/", report_params),
    )

    factory = APIRequestFactory()
    helper_req = factory.get("/visitors/v5/entries/export-pdf/", list_params, HTTP_HOST="localhost")
    force_authenticate(helper_req, user=user)
    helper_req.user = user
    helper_req.query_params = helper_req.GET

    qs, err = _filtered_entries(helper_req, entry_contact=True)
    if err:
        print(f"helper_visitors_filter_error status={err.status_code}")
    else:
        qs = apply_visitor_site_filter(qs, helper_req)
        content, filename = generate_visitor_pdf(qs, helper_req, include_site=True, entry_contact=True)
        print(
            f"helper_visitors_pdf: bytes={len(content)} starts_pdf={content[:4] == b'%PDF'} filename_ok={bool(filename)}"
        )
        excel_resp = generate_visitor_excel(qs, helper_req, include_site=True, entry_contact=True)
        excel_bytes = body_bytes(excel_resp)
        print(
            f"helper_visitors_excel: status={getattr(excel_resp, 'status_code', None)} "
            f"bytes={len(excel_bytes)} starts_xlsx={excel_bytes[:2] == b'PK'}"
        )

    move_req = factory.get("/visitors/v5/reports/vehicle-movement/export-pdf/", report_params, HTTP_HOST="localhost")
    force_authenticate(move_req, user=user)
    move_req.user = user
    move_req.query_params = move_req.GET
    move_data, move_err = _vehicle_movement_report_from_request_v5(move_req)
    if move_err:
        print(f"helper_movement_error status={move_err.status_code}")
    else:
        content, filename = generate_vehicle_movement_pdf(move_data, request=move_req)
        print(
            f"helper_movement_pdf: bytes={len(content)} starts_pdf={content[:4] == b'%PDF'} filename_ok={bool(filename)}"
        )
        excel_resp = generate_vehicle_movement_excel(move_data)
        excel_bytes = body_bytes(excel_resp)
        print(
            f"helper_movement_excel: status={getattr(excel_resp, 'status_code', None)} "
            f"bytes={len(excel_bytes)} starts_xlsx={excel_bytes[:2] == b'PK'}"
        )

    over_req = factory.get("/visitors/v5/reports/vehicle-overstay/export-pdf/", report_params, HTTP_HOST="localhost")
    force_authenticate(over_req, user=user)
    over_req.user = user
    over_req.query_params = over_req.GET
    over_data, over_err = _vehicle_overstay_report_from_request_v5(over_req)
    if over_err:
        print(f"helper_overstay_error status={over_err.status_code}")
    else:
        content, filename = generate_vehicle_overstay_pdf(over_data, over_req)
        print(
            f"helper_overstay_pdf: bytes={len(content)} starts_pdf={content[:4] == b'%PDF'} filename_ok={bool(filename)}"
        )
        excel_resp = generate_vehicle_overstay_excel(over_data)
        excel_bytes = body_bytes(excel_resp)
        print(
            f"helper_overstay_excel: status={getattr(excel_resp, 'status_code', None)} "
            f"bytes={len(excel_bytes)} starts_xlsx={excel_bytes[:2] == b'PK'}"
        )

    ok_pdf = all(
        results[k]["status"] == 200 and results[k]["starts_pdf"]
        for k in (
            "visitors_pdf_client",
            "visitors_pdf_view",
            "movement_pdf_client",
            "movement_pdf_view",
            "overstay_pdf_client",
            "overstay_pdf_view",
        )
    )
    print(f"ALL_PDF_OK={ok_pdf}")
    sys.exit(0 if ok_pdf else 1)


if __name__ == "__main__":
    main()
