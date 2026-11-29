from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils.html import escape

from items.models.mummy.vessel import Vessel


class VesselUpdateTests(TestCase):
    def test_lowering_rank_cannot_discard_stored_ba(self):
        self.client.force_login(get_user_model().objects.create_user("vessel_staff", is_staff=True))
        vessel = Vessel.objects.create(name="Canopic jar", rank=3, current_ba=20)
        row = Vessel.objects.filter(pk=vessel.pk)
        before = row.values().get()

        response = self.client.post(
            vessel.get_update_url(),
            {
                "name": "Smaller jar",
                "rank": 1,
                "current_ba": 20,
                "vessel_type": vessel.vessel_type,
                "transfer_rate": vessel.transfer_rate,
                "efficiency": vessel.efficiency,
            },
        )

        self.assertEqual(response.status_code, 200)
        errors = response.context["form"].errors
        self.assertIn("current_ba", errors)
        self.assertContains(response, f'<li>{escape(errors["current_ba"][0])}</li>', html=True)
        self.assertEqual(row.values().get(), before)
