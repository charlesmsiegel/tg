"""Tests for wonder views."""

from pathlib import Path
from unittest.mock import patch

from django import forms
from django.contrib import messages
from django.contrib.auth.models import User
from django.contrib.staticfiles import finders
from django.db import IntegrityError, connection
from django.template import loader
from django.test import Client, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from characters.models.core.human import Human
from characters.models.mage.effect import Effect
from characters.models.mage.resonance import Resonance
from game.models import Chronicle
from items.models.core.item import ItemModel
from items.models.mage import Charm, Periapt, Wonder, WonderResonanceRating
from items.views.mage.wonder import WonderCreateView, WonderUpdateView
from locations.models.core import LocationModel


def wonder_form_data(form):
    """Submit the current values of the rendered form and both row lists."""
    formsets = (form.resonance_formset, form.effect_formset)
    subforms = [part for formset in formsets for part in (formset.management_form, *formset)]
    data = {}
    for part in (form, *subforms):
        for field in part:
            value = field.value()
            if field.field.disabled or (
                isinstance(field.field.widget, forms.CheckboxInput) and not value
            ):
                continue
            data[field.html_name] = "" if value is None else value
    return data


class TestWonderDetailViewQueryOptimization(TestCase):
    """Test that WonderDetailView uses optimized queries."""

    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.wonder = Wonder.objects.create(name="Test Wonder", rank=3, owner=self.user)
        for i in range(5):
            resonance = Resonance.objects.create(name=f"Resonance {i}")
            WonderResonanceRating.objects.create(
                wonder=self.wonder, resonance=resonance, rating=i + 1
            )

    def test_detail_view_query_count_is_bounded(self):
        """Test that detail view query count doesn't scale with number of resonances."""
        self.client.login(username="testuser", password="password")

        with CaptureQueriesContext(connection) as context:
            response = self.client.get(f"/items/mage/wonder/{self.wonder.pk}/")

        self.assertEqual(response.status_code, 200)
        query_count = len(context.captured_queries)
        for i in range(5, 10):
            resonance = Resonance.objects.create(name=f"Resonance {i}")
            WonderResonanceRating.objects.create(wonder=self.wonder, resonance=resonance, rating=1)
        with CaptureQueriesContext(connection) as expanded:
            self.client.get(f"/items/mage/wonder/{self.wonder.pk}/")
        self.assertLessEqual(len(expanded.captured_queries), query_count + 2)

    def test_resonance_is_in_context(self):
        """Test that resonance ratings are included in context."""
        self.client.login(username="testuser", password="password")
        response = self.client.get(f"/items/mage/wonder/{self.wonder.pk}/")

        self.assertEqual(response.status_code, 200)
        self.assertIn("resonance", response.context)
        self.assertEqual(response.context["resonance"].count(), 5)


class TestWonderCreateView(TestCase):
    """Test WonderCreateView functionality."""

    def test_create_view_redirects_to_saved_object(self):
        obj = Wonder.objects.create(name="Saved Wonder")
        view = WonderCreateView()
        view.object = obj
        self.assertEqual(view.get_success_url(), obj.get_absolute_url())

    def test_valid_charm_create_records_owner_and_placement(self):
        owner = User.objects.create_user("wonder_creator")
        self.client.force_login(owner)
        power = Effect.objects.create(name="Find True North", mind=1)
        chronicle = Chronicle.objects.create(name="North District")
        holder = Human.objects.create(name="Navigator", owner=owner, chronicle=chronicle)
        location = LocationModel.objects.create(
            name="Compass Workshop", owner=owner, chronicle=chronicle
        )
        url = reverse("items:mage:create:wonder")
        data = wonder_form_data(self.client.get(url).context["form"])
        data.update(
            {
                "wonder_type": "charm",
                "name": "New Compass",
                "description": "A compass",
                "rank": "1",
                "arete": "1",
                "effects-0-select": power.pk,
                "resonance-0-resonance": "Seeking",
                "resonance-0-rating": "1",
                "placement-chronicle": chronicle.pk,
                "placement-owned_by": holder.pk,
                "placement-located_at": location.pk,
            }
        )

        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(url, data)

        charm = Charm.objects.get(name="New Compass")
        self.assertRedirects(response, charm.get_absolute_url(), fetch_redirect_response=False)
        self.assertEqual(charm.owner_id, owner.pk)
        self.assertEqual(charm.power_id, power.pk)
        self.assertEqual(charm.chronicle_id, chronicle.pk)
        self.assertQuerySetEqual(charm.owned_by.all(), [holder])
        self.assertQuerySetEqual(charm.located_at.all(), [location])
        self.assertIn(
            messages.SUCCESS,
            [message.level for message in messages.get_messages(response.wsgi_request)],
        )

    def test_failed_location_write_rolls_back_wonder_and_does_not_flash_success(self):
        owner = User.objects.create_user("wonder_creator")
        self.client.force_login(owner)
        self.client.raise_request_exception = False
        holder = Human.objects.create(name="Navigator", owner=owner)
        location = LocationModel.objects.create(name="Compass Workshop", owner=owner)
        url = reverse("items:mage:create:wonder")
        data = wonder_form_data(self.client.get(url).context["form"])
        data.update(
            {
                "wonder_type": "charm",
                "name": "Unfinished Compass",
                "description": "A compass",
                "rank": "1",
                "arete": "1",
                "effects-0-select_or_create": "on",
                "effects-0-name": "New Compass Effect",
                "effects-0-mind": "1",
                "resonance-0-resonance": "New Compass Resonance",
                "resonance-0-rating": "1",
                "placement-owned_by": holder.pk,
                "placement-located_at": location.pk,
            }
        )

        def fail_location_write(manager, *locations):
            charm = Charm.objects.get(name="Unfinished Compass")
            self.assertEqual(manager.instance, charm)
            self.assertEqual(locations, (location,))
            self.assertEqual(charm.power.name, "New Compass Effect")
            self.assertTrue(charm.resonance.filter(name="New Compass Resonance").exists())
            self.assertQuerySetEqual(charm.owned_by.all(), [holder])
            raise IntegrityError("Injected location relation write failure")

        with patch.object(
            Charm.located_at.related_manager_cls,
            "add",
            autospec=True,
            side_effect=fail_location_write,
        ) as add_location:
            response = self.client.post(url, data)

        add_location.assert_called_once()
        self.assertEqual(response.status_code, 500)
        self.assertIs(response.exc_info[0], IntegrityError)
        self.assertEqual(str(response.exc_info[1]), "Injected location relation write failure")
        self.assertFalse(ItemModel.objects.filter(name="Unfinished Compass").exists())
        self.assertFalse(Effect.objects.filter(name="New Compass Effect").exists())
        self.assertFalse(Resonance.objects.filter(name="New Compass Resonance").exists())
        self.assertFalse(WonderResonanceRating.objects.exists())
        self.assertEqual(
            [
                str(message)
                for message in messages.get_messages(response.wsgi_request)
                if message.level == messages.SUCCESS
            ],
            [],
        )

    def test_charm_and_artifact_require_a_power(self):
        self.client.force_login(User.objects.create_user("wonder_creator"))
        self.client.raise_request_exception = False
        url = reverse("items:mage:create:wonder")
        data = wonder_form_data(self.client.get(url).context["form"])
        for kind in ("charm", "artifact"):
            with self.subTest(kind=kind):
                response = self.client.post(
                    url,
                    {
                        **data,
                        "wonder_type": kind,
                        "name": f"Powerless {kind}",
                        "description": "Missing an effect",
                        "rank": "1",
                        "arete": "1",
                        "resonance-0-resonance": "Dynamic",
                        "resonance-0-rating": "1",
                        "effects-TOTAL_FORMS": "0",
                    },
                )
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.context["form"].errors)
                self.assertFalse(Wonder.objects.filter(name=f"Powerless {kind}").exists())

    def test_charm_rejects_positive_rating_without_resonance_name(self):
        self.client.force_login(User.objects.create_user("wonder_creator"))
        self.client.raise_request_exception = False
        power = Effect.objects.create(name="Find True North", mind=1)
        url = reverse("items:mage:create:wonder")
        data = wonder_form_data(self.client.get(url).context["form"])
        data.update(
            {
                "wonder_type": "charm",
                "name": "Unnamed Resonance Charm",
                "description": "A compass",
                "rank": "1",
                "arete": "1",
                "effects-0-select": power.pk,
                "resonance-0-resonance": "",
                "resonance-0-rating": "1",
            }
        )

        response = self.client.post(url, data)

        self.assertEqual(response.status_code, 200)
        self.assertIn("resonance", response.context["form"].resonance_formset.forms[0].errors)
        self.assertFalse(Resonance.objects.filter(name="").exists())
        self.assertFalse(Wonder.objects.filter(name="Unnamed Resonance Charm").exists())

    def test_artifact_rejects_rank_above_model_limit(self):
        self.client.force_login(User.objects.create_user("wonder_creator"))
        self.client.raise_request_exception = False
        power = Effect.objects.create(name="Find True North", mind=1)
        url = reverse("items:mage:create:wonder")
        data = wonder_form_data(self.client.get(url).context["form"])
        data.update(
            {
                "wonder_type": "artifact",
                "name": "Rank Eleven Compass",
                "description": "A compass",
                "rank": "11",
                "effects-0-select": power.pk,
                "resonance-TOTAL_FORMS": "3",
            }
        )
        for index, (name, rating) in enumerate((("Seeking", 5), ("Steady", 5), ("Faint", 1))):
            Resonance.objects.create(name=name)
            data.update({f"resonance-{index}-resonance": name, f"resonance-{index}-rating": rating})

        response = self.client.post(url, data)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].errors)
        self.assertFalse(Wonder.objects.filter(name="Rank Eleven Compass").exists())


class TestWonderUpdateView(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create_user("charm_owner")
        cls.power = Effect.objects.create(
            name="Find True North", description="Shared effect", mind=1
        )
        cls.charm = Charm.objects.create(
            name="Navigator's Charm",
            description="A weathered compass",
            rank=2,
            arete=3,
            owner=cls.owner,
            power=cls.power,
        )
        cls.other_charm = Charm.objects.create(
            name="Spare Compass", owner=cls.owner, power=cls.power
        )
        cls.resonance = Resonance.objects.create(name="Seeking")
        cls.rating = WonderResonanceRating.objects.create(
            wonder=cls.charm, resonance=cls.resonance, rating=3
        )

    def setUp(self):
        self.client.force_login(self.owner)
        self.url = reverse("items:mage:update:wonder", kwargs={"pk": self.charm.pk})

    def test_update_view_redirects_to_saved_object(self):
        obj = Wonder.objects.create(name="Saved Wonder")
        view = WonderUpdateView()
        view.object = obj
        self.assertEqual(view.get_success_url(), obj.get_absolute_url())

    def test_update_renders_existing_charm_values(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        form = response.context["form"]
        resonance_row = form.resonance_formset.forms[0]
        effect_row = form.effect_formset.forms[0]
        for field, expected in (
            (form["name"], "Navigator's Charm"),
            (form["description"], "A weathered compass"),
            (form["rank"], 2),
            (form["arete"], 3),
            (form["wonder_type"], "charm"),
            (resonance_row["resonance"], "Seeking"),
            (resonance_row["rating"], 3),
            (effect_row["select"], self.power.pk),
        ):
            with self.subTest(field=field.html_name):
                self.assertEqual(field.value(), expected)
                self.assertContains(response, f'id="{field.id_for_label}"')
        self.assertIn(
            f'<option value="{self.power.pk}" selected>Find True North (Mind: 1)</option>',
            response.content.decode(),
        )

    def test_description_edit_preserves_existing_charm_and_shared_power(self):
        form = self.client.get(self.url).context["form"]
        data = wonder_form_data(form)
        data["description"] = "A polished compass"

        response = self.client.post(self.url, data)

        self.assertRedirects(response, self.charm.get_absolute_url(), fetch_redirect_response=False)
        self.charm.refresh_from_db()
        self.assertEqual(self.charm.name, "Navigator's Charm")
        self.assertEqual(self.charm.description, "A polished compass")
        self.assertEqual(self.charm.rank, 2)
        self.assertEqual(self.charm.arete, 3)
        self.assertEqual(self.charm.power_id, self.power.pk)
        self.other_charm.refresh_from_db()
        self.assertEqual(self.other_charm.power_id, self.power.pk)
        self.assertEqual(
            list(WonderResonanceRating.objects.filter(wonder=self.charm)), [self.rating]
        )
        self.rating.refresh_from_db()
        self.assertEqual(self.rating.resonance_id, self.resonance.pk)
        self.assertEqual(self.rating.rating, 3)
        self.assertEqual(Effect.objects.count(), 1)
        self.power.refresh_from_db()
        self.assertEqual(self.power.name, "Find True North")
        self.assertEqual(self.power.description, "Shared effect")
        self.assertEqual(self.power.mind, 1)

    def test_other_player_cannot_edit_charm(self):
        data = wonder_form_data(self.client.get(self.url).context["form"])
        data["description"] = "Someone else's edit"
        self.client.force_login(User.objects.create_user("other_wonder_owner"))

        response = self.client.post(self.url, data)

        self.assertEqual(response.status_code, 403)
        self.charm.refresh_from_db()
        self.assertEqual(self.charm.description, "A weathered compass")

    def test_description_edit_preserves_legacy_long_name_and_high_resonance_rating(self):
        long_name = "Compass " * 14 + "at Dusk"
        self.charm.name = long_name
        self.charm.rank = 3
        self.charm.save()
        self.rating.rating = 6
        self.rating.save()
        data = wonder_form_data(self.client.get(self.url).context["form"])
        data["description"] = "A polished compass"

        response = self.client.post(self.url, data)

        self.assertRedirects(response, self.charm.get_absolute_url(), fetch_redirect_response=False)
        self.charm.refresh_from_db()
        self.rating.refresh_from_db()
        self.assertEqual(self.charm.description, "A polished compass")
        self.assertEqual(self.charm.name, long_name)
        self.assertEqual(self.rating.rating, 6)
        self.assertEqual(self.rating.resonance_id, self.resonance.pk)

    def test_periapt_rejects_rank_above_existing_arete(self):
        self.client.raise_request_exception = False
        periapt = Periapt.objects.create(
            name="Charged Compass",
            description="A compass",
            rank=1,
            arete=1,
            owner=self.owner,
            power=self.power,
        )
        resonance_rating = WonderResonanceRating.objects.create(
            wonder=periapt, resonance=self.resonance, rating=3
        )
        url = reverse("items:mage:update:wonder", kwargs={"pk": periapt.pk})
        data = wonder_form_data(self.client.get(url).context["form"])
        data["rank"] = "2"

        response = self.client.post(url, data)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].errors)
        periapt.refresh_from_db()
        self.assertEqual(periapt.rank, 1)
        self.assertEqual(periapt.arete, 1)
        self.assertEqual(periapt.power_id, self.power.pk)
        resonance_rating.refresh_from_db()
        self.assertEqual(resonance_rating.rating, 3)

    def test_periapt_late_model_error_renders_without_success_message(self):
        periapt = Periapt.objects.create(
            name="Overcharged Compass",
            description="A compass",
            rank=1,
            arete=1,
            owner=self.owner,
        )
        # Simulate a legacy row whose individually valid charges violate the model's pair rule.
        Periapt.objects.filter(pk=periapt.pk).update(current_charges=2)
        WonderResonanceRating.objects.create(wonder=periapt, resonance=self.resonance, rating=1)
        url = reverse("items:mage:update:wonder", kwargs={"pk": periapt.pk})
        data = wonder_form_data(self.client.get(url).context["form"])
        data["description"] = "A polished compass"

        response = self.client.post(url, data)

        self.assertEqual(response.status_code, 200)
        self.assertIn(
            "Current charges cannot exceed maximum charges",
            response.context["form"].non_field_errors(),
        )
        self.assertFalse(
            any(
                message.level == messages.SUCCESS
                for message in messages.get_messages(response.wsgi_request)
            )
        )
        periapt.refresh_from_db()
        self.assertEqual(periapt.description, "A compass")


class TestWonderFormTemplateJS(TestCase):
    """Test that wonder form template includes required JavaScript functionality."""

    def test_form_include_has_toggle_effect_fields(self):
        """The form loads the static asset containing its effect-field toggle."""
        template = loader.get_template("items/mage/wonder/form_include.html")
        template_source = template.template.source

        self.assertIn("{% static 'items/js/wonder-form.js' %}", template_source)
        script = Path(finders.find("items/js/wonder-form.js")).read_text(encoding="utf-8")
        self.assertIn("function toggleEffectFields", script)

    def test_form_include_has_init_wonder_form(self):
        """The static asset initializes the form when the DOM is ready."""
        script = Path(finders.find("items/js/wonder-form.js")).read_text(encoding="utf-8")
        self.assertIn("function initWonderForm", script)
        self.assertIn("document.addEventListener('DOMContentLoaded', initWonderForm)", script)
