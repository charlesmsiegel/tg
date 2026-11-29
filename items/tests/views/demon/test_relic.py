from django.test import TestCase

from items.models.demon.relic import Relic
from items.tests.views.item_routes import ItemRouteChecks


class DemonRelicRouteTests(ItemRouteChecks, TestCase):
    model = Relic
    line = "demon"
    route = "relic"
    create_fields = {"relic_type": "enhanced", "complexity": 1, "difficulty": 6, "dice_pool": 0}
