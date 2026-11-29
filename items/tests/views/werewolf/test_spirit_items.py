from django.contrib.auth import get_user_model
from django.test import TestCase

from items.models.werewolf.fetish import Fetish
from items.models.werewolf.talen import Talen


class SpiritItemFormTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.staff = get_user_model().objects.create_user("spirit_items_staff", is_staff=True)

    def setUp(self):
        self.client.force_login(self.staff)

    def test_create_and_update_hide_inapplicable_fields(self):
        for model in (Fetish, Talen):
            item = model.objects.create(name="Spirit item")
            for url in (item.get_creation_url(), item.get_update_url()):
                with self.subTest(model=model.__name__, url=url):
                    response = self.client.get(url)
                    self.assertContains(response, 'name="rank"')
                    self.assertContains(response, 'name="gnosis"')
                    for name in ("background_cost", "quintessence_max"):
                        self.assertNotIn(name, response.context["form"].fields)
                        self.assertNotContains(response, f'name="{name}"')

    def test_editing_ignores_submitted_cost_and_preserves_legacy_quintessence(self):
        for model in (Fetish, Talen):
            with self.subTest(model=model.__name__):
                item = model.objects.create(name="Old spirit item", rank=2, quintessence_max=21)
                response = self.client.post(
                    item.get_update_url(),
                    {
                        "name": "Edited spirit item",
                        "rank": 3,
                        "gnosis": 2,
                        "background_cost": 7,
                        "quintessence_max": 8,
                    },
                )

                self.assertRedirects(
                    response, item.get_absolute_url(), fetch_redirect_response=False
                )
                item.refresh_from_db()
                self.assertEqual(item.rank, 3)
                self.assertEqual(item.background_cost, 3)
                self.assertEqual(item.quintessence_max, 21)
