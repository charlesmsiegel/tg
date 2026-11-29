from django.test import TestCase

from items.models.wraith.artifact import WraithArtifact
from items.tests.views.item_routes import ItemRouteChecks


class WraithArtifactRouteTests(ItemRouteChecks, TestCase):
    model = WraithArtifact
    line = "wraith"
    route = "artifact"
    create_fields = {
        "level": 1,
        "artifact_type": "soulforged",
        "material": "soulsteel",
        "corpus": 0,
        "pathos_cost": 0,
    }
