from django.test import TestCase

from items.models.changeling.dross import Dross
from items.tests.views.item_routes import ItemRouteChecks


class DrossRouteTests(ItemRouteChecks, TestCase):
    model = Dross
    line = "changeling"
    route = "dross"
    create_fields = {
        "quality": "common",
        "glamour_value": 2,
        "physical_form": "crystal",
        "source": "natural",
    }
