from django.test import TestCase

from items.models.changeling.treasure import Treasure
from items.tests.views.item_routes import ItemRouteChecks


class TreasureRouteTests(ItemRouteChecks, TestCase):
    model = Treasure
    line = "changeling"
    route = "treasure"
    create_fields = {"rating": 1, "glamour_storage": 0}
