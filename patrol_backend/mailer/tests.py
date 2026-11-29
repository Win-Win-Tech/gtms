from django.test import SimpleTestCase, override_settings

from mailer.spam import filter_recipients, is_unsafe_outbound_recipient
from mailer.utils import outbound_from_address


class SpamFilterTests(SimpleTestCase):
    def test_blocks_mailchannels_trap(self):
        self.assertTrue(is_unsafe_outbound_recipient("l3@support.com"))

    def test_allows_normal_address(self):
        self.assertFalse(is_unsafe_outbound_recipient("ops@cloudgentechnologies.com"))
        self.assertFalse(is_unsafe_outbound_recipient("buyer@acmeindia.in"))

    def test_filter_dedupes(self):
        got = filter_recipients(
            ["Sales@cloudgentechnologies.com", "sales@cloudgentechnologies.com", "l3@support.com"]
        )
        self.assertEqual(got, ["sales@cloudgentechnologies.com"])


class FromAddressTests(SimpleTestCase):
    @override_settings(
        EMAIL_HOST_USER="sales@cloudgentechnologies.com",
        DEFAULT_FROM_EMAIL="CloudGen <ravit@cloudgentechnologies.com>",
    )
    def test_forces_from_to_match_smtp(self):
        value = outbound_from_address()
        self.assertIn("sales@cloudgentechnologies.com", value)
        self.assertNotIn("ravit@", value)

    @override_settings(
        EMAIL_HOST_USER="ravit@cloudgentechnologies.com",
        DEFAULT_FROM_EMAIL="CloudGen <ravit@cloudgentechnologies.com>",
    )
    def test_allows_ravit_when_smtp_is_ravit(self):
        value = outbound_from_address()
        self.assertIn("ravit@cloudgentechnologies.com", value)
