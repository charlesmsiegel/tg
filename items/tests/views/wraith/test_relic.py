from django.test import TestCase

from items.models.wraith.relic import WraithRelic
from items.tests.views.item_routes import ItemRouteChecks


class WraithRelicRouteTests(ItemRouteChecks, TestCase):
    model = WraithRelic
    line = "wraith"
    route = "relic"
    create_fields = {"level": 1, "rarity": "common"}
