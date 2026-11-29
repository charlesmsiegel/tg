from django.test import TestCase

from items.models.werewolf.talen import Talen
from items.tests.views.item_routes import ItemRouteChecks


class TalenRouteTests(ItemRouteChecks, TestCase):
    model = Talen
    line = "werewolf"
    route = "talen"
    create_fields = {"rank": 1, "background_cost": 0, "quintessence_max": 0, "gnosis": 1}
