from django.test import TestCase

from items.models.hunter.relic import HunterRelic
from items.tests.views.item_routes import ItemRouteChecks


class HunterRelicRouteTests(ItemRouteChecks, TestCase):
    model = HunterRelic
    line = "hunter"
    route = "relic"
    create_fields = {"power_level": 1, "background_cost": 0}
