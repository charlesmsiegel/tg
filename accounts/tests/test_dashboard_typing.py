from typing import get_type_hints

from django.test import SimpleTestCase

from accounts.dashboard import ProfileDashboard


class DashboardTypingTests(SimpleTestCase):
    def test_profile_parameter_annotation_resolves(self):
        self.assertIn("profile", get_type_hints(ProfileDashboard.__init__))
