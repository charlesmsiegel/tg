from django.test import TestCase

from items.models.werewolf.fetish import Fetish
from items.tests.views.item_routes import ItemRouteChecks


class FetishRouteTests(ItemRouteChecks, TestCase):
    model = Fetish
    line = "werewolf"
    route = "fetish"
    create_fields = {"rank": 1, "background_cost": 0, "quintessence_max": 0, "gnosis": 1}
