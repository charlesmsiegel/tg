from django.test import TestCase

from items.models.hunter.gear import HunterGear
from items.tests.views.item_routes import ItemRouteChecks


class HunterGearRouteTests(ItemRouteChecks, TestCase):
    model = HunterGear
    line = "hunter"
    route = "gear"
    create_fields = {"gear_type": "weapon", "availability": 1, "legality": "legal"}
