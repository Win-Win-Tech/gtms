from django.test import SimpleTestCase

from audit.sanitize import sanitize_mapping, sanitize_value


class SanitizeTests(SimpleTestCase):
    def test_redacts_sensitive_keys(self):
        data = {
            "username": "alice",
            "password": "secret123",
            "access_token": "abc",
            "nested": {"refresh": "xyz", "ok": 1},
        }
        out = sanitize_mapping(data)
        self.assertEqual(out["username"], "alice")
        self.assertEqual(out["password"], "***REDACTED***")
        self.assertEqual(out["access_token"], "***REDACTED***")
        self.assertEqual(out["nested"]["refresh"], "***REDACTED***")
        self.assertEqual(out["nested"]["ok"], 1)

    def test_redacts_long_base64(self):
        blob = ("A" * 200) + "+/==" + ("B" * 100)
        out = sanitize_value(blob)
        self.assertIsInstance(out, dict)
        self.assertEqual(out.get("_redacted"), "base64_or_data_url")

    def test_truncates_long_strings(self):
        out = sanitize_value("x" * 5000, max_str=100)
        self.assertTrue(out.startswith("x" * 100))
        self.assertIn("+4900 chars", out)

    def test_redacts_face_keys(self):
        out = sanitize_mapping({"face_image": "abc", "ok": 1})
        self.assertEqual(out["face_image"], "***REDACTED***")
        self.assertEqual(out["ok"], 1)
