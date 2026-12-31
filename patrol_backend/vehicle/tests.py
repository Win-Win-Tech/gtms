import os
import tempfile
from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, override_settings
from PIL import Image
from rest_framework import status
from rest_framework.test import APITestCase

from authapp.models import User
from scheduler.models import Location, LocationSite
from vehicle.models import VehicleJob, VehicleJobPhoto
from vehicle.utils import normalize_vehicle_number


def _png_file(name="vehicle.png"):
    buf = BytesIO()
    Image.new("RGB", (8, 8), color=(20, 80, 160)).save(buf, format="PNG")
    return SimpleUploadedFile(name, buf.getvalue(), content_type="image/png")


class NormalizeVehicleNumberTests(SimpleTestCase):
    def test_strip_upper_and_remove_spaces(self):
        self.assertEqual(normalize_vehicle_number("  ka 01 ab 1234 "), "KA01AB1234")
        self.assertEqual(normalize_vehicle_number("ka01ab1234"), "KA01AB1234")
        self.assertEqual(normalize_vehicle_number(""), "")
        self.assertEqual(normalize_vehicle_number(None), "")


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="gtms-vehicle-media-"))
class VehicleJobApiTests(APITestCase):
    def setUp(self):
        self.org = Location.objects.create(name="Vehicle Org", address="Test")
        self.site = LocationSite.objects.create(
            location=self.org,
            name="Service Store",
            latitude=12.9,
            longitude=77.6,
        )
        self.user = User.objects.create_superuser(
            email="vehicle-tests@example.com",
            password="unused-test-password",
            name="Vehicle Tester",
            location=self.org,
        )
        self.client.force_authenticate(user=self.user)

    def test_checkin_requires_photo_and_vehicle_number(self):
        missing_photo = self.client.post(
            "/vehicles/jobs/checkin/",
            {"site_id": str(self.site.id), "vehicle_number": "KA01AB1234"},
            format="multipart",
        )
        self.assertEqual(missing_photo.status_code, status.HTTP_400_BAD_REQUEST)

        missing_number = self.client.post(
            "/vehicles/jobs/checkin/",
            {"site_id": str(self.site.id), "photos": _png_file()},
            format="multipart",
        )
        self.assertEqual(missing_number.status_code, status.HTTP_400_BAD_REQUEST)

    def test_checkin_checkout_and_duplicate_open_job(self):
        first = self.client.post(
            "/vehicles/jobs/checkin/",
            {
                "site_id": str(self.site.id),
                "vehicle_number": " ka 01 ab 1234 ",
                "photos": _png_file("in1.png"),
            },
            format="multipart",
        )
        self.assertEqual(first.status_code, status.HTTP_201_CREATED, first.data)
        self.assertEqual(first.data["vehicle_number"], "KA01AB1234")
        self.assertEqual(first.data["status"], VehicleJob.STATUS_CHECKED_IN)
        job_id = first.data["id"]

        duplicate = self.client.post(
            "/vehicles/jobs/checkin/",
            {
                "site_id": str(self.site.id),
                "vehicle_number": "KA01AB1234",
                "photos": _png_file("in2.png"),
            },
            format="multipart",
        )
        self.assertEqual(duplicate.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("open check-in", str(duplicate.data.get("error", "")).lower())

        missing_checkout_photo = self.client.post(
            f"/vehicles/jobs/{job_id}/checkout/",
            {"checkout_remarks": "done"},
            format="multipart",
        )
        self.assertEqual(missing_checkout_photo.status_code, status.HTTP_400_BAD_REQUEST)

        checkout = self.client.post(
            f"/vehicles/jobs/{job_id}/checkout/",
            {"checkout_remarks": "delivered", "photos": _png_file("out1.png")},
            format="multipart",
        )
        self.assertEqual(checkout.status_code, status.HTTP_200_OK, checkout.data)
        self.assertEqual(checkout.data["status"], VehicleJob.STATUS_CHECKED_OUT)
        self.assertGreaterEqual(checkout.data["checkout_photo_count"], 1)

        detail = self.client.get(f"/vehicles/jobs/{job_id}/")
        self.assertEqual(detail.status_code, status.HTTP_200_OK)
        self.assertTrue(detail.data["checkin_photos"][0]["file_url"])
        self.assertTrue(detail.data["checkout_photos"][0]["file_url"])

        second = self.client.post(
            "/vehicles/jobs/checkin/",
            {
                "site_id": str(self.site.id),
                "vehicle_number": "KA01AB1234",
                "photos": _png_file("in3.png"),
            },
            format="multipart",
        )
        self.assertEqual(second.status_code, status.HTTP_201_CREATED, second.data)

    def test_checkin_keeps_two_photos_with_the_same_original_name(self):
        response = self.client.post(
            "/vehicles/jobs/checkin/",
            {
                "site_id": str(self.site.id),
                "vehicle_number": "DN8C5100",
                "photos": [_png_file("vehicle.png"), _png_file("vehicle.png")],
            },
            format="multipart",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(response.data["checkin_photo_count"], 2)
        names = list(
            VehicleJobPhoto.objects.filter(job_id=response.data["id"]).values_list(
                "image", flat=True
            )
        )
        self.assertEqual(len(names), 2)
        self.assertEqual(len(set(names)), 2)
        for name in names:
            self.assertTrue(name.startswith(f"vehicle_jobs/{response.data['id']}/"))
            self.assertNotEqual(os.path.basename(name), "vehicle.png")
            self.assertTrue(os.path.exists(os.path.join(self._media_root(), name)))
            photo_url = "/media/" + name.replace("\\", "/")
            media = self.client.get(photo_url)
            self.assertEqual(media.status_code, 200, photo_url)
            self.assertTrue(media["Content-Type"].startswith("image/"))

    def _media_root(self):
        from django.conf import settings

        return settings.MEDIA_ROOT

    def test_export_pdf_returns_pdf_response(self):
        response = self.client.get("/vehicles/jobs/export-pdf/?date_filter=all")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertTrue(response.content.startswith(b"%PDF"))
