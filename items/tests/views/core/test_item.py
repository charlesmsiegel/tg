import re
from contextlib import contextmanager
from html import unescape
from urllib.parse import parse_qs, urlsplit

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection
from django.db.models.signals import post_init
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from characters.models.core.human import Human
from game.models import Chronicle, ObjectType
from items.models.changeling.treasure import Treasure
from items.models.core.item import ItemModel
from items.models.core.meleeweapon import MeleeWeapon
from items.models.core.rangedweapon import RangedWeapon
from items.models.core.thrownweapon import ThrownWeapon
from items.models.core.weapon import Weapon
from items.models.demon.relic import Relic
from items.models.hunter.gear import HunterGear
from items.models.mage import Grimoire, Wonder
from items.models.mummy.relic import MummyRelic
from items.models.vampire.artifact import VampireArtifact
from items.models.werewolf import Fetish
from items.models.wraith.artifact import WraithArtifact
from locations.models.core import LocationModel


@contextmanager
def capture_hydrated_items(*models):
    hydrated = set()

    def record_item(sender, instance, **kwargs):
        hydrated.add(instance.pk)

    for model in models:
        post_init.connect(record_item, sender=model)
    try:
        yield hydrated
    finally:
        for model in models:
            post_init.disconnect(record_item, sender=model)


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


class TestItemCreatePlacement(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model()
        cls.player = users.objects.create_user("inventory_player")
        other = users.objects.create_user("inventory_other")
        cls.chronicle = Chronicle.objects.create(name="Glass District")
        cls.other_chronicle = Chronicle.objects.create(name="Harbor District")
        cls.inaccessible_chronicle = Chronicle.objects.create(name="Hidden District")
        cls.other_holder = Human.objects.create(
            name="Glass Rival", owner=other, chronicle=cls.chronicle, visibility="PRI"
        )
        cls.holder = Human.objects.create(
            name="Glass Runner", owner=cls.player, chronicle=cls.chronicle
        )
        cls.harbor_holder = Human.objects.create(
            name="Harbor Runner", owner=cls.player, chronicle=cls.other_chronicle
        )
        cls.location = LocationModel.objects.create(
            name="Glass Workshop", chronicle=cls.chronicle, owner=other, visibility="CHR"
        )
        cls.other_location = LocationModel.objects.create(
            name="Harbor Workshop", chronicle=cls.other_chronicle, owner=other, visibility="CHR"
        )
        cls.private_location = LocationModel.objects.create(
            name="Hidden Workshop", chronicle=cls.chronicle, owner=other, visibility="PRI"
        )

    def setUp(self):
        self.client.force_login(self.player)
        self.url = reverse("items:create:weapon")
        self.fields = {
            "name": "Glass Knife",
            "description": "Fine workshop blade",
            "difficulty": 6,
            "damage": 4,
            "damage_type": "L",
            "conceal": "P",
        }

    def test_plain_create_offers_readable_chronicles_without_selecting_one(self):
        response = self.client.get(self.url)

        for field in ("chronicle", "owned_by", "located_at"):
            self.assertContains(response, f'name="placement-{field}"')
        form = response.context["item_placement_form"]
        self.assertIsNone(form["chronicle"].value())
        self.assertCountEqual(
            form.fields["chronicle"].queryset, [self.chronicle, self.other_chronicle]
        )
        for choice in (self.holder, self.harbor_holder, self.location, self.other_location):
            self.assertContains(response, choice.name)
        for choice in (self.other_holder, self.private_location, self.inaccessible_chronicle):
            self.assertNotContains(response, choice.name)

    def test_scoped_create_shows_only_eligible_holders_and_locations(self):
        response = self.client.get(self.url, {"chronicle": self.chronicle.pk})

        self.assertContains(response, self.holder.name)
        self.assertContains(response, self.location.name)
        self.assertNotContains(response, self.harbor_holder.name)
        self.assertNotContains(response, self.other_holder.name)
        self.assertNotContains(response, self.other_location.name)
        self.assertNotContains(response, self.private_location.name)

    def test_create_records_chronicle_holder_and_location(self):
        response = self.client.post(
            self.url,
            {
                **self.fields,
                "placement-chronicle": self.chronicle.pk,
                "placement-owned_by": self.holder.pk,
                "placement-located_at": self.location.pk,
            },
        )

        weapon = Weapon.objects.get(name=self.fields["name"])
        self.assertRedirects(response, weapon.get_absolute_url(), fetch_redirect_response=False)
        self.assertEqual(weapon.chronicle_id, self.chronicle.pk)
        self.assertEqual(weapon.owner_id, self.player.pk)
        self.assertQuerySetEqual(weapon.owned_by.all(), [self.holder])
        self.assertQuerySetEqual(weapon.located_at.all(), [self.location])
        detail = self.client.get(weapon.get_absolute_url())
        self.assertContains(detail, self.location.name)
        self.assertContains(detail, self.holder.name)

    def test_create_rejects_ineligible_placement(self):
        self.assertEqual(self.client.get(self.private_location.get_absolute_url()).status_code, 404)
        disallowed_values = (
            ("owned_by", self.other_holder.pk),
            ("located_at", self.other_location.pk),
            ("located_at", self.private_location.pk),
            ("chronicle", self.inaccessible_chronicle.pk),
        )
        for field, value in disallowed_values:
            with self.subTest(field=field, value=value):
                name = f"Attempted placement {field} {value}"
                response = self.client.post(
                    self.url,
                    {
                        **self.fields,
                        "name": name,
                        "placement-chronicle": self.chronicle.pk,
                        f"placement-{field}": value,
                    },
                )

                self.assertEqual(response.status_code, 200)
                self.assertIn(field, response.context["item_placement_form"].errors)
                self.assertFalse(Weapon.objects.filter(name=name).exists())

    def test_detail_only_displays_readable_locations_from_existing_links(self):
        public_location = LocationModel.objects.create(name="Open Atrium", visibility="PUB")
        owned_location = LocationModel.objects.create(
            name="Personal Cache", chronicle=self.chronicle, owner=self.player, visibility="PRI"
        )
        weapon = Weapon.objects.create(
            name="Stored Knife", owner=self.player, chronicle=self.chronicle
        )
        weapon.located_at.add(self.private_location, public_location, owned_location)

        response = self.client.get(weapon.get_absolute_url())

        for location in (public_location, owned_location):
            self.assertContains(
                response,
                f'<a href="{location.get_absolute_url()}">{location.name}</a>',
                html=True,
            )
        self.assertNotContains(response, self.private_location.name)
        self.assertNotContains(response, self.private_location.get_absolute_url())

    def test_existing_holder_links_only_display_readable_characters(self):
        weapon = Weapon.objects.create(
            name="Stored Knife", owner=self.player, chronicle=self.chronicle
        )
        weapon.owned_by.add(self.other_holder, self.holder)
        self.assertEqual(self.client.get(self.other_holder.get_absolute_url()).status_code, 404)
        routes = (
            (weapon.get_absolute_url(), {}),
            (self.chronicle.get_absolute_url(), {"tab": "items"}),
        )

        for url, params in routes:
            with self.subTest(url=url):
                response = self.client.get(url, params)

                self.assertContains(response, weapon.name)
                self.assertNotContains(response, self.other_holder.name)
                self.assertNotContains(response, self.other_holder.get_absolute_url())
                self.assertContains(
                    response,
                    f'<a href="{self.holder.get_absolute_url()}">{self.holder.name}</a>',
                    html=True,
                )

    def test_legacy_chronicle_launch_still_sets_chronicle(self):
        response = self.client.post(f"{self.url}?chronicle={self.chronicle.pk}", self.fields)

        weapon = Weapon.objects.get(name=self.fields["name"])
        self.assertRedirects(response, weapon.get_absolute_url(), fetch_redirect_response=False)
        self.assertEqual(weapon.chronicle_id, self.chronicle.pk)
        self.assertFalse(weapon.owned_by.exists())
        self.assertFalse(weapon.located_at.exists())

    def test_plain_create_accepts_intentionally_blank_placement(self):
        response = self.client.post(self.url, {**self.fields, "placement-chronicle": ""})

        weapon = Weapon.objects.get(name=self.fields["name"])
        self.assertRedirects(response, weapon.get_absolute_url(), fetch_redirect_response=False)
        self.assertIsNone(weapon.chronicle_id)
        self.assertFalse(weapon.owned_by.exists())
        self.assertFalse(weapon.located_at.exists())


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
        Treasure.objects.create(name="Changeling Treasure", chronicle=self.chronicle)
        Relic.objects.create(name="Demon Relic", chronicle=self.chronicle)
        MummyRelic.objects.create(name="Mummy Relic", chronicle=self.chronicle)
        Weapon.objects.create(name="Archive Weapon", chronicle=self.chronicle)
        ItemModel.objects.create(name="Archive Note", chronicle=self.chronicle)

        response = self.client.get(reverse("items:index"), {"chronicle": self.chronicle.pk})

        with self.subTest(order="tabs"):
            self.assertEqual(
                [(tab["key"], tab["count"]) for tab in response.context["line_tabs"]],
                [
                    ("all", 10),
                    ("wto", 1),
                    ("mta", 2),
                    ("wta", 1),
                    ("vtm", 1),
                    ("ctd", 1),
                    ("dtf", 1),
                    ("mtr", 1),
                    ("wod", 2),
                ],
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
                    ("Changeling items", ["Changeling Treasure"]),
                    ("Demon items", ["Demon Relic"]),
                    ("Mummy items", ["Mummy Relic"]),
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

    def test_hunter_weapons_use_the_weapons_group_without_changing_line_counts(self):
        weapon = HunterGear.objects.create(
            name="Hunter Crossbow", chronicle=self.chronicle, gear_type="weapon"
        )
        tool = HunterGear.objects.create(
            name="Hunter Radio", chronicle=self.chronicle, gear_type="communication"
        )
        generic = [
            model.objects.create(name=model.__name__, chronicle=self.chronicle)
            for model in (Weapon, MeleeWeapon, RangedWeapon, ThrownWeapon)
        ]

        response = self.client.get(reverse("items:index"), {"chronicle": self.chronicle.pk})
        groups = {g["key"]: list(g["items"]) for g in response.context["item_groups"]}
        self.assertCountEqual(groups["weapons"], [*generic, weapon])
        self.assertEqual(groups["htr"], [tool])
        self.assertIn(
            ("htr", 2), [(tab["key"], tab["count"]) for tab in response.context["line_tabs"]]
        )

        hunter = self.client.get(
            reverse("items:index"), {"chronicle": self.chronicle.pk, "line": "htr"}
        )
        groups = {g["key"]: list(g["items"]) for g in hunter.context["item_groups"]}
        self.assertEqual(groups, {"weapons": [weapon], "htr": [tool]})
        umbrella = self.client.get(
            reverse("items:index"),
            {"chronicle": self.chronicle.pk, "line": settings.UMBRELLA_GAMELINE},
        )
        self.assertCountEqual(
            [item for group in umbrella.context["item_groups"] for item in group["items"]],
            generic,
        )


class TestItemIndexScope(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.staff = get_user_model().objects.create_user("stockkeeper", is_staff=True)
        cls.chronicle = Chronicle.objects.create(name="Selected Chronicle")
        cls.other_chronicle = Chronicle.objects.create(name="Other Chronicle")

    def setUp(self):
        self.client.force_login(self.staff)
        self.url = reverse("items:index")

    def test_default_skips_a_chronicle_with_only_hidden_items(self):
        hidden = Wonder.objects.create(
            name="Hidden Wonder", chronicle=self.chronicle, display=False
        )
        shown = Wonder.objects.create(name="Visible Wonder", chronicle=self.other_chronicle)

        default = self.client.get(self.url)
        self.assertEqual(default.context["selected_chronicle"], self.other_chronicle)
        self.assertEqual(default.context["item_count"], 1)
        self.assertContains(default, shown.name)

        explicit = self.client.get(self.url, {"chronicle": self.chronicle.pk})
        self.assertEqual(explicit.context["selected_chronicle"], self.chronicle)
        self.assertEqual(explicit.context["item_count"], 0)
        self.assertEqual(explicit.context["item_groups"], [])
        self.assertNotContains(explicit, hidden.name)

    def test_only_selected_chronicle_and_line_are_hydrated(self):
        shown = Wonder.objects.create(name="Selected Wonder", chronicle=self.chronicle)
        params = {"chronicle": self.chronicle.pk, "line": "mta"}
        self.client.get(self.url, params)
        with CaptureQueriesContext(connection) as baseline:
            self.client.get(self.url, params)

        Wonder.objects.create(name="Other Wonder", chronicle=self.other_chronicle)
        Wonder.objects.create(name="Hidden Wonder", chronicle=self.chronicle, display=False)
        HunterGear.objects.create(name="Other line, same chronicle", chronicle=self.chronicle)
        for number in range(4):
            WraithArtifact.objects.create(name=f"Wraith {number}", chronicle=self.other_chronicle)
            VampireArtifact.objects.create(name=f"Vampire {number}", chronicle=self.other_chronicle)

        models = (ItemModel, Wonder, HunterGear, WraithArtifact, VampireArtifact)
        with (
            capture_hydrated_items(*models) as hydrated,
            CaptureQueriesContext(connection) as expanded,
        ):
            response = self.client.get(self.url, params)

        self.assertContains(response, shown.name)
        with self.subTest(check="hydrated rows"):
            self.assertEqual(hydrated, {shown.pk})
        with self.subTest(check="bounded queries"):
            item_tables = [
                connection.ops.quote_name(model._meta.db_table)
                for model in (*models, ItemModel.owned_by.through)
            ]
            baseline_count, expanded_count = (
                sum(any(table in query["sql"] for table in item_tables) for query in queries)
                for queries in (baseline, expanded)
            )
            self.assertGreater(baseline_count, 0)
            self.assertEqual(expanded_count, baseline_count)

    def test_pagination_is_bounded_stable_and_keeps_the_current_filters(self):
        for number in range(199):
            Wonder.objects.create(name=f"Index filler {number:03d}", chronicle=self.chronicle)
        before_boundary = Wonder.objects.create(name="Tied Wonder", chronicle=self.chronicle)
        after_boundary = Wonder.objects.create(name="Tied Wonder", chronicle=self.chronicle)
        HunterGear.objects.create(name="Another line", chronicle=self.chronicle)
        Wonder.objects.create(name="Another chronicle", chronicle=self.other_chronicle)
        params = {"chronicle": self.chronicle.pk, "line": "mta"}

        with capture_hydrated_items(ItemModel, Wonder) as hydrated:
            first = self.client.get(self.url, params)
        first_items = [obj for group in first.context["item_groups"] for obj in group["items"]]
        self.assertEqual(len(first_items), 200)
        self.assertEqual(first_items[-1], before_boundary)
        self.assertNotIn(after_boundary, first_items)
        self.assertEqual(hydrated, {item.pk for item in first_items})

        second = self.client.get(self.url, {**params, "page": 2})
        second_items = [obj for group in second.context["item_groups"] for obj in group["items"]]
        self.assertEqual(second_items, [after_boundary])
        for response in (first, second):
            self.assertEqual(response.context["item_count"], 202)
            self.assertIn(
                ("mta", 201), [(tab["key"], tab["count"]) for tab in response.context["line_tabs"]]
            )

        for response, target in ((first, "2"), (second, "1")):
            hrefs = re.findall(r'href="([^"]+)"', response.content.decode())
            target_params = {
                "chronicle": [str(self.chronicle.pk)],
                "line": ["mta"],
                "page": [target],
            }
            self.assertIn(
                target_params, [parse_qs(urlsplit(unescape(href)).query) for href in hrefs]
            )
