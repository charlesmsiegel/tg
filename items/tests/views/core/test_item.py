from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from game.models import Chronicle, ObjectType
from items.models.core.item import ItemModel
from items.models.core.weapon import Weapon
from items.models.mage import Grimoire, Wonder
from items.models.vampire.artifact import VampireArtifact
from items.models.werewolf import Fetish
from items.models.wraith.artifact import WraithArtifact


class TestItemIndexView(TestCase):
    def setUp(self) -> None:
        self.url = "/items/index/"
        ObjectType.objects.get_or_create(name="item", type="obj", gameline="wod")[0]
        return super().setUp()

    def test_index_status_code(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)

    def test_index_template(self):
        self.client.force_login(
            get_user_model().objects.create_user("__legacy_auth_staff", is_staff=True)
        )
        response = self.client.get(self.url)
        self.assertTemplateUsed(response, "items/index.html")

    def test_index_content(self):
        self.client.force_login(
            get_user_model().objects.create_user("__legacy_auth_staff", is_staff=True)
        )
        for i in range(10):
            ItemModel.objects.create(
                name=f"Item {i}",
            )
        response = self.client.get(self.url)
        for i in range(10):
            self.assertContains(response, f"Item {i}")


class TestItemCreateOwner(TestCase):
    """U25: the create view keeps prepare_created_object's owner choice."""

    def setUp(self):
        self.url = reverse("items:create:item")

    def test_player_item_is_owned_by_creator(self):
        user = get_user_model().objects.create_user("player")
        self.client.force_login(user)
        self.client.post(self.url, {"name": "Lantern", "description": "Brass"})
        self.assertEqual(ItemModel.objects.get(name="Lantern").owner, user)

    def test_shared_item_has_no_owner(self):
        self.client.force_login(get_user_model().objects.create_user("st", is_staff=True))
        self.client.post(
            self.url, {"name": "Shared Lantern", "description": "Brass", "shared": "1"}
        )
        self.assertIsNone(ItemModel.objects.get(name="Shared Lantern").owner)

    def test_anonymous_post_is_denied(self):
        self.client.post(self.url, {"name": "Lantern", "description": "Brass"})
        self.assertFalse(ItemModel.objects.filter(name="Lantern").exists())


class TestItemIndexGrouping(TestCase):
    """Spread M3: ?chronicle= picks the chronicle, ?line= the gameline, tables by group."""

    @classmethod
    def setUpTestData(cls):
        cls.staff = get_user_model().objects.create_user("st", is_staff=True)
        cls.chronicle = Chronicle.objects.create(name="Ashes of Hyde Park")
        Wonder.objects.create(name="Astrolabe", rank=3, chronicle=cls.chronicle)
        Grimoire.objects.create(name="Book of Streets", rank=4, chronicle=cls.chronicle)
        Fetish.objects.create(name="Crow-Feather Knife", rank=2, chronicle=cls.chronicle)
        ItemModel.objects.create(name="Hidden", chronicle=cls.chronicle, display=False)
        ItemModel.objects.create(name="Loose Item")

    def setUp(self):
        self.client.force_login(self.staff)

    def test_defaults_to_first_chronicle_with_items_and_groups_them(self):
        response = self.client.get("/items/index/")
        self.assertEqual(response.context["selected_chronicle"], self.chronicle)
        groups = [
            (g["label"], [i.name for i in g["items"]]) for g in response.context["item_groups"]
        ]
        self.assertEqual(
            groups,
            [
                ("Wonders", ["Astrolabe"]),
                ("Grimoires", ["Book of Streets"]),
                ("Fetishes & Talens", ["Crow-Feather Knife"]),
            ],
        )
        self.assertNotContains(response, "Hidden")
        self.assertNotContains(response, "Loose Item")

    def test_line_filter_and_counts(self):
        response = self.client.get(f"/items/index/?chronicle={self.chronicle.pk}&line=wta")
        self.assertEqual(response.context["selected_line"], "wta")
        self.assertEqual(
            [(t["key"], t["count"]) for t in response.context["line_tabs"]],
            [("all", 3), ("wta", 1), ("mta", 2)],
        )
        self.assertEqual(
            [g["label"] for g in response.context["item_groups"]], ["Fetishes & Talens"]
        )

    @override_settings(
        IMPLEMENTED_GAMELINES=["wto", "mta", "wta", "vtm", "ctd", "dtf", "mtr", "htr"],
        UMBRELLA_GAMELINE="wod",
    )
    def test_tabs_and_groups_follow_implemented_line_order_with_generic_items_last(self):
        WraithArtifact.objects.create(name="Wraith Keepsake", chronicle=self.chronicle)
        VampireArtifact.objects.create(name="Vampire Talisman", chronicle=self.chronicle)
        Weapon.objects.create(name="Archive Weapon", chronicle=self.chronicle)
        ItemModel.objects.create(name="Archive Note", chronicle=self.chronicle)

        response = self.client.get(reverse("items:index"), {"chronicle": self.chronicle.pk})

        with self.subTest(order="tabs"):
            self.assertEqual(
                [(tab["key"], tab["count"]) for tab in response.context["line_tabs"]],
                [("all", 7), ("wto", 1), ("mta", 2), ("wta", 1), ("vtm", 1), ("wod", 2)],
            )
        with self.subTest(order="groups"):
            self.assertEqual(
                [
                    (group["label"], [item.name for item in group["items"]])
                    for group in response.context["item_groups"]
                ],
                [
                    ("Wonders", ["Astrolabe"]),
                    ("Grimoires", ["Book of Streets"]),
                    ("Fetishes & Talens", ["Crow-Feather Knife"]),
                    ("Wraith items", ["Wraith Keepsake"]),
                    ("Vampire items", ["Vampire Talisman"]),
                    ("Weapons", ["Archive Weapon"]),
                    ("Other items", ["Archive Note"]),
                ],
            )

    def test_unimplemented_line_items_remain_visible_without_a_tab(self):
        WraithArtifact.objects.create(name="Stored Keepsake", chronicle=self.chronicle)
        implemented = [code for code in settings.IMPLEMENTED_GAMELINES if code != "wto"]
        with self.settings(IMPLEMENTED_GAMELINES=implemented):
            for selected in ("all", "wto"):
                with self.subTest(selected=selected):
                    response = self.client.get(
                        reverse("items:index"),
                        {"chronicle": self.chronicle.pk, "line": selected},
                    )
                    self.assertEqual(response.context["selected_line"], selected)
                    self.assertEqual(response.context["item_count"], 4)
                    self.assertNotIn("wto", [tab["key"] for tab in response.context["line_tabs"]])
                    self.assertContains(response, "Stored Keepsake")

    def test_unknown_line_shows_all_and_no_chronicle_is_selectable(self):
        response = self.client.get("/items/index/?chronicle=none&line=bogus")
        self.assertIsNone(response.context["selected_chronicle"])
        self.assertEqual(response.context["selected_line"], "all")
        self.assertContains(response, "Loose Item")
        self.assertEqual([g["label"] for g in response.context["item_groups"]], ["Other items"])
