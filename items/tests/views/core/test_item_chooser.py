from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from characters.models.core.human import Human
from game.models import Chronicle
from items.models.core.item import ItemModel
from items.models.mage.periapt import Periapt


class ItemChooserChronicleTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.player = User.objects.create_user("chooser_player")
        cls.staff = User.objects.create_user("chooser_staff", is_staff=True)
        cls.chronicle = Chronicle.objects.create(name="Player chronicle")
        cls.hidden = Chronicle.objects.create(name="Hidden chronicle")
        Human.objects.create(name="Player character", owner=cls.player, chronicle=cls.chronicle)

    def setUp(self):
        self.index_url = reverse("items:index")
        self.redirect_url = reverse(
            "core:object_type_redirect", kwargs={"kind": "item", "action": "create"}
        )

    def test_readable_selection_is_carried_from_either_chooser(self):
        target = reverse("items:mage:create:periapt")
        for user in (self.player, self.staff):
            with self.subTest(user=user):
                self.client.force_login(user)
                chooser = self.client.get(self.index_url, {"chronicle": self.chronicle.pk})
                self.assertContains(chooser, f'action="{self.redirect_url}"')
                self.assertContains(
                    chooser,
                    f'<input type="hidden" name="chronicle" value="{self.chronicle.pk}">',
                    html=True,
                    count=1,
                )
                selected = self.client.get(
                    self.redirect_url,
                    {"gameline": "mta", "item_type": "periapt", "chronicle": self.chronicle.pk},
                )
                self.assertRedirects(
                    selected,
                    f"{target}?chronicle={self.chronicle.pk}",
                    fetch_redirect_response=False,
                )
                name = f"Periapt created by {user.username}"
                created = self.client.post(
                    selected["Location"],
                    {
                        "name": name,
                        "rank": 1,
                        "background_cost": 1,
                        "quintessence_max": 0,
                        "description": "An item made inside the chronicle.",
                        "arete": 1,
                        "max_charges": 1,
                        "current_charges": 1,
                    },
                )
                item = Periapt.objects.get(name=name)
                self.assertRedirects(
                    created, item.get_absolute_url(), fetch_redirect_response=False
                )
                self.assertEqual(item.chronicle_id, self.chronicle.pk)

    def test_hidden_and_unknown_selections_leave_player_options_unscoped(self):
        self.client.force_login(self.player)
        unscoped = self.client.get(self.index_url)
        choices = unscoped.context["item_form"].fields["item_type"].choices_map
        for chronicle_key in (self.hidden.pk, self.hidden.pk + 1, "invalid"):
            with self.subTest(chronicle_key=chronicle_key):
                chooser = self.client.get(self.index_url, {"chronicle": chronicle_key})
                self.assertNotContains(chooser, 'name="chronicle"')
                self.assertNotContains(chooser, self.hidden.name)
                self.assertEqual(
                    chooser.context["item_form"].fields["item_type"].choices_map, choices
                )

    def test_no_chronicle_selection_preserves_the_plain_create_url(self):
        ItemModel.objects.create(
            name="Displayed in the default chronicle", chronicle=self.chronicle
        )
        self.client.force_login(self.staff)
        for query, displayed_chronicle in (
            ({}, self.chronicle),
            ({"chronicle": "invalid"}, self.chronicle),
            ({"chronicle": "none"}, None),
        ):
            with self.subTest(query=query):
                chooser = self.client.get(self.index_url, query)
                self.assertEqual(chooser.context["selected_chronicle"], displayed_chronicle)
                self.assertNotContains(chooser, 'name="chronicle"')

        selected = self.client.get(self.redirect_url, {"gameline": "mta", "item_type": "periapt"})
        self.assertRedirects(
            selected, reverse("items:mage:create:periapt"), fetch_redirect_response=False
        )
