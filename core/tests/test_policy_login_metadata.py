from django.test import SimpleTestCase

from core import access_policy
from core.registries import get_registry
from core.route_policy_manifest import POLICIES


class PolicyLoginMetadataTests(SimpleTestCase):
    def test_covers_all_manifest_and_registry_policies(self):
        registry_policies = {
            action.policy
            for app in ("items", "locations")
            for entry in get_registry(app)
            for action in entry.actions.values()
        }
        self.assertEqual(set(access_policy.POLICY_LOGIN), POLICIES.keys() | registry_policies)

    def test_policy_login_labels(self):
        self.assertEqual(
            access_policy.POLICY_LOGIN,
            {
                "ACCOUNT": "yes",
                "ACTION": "yes",
                "CHARGEN_STEP": "yes",
                "GAME": "mixed",
                "LOGIN": "yes",
                "OBJECT_ACTION": "yes",
                "OBJECT_CREATE": "yes",
                "OBJECT_DETAIL": "mixed",
                "OBJECT_LIST": "mixed",
                "OBJECT_ST_WRITE": "yes",
                "OBJECT_WRITE": "yes",
                "PUBLIC_CARD": "no",
                "PUBLIC_INDEX": "mixed",
                "PUBLIC_READ": "no",
                "ROUTER": "mixed",
                "STAFF_WRITE": "yes",
                "WIDGET": "yes",
            },
        )
