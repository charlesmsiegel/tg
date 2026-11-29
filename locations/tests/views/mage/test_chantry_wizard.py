"""The chantry URL routes an unfinished chantry's editor into the creation wizard."""

from html.parser import HTMLParser
from unittest.mock import patch

from django.contrib.messages import get_messages
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from characters.models.core.background_block import Background
from characters.models.mage.effect import Effect
from characters.models.mage.focus import Practice
from characters.models.mage.mtahuman import MtAHuman
from characters.models.mage.resonance import Resonance
from locations.forms.mage.chantry import ChantryEffectsForm, ChantryPointForm
from locations.models.mage.chantry import Chantry, ChantryBackgroundRating
from locations.models.mage.library import Library
from locations.models.mage.node import Node
from locations.tests.views.mage.chantry_fixtures import add_chantry_actors, submitted_values


class RefundMarkup(HTMLParser):
    def __init__(self, response):
        super().__init__()
        self.forms = []
        self.buttons = []
        self.inputs = []
        self.open_forms = []
        self.feed(response.content.decode(response.charset))

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "form":
            form_id = attrs.get("id", "")
            if form_id.startswith("chantry-remove-"):
                self.forms.append(
                    (form_id, attrs.get("action"), attrs.get("method"), not self.open_forms)
                )
            self.open_forms.append(form_id)
        elif tag == "button" and attrs.get("form", "").startswith("chantry-remove-"):
            self.buttons.append(
                (attrs["form"], attrs.get("type"), attrs.get("name"), attrs.get("value"))
            )
        elif (
            tag == "input" and self.open_forms and self.open_forms[-1].startswith("chantry-remove-")
        ):
            self.inputs.append((self.open_forms[-1], attrs.get("name"), bool(attrs.get("value"))))

    def handle_endtag(self, tag):
        if tag == "form":
            self.open_forms.pop()


class ChantryRoutingTests(TestCase):
    def setUp(self):
        add_chantry_actors(self)
        self.chantry = Chantry.objects.create(
            name="Routed", owner=self.player, chronicle=self.chronicle, total_points=10
        )
        self.url = self.chantry.get_absolute_url()

    def set_state(self, status, creation_status):
        Chantry.objects.filter(pk=self.chantry.pk).update(
            status=status, creation_status=creation_status
        )

    def test_owner_of_a_draft_gets_the_step_for_its_creation_status(self):
        self.client.force_login(self.player)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "locations/mage/chantry/locgen.html")
        self.assertTemplateUsed(response, "locations/mage/chantry/point_spend_form.html")
        self.set_state("Un", 2)
        self.assertTemplateUsed(
            self.client.get(self.url), "locations/mage/chantry/effects_form.html"
        )

    def test_returned_chantry_re_enters_the_wizard(self):
        self.set_state("Rev", 1)
        self.client.force_login(self.player)
        self.assertTemplateUsed(
            self.client.get(self.url), "locations/mage/chantry/point_spend_form.html"
        )

    def test_finished_draft_shows_the_detail_page(self):
        self.set_state("Un", 7)
        self.client.force_login(self.player)
        self.assertTemplateUsed(self.client.get(self.url), "locations/mage/chantry/detail.html")

    def test_submitted_and_approved_chantries_show_the_detail_page(self):
        self.client.force_login(self.player)
        for status in ("Sub", "App"):
            with self.subTest(status=status):
                self.set_state(status, 1)
                response = self.client.get(self.url)
                self.assertTemplateUsed(response, "locations/mage/chantry/detail.html")
                self.assertTemplateNotUsed(response, "locations/mage/chantry/locgen.html")

    def test_unrelated_storyteller_cannot_read_or_post_private_draft(self):
        self.client.force_login(self.other_st)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 404)
        self.assertTemplateNotUsed(response, "core/public_object_detail.html")
        self.assertTemplateNotUsed(response, "locations/mage/chantry/locgen.html")
        self.assertEqual(self.client.post(self.url, {}).status_code, 404)
        self.assertEqual(self.client.post(self.url, {"wizard_step": "2"}).status_code, 404)
        self.chantry.refresh_from_db()
        self.assertEqual(self.chantry.creation_status, 1)


class ChantryBackgroundStepTests(TestCase):
    """Steps 3-6 detail the chantry's Node, Library, Allies and Sanctum backgrounds."""

    def setUp(self):
        add_chantry_actors(self)
        self.chantry = Chantry.objects.create(
            name="Stepped", owner=self.player, chronicle=self.chronicle, total_points=10
        )
        self.url = self.chantry.get_absolute_url()
        self.client.force_login(self.player)

    def at_step(self, creation_status, background=None, rating=2):
        Chantry.objects.filter(pk=self.chantry.pk).update(
            status="Un", creation_status=creation_status
        )
        if background is None:
            return None
        bg, _ = Background.objects.get_or_create(
            property_name=background, defaults={"name": background.title()}
        )
        return ChantryBackgroundRating.objects.create(
            chantry=self.chantry, bg=bg, rating=rating, complete=False
        )

    def test_each_step_renders_its_form(self):
        steps = {
            3: ("node", 'name="resonance-TOTAL_FORMS"'),
            4: ("library", 'name="faction"'),
            5: ("allies", 'name="npc_type"'),
            6: ("sanctum", 'name="reality_zone-TOTAL_FORMS"'),
        }
        for creation_status, (background, control) in steps.items():
            with self.subTest(background=background):
                self.at_step(creation_status, background)
                response = self.client.get(self.url)
                self.assertEqual(response.status_code, 200)
                self.assertTemplateUsed(response, "locations/mage/chantry/locgen.html")
                self.assertContains(response, control)
                self.assertNotContains(response, 'class="tl-content tl-legacy"')

    def test_detailing_the_last_ally_moves_to_the_next_step(self):
        rating = self.at_step(5, "allies")
        response = self.client.post(
            self.url, {"npc_type": "mtahuman", "name": "Doorkeeper", "rank": 2}
        )
        self.assertEqual(response.status_code, 302)
        ally = MtAHuman.objects.get(name="Doorkeeper")
        self.assertEqual((ally.owner, ally.chronicle), (self.player, self.chronicle))
        rating.refresh_from_db()
        self.assertTrue(rating.complete)
        self.assertEqual(rating.linked_object, ally)
        self.chantry.refresh_from_db()
        self.assertEqual(self.chantry.creation_status, 6)

    def test_node_step_attaches_the_node_to_the_chantry(self):
        """U24: the detailed node joins chantry.nodes, so has_node() and refunds see it."""
        Resonance.objects.create(name="Dynamic", entropy=True)
        practice1 = Practice.objects.create(name="High Ritual Magick")
        practice2 = Practice.objects.create(name="Chaos Magick")
        rating = self.at_step(3, "node", rating=1)
        response = self.client.post(
            self.url,
            {
                "name": "Chantry Well",
                "description": "",
                "rank": 1,
                "ratio": 0,
                "size": 0,
                "quintessence_form": "Light",
                "tass_form": "Dew",
                "gauntlet": 5,
                "shroud": 5,
                "dimension_barrier": 5,
                "resonance-TOTAL_FORMS": "1",
                "resonance-INITIAL_FORMS": "0",
                "resonance-0-resonance": "Dynamic",
                "resonance-0-rating": "1",
                "merit_flaw-TOTAL_FORMS": "0",
                "merit_flaw-INITIAL_FORMS": "0",
                "reality_zone-TOTAL_FORMS": "2",
                "reality_zone-INITIAL_FORMS": "0",
                "reality_zone-0-practice": str(practice1.pk),
                "reality_zone-0-rating": "1",
                "reality_zone-1-practice": str(practice2.pk),
                "reality_zone-1-rating": "-1",
            },
        )
        self.assertEqual(response.status_code, 302)
        node = Node.objects.get(name="Chantry Well")
        self.assertEqual((node.owner, node.chronicle), (self.player, self.chronicle))
        self.assertEqual(list(self.chantry.nodes.all()), [node])
        rating.refresh_from_db()
        self.assertEqual(rating.linked_object, node)
        self.assertTrue(self.chantry.has_node())

    def test_library_step_sets_the_chantry_library(self):
        """U24: the detailed library becomes chantry_library and sits inside the chantry."""
        self.at_step(4, "library", rating=1)
        with patch.object(Library, "random_book") as random_book:
            response = self.client.post(self.url, {"name": "Chantry Stacks", "rank": 1})
        self.assertEqual(response.status_code, 302)
        library = Library.objects.get(name="Chantry Stacks")
        random_book.assert_called_once()
        self.assertEqual(library.owner, self.player)
        self.chantry.refresh_from_db()
        self.assertEqual(self.chantry.chantry_library, library)
        self.assertIn(self.chantry, library.contained_within.all())
        self.assertEqual(self.chantry.creation_status, 5)

    def test_a_step_with_nothing_to_detail_offers_continue(self):
        self.at_step(3)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'name="resonance-TOTAL_FORMS"')
        self.assertContains(response, "Continue")
        self.chantry.refresh_from_db()
        self.assertEqual(self.chantry.creation_status, 3)
        self.assertEqual(self.client.post(self.url, {}).status_code, 302)
        self.chantry.refresh_from_db()
        self.assertEqual(self.chantry.creation_status, 4)

    def rendered_wizard_step(self, expected):
        page = self.client.get(self.url)
        self.assertTemplateUsed(page, "locations/mage/chantry/locgen.html")
        markers = submitted_values(page).get("wizard_step")
        self.assertEqual(markers, [str(expected)])
        return {"wizard_step": markers[0]}

    def test_replayed_continue_advances_only_the_rendered_step(self):
        for step in (2, 3):
            with self.subTest(step=step):
                self.at_step(step)
                original = self.rendered_wizard_step(step)
                for _ in range(2):
                    response = self.client.post(self.url, original)
                    self.assertRedirects(response, self.url, fetch_redirect_response=False)
                    self.chantry.refresh_from_db()
                    self.assertEqual(self.chantry.creation_status, step + 1)

                fresh = self.rendered_wizard_step(step + 1)
                response = self.client.post(self.url, fresh)
                self.assertRedirects(response, self.url, fetch_redirect_response=False)
                self.chantry.refresh_from_db()
                self.assertEqual(self.chantry.creation_status, step + 2)

    def test_malformed_wizard_step_does_not_advance(self):
        self.at_step(3)

        response = self.client.post(self.url, {"wizard_step": "not-a-step"})

        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        self.chantry.refresh_from_db()
        self.assertEqual(self.chantry.creation_status, 3)

    def test_replayed_ally_submission_does_not_detail_the_next_rating(self):
        ratings = [self.at_step(5, "allies", rating=1) for _ in range(2)]
        page = self.client.get(self.url)
        values = submitted_values(page)
        self.assertEqual(values.get("wizard_step"), ["5"])
        selected = values.get("wizard_rating")
        self.assertEqual(len(selected or []), 1)
        first_id = int(selected[0])
        first, next_rating = sorted(ratings, key=lambda rating: rating.pk != first_id)
        self.assertEqual(first.pk, first_id)
        data = {
            "wizard_step": "5",
            "wizard_rating": selected[0],
            "npc_type": "mtahuman",
            "name": "First Ally",
            "rank": 1,
        }

        for _ in range(2):
            response = self.client.post(self.url, data)
            self.assertRedirects(response, self.url, fetch_redirect_response=False)
            self.chantry.refresh_from_db()
            first.refresh_from_db()
            next_rating.refresh_from_db()
            self.assertEqual(self.chantry.creation_status, 5)
            self.assertTrue(first.complete)
            self.assertFalse(next_rating.complete)
            self.assertIsNone(next_rating.linked_object)
            self.assertEqual(MtAHuman.objects.filter(name="First Ally").count(), 1)

        fresh = submitted_values(self.client.get(self.url))["wizard_rating"]
        self.assertEqual(fresh, [str(next_rating.pk)])
        response = self.client.post(
            self.url, {**data, "wizard_rating": fresh[0], "name": "Next Ally"}
        )
        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        next_rating.refresh_from_db()
        self.assertTrue(next_rating.complete)
        self.chantry.refresh_from_db()
        self.assertEqual(self.chantry.creation_status, 6)


class ChantryPurchaseStepTests(TestCase):
    """Steps 1-2 handle purchases and refunds through the routed wizard."""

    def setUp(self):
        add_chantry_actors(self)
        self.chantry = Chantry.objects.create(
            name="Bought", owner=self.player, chronicle=self.chronicle, total_points=10
        )
        self.url = self.chantry.get_absolute_url()
        self.allies, _ = Background.objects.get_or_create(
            property_name="allies", defaults={"name": "Allies"}
        )
        self.client.force_login(self.player)

    def at_step(self, creation_status, *, status="Un", **fields):
        Chantry.objects.filter(pk=self.chantry.pk).update(
            status=status, creation_status=creation_status, **fields
        )

    def background_post(self):
        return {
            "category": "New Background",
            "example": str(self.allies.pk),
            "note": "",
            "display_alt_name": "",
        }

    def refund_url(self, purchase):
        return reverse(f"locations:mage:update:chantry_remove_{purchase}", args=[self.chantry.pk])

    def test_wizard_buttons_submit_only_the_refundable_row_to_its_own_form(self):
        self.at_step(1, chantry_type="library", integrated_effects_score=2)
        library = Background.objects.create(name="Library", property_name="library")
        arcane = Background.objects.create(name="Arcane", property_name="arcane")
        self.chantry.backgrounds.create(bg=library, rating=3)
        paid_rows = [
            self.chantry.backgrounds.create(bg=bg, rating=1) for bg in (self.allies, arcane)
        ]
        effect = Effect.objects.create(name="Refundable Light", forces=1)
        self.chantry.integrated_effects.add(effect)
        for step, refunds in (
            (
                1,
                {
                    "background": [("rating", str(row.pk)) for row in paid_rows],
                    "ie_dot": [("ie", "1")],
                },
            ),
            (2, {"effect": [("effect", str(effect.pk))], "ie_dot": [("ie", "1")]}),
        ):
            with self.subTest(step=step):
                self.at_step(step)
                page = self.client.get(self.url)
                self.assertContains(page, "Library")
                markup = RefundMarkup(page)
                expected_forms, expected_buttons, expected_inputs = [], [], []
                for purchase, payloads in refunds.items():
                    form_id = f"chantry-remove-{purchase.replace('_', '-')}"
                    expected_forms.append((form_id, self.refund_url(purchase), "post", True))
                    expected_buttons.extend(
                        (form_id, "submit", name, value) for name, value in payloads
                    )
                    expected_inputs.append((form_id, "csrfmiddlewaretoken", True))
                self.assertCountEqual(markup.forms, expected_forms)
                self.assertCountEqual(markup.buttons, expected_buttons)
                self.assertCountEqual(markup.inputs, expected_inputs)

    def test_maxed_backgrounds_can_advance_with_two_points_left(self):
        self.at_step(1, total_points=32, integrated_effects_score=10)
        self.chantry.backgrounds.create(bg=self.allies, rating=5)
        self.chantry.refresh_from_db()
        self.assertEqual(self.chantry.points, 2)

        for data in ({}, {"category": "-----"}):
            with self.subTest(data=data):
                self.at_step(1)
                response = self.client.post(self.url, data)
                self.assertRedirects(response, self.url, fetch_redirect_response=False)
                self.chantry.refresh_from_db()
                self.assertEqual((self.chantry.creation_status, self.chantry.points), (2, 2))

    def test_replayed_purchase_at_the_cap_re_renders_instead_of_advancing(self):
        self.at_step(1, total_points=32, integrated_effects_score=10)
        rating = self.chantry.backgrounds.create(bg=self.allies, rating=4)
        purchase = {**self.background_post(), "category": "Existing Background"}
        response = self.client.post(self.url, purchase)
        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        rating.refresh_from_db()
        self.chantry.refresh_from_db()
        self.assertEqual(
            (self.chantry.creation_status, rating.rating, self.chantry.points), (1, 5, 2)
        )

        replay = self.client.post(self.url, purchase)

        self.assertContains(replay, "Select a valid choice.")
        rating.refresh_from_db()
        self.chantry.refresh_from_db()
        self.assertEqual(
            (self.chantry.creation_status, rating.rating, self.chantry.points), (1, 5, 2)
        )

    def test_replayed_effect_purchase_with_no_ie_points_stays_on_the_effect_step(self):
        self.at_step(2, integrated_effects_score=1)
        effect = Effect.objects.create(
            name="Four-sphere Light", forces=1, matter=1, life=1, prime=1
        )
        purchase = {"select": effect.pk}
        response = self.client.post(self.url, purchase)
        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        self.chantry.refresh_from_db()
        self.assertEqual((self.chantry.creation_status, self.chantry.current_ie_points()), (2, 0))

        replay = self.client.post(self.url, purchase)

        self.assertContains(replay, "Select a valid choice.")
        self.chantry.refresh_from_db()
        self.assertEqual(list(self.chantry.integrated_effects.all()), [effect])
        self.assertEqual((self.chantry.creation_status, self.chantry.current_ie_points()), (2, 0))

        custom = self.client.post(
            self.url, {"select_or_create": "on", "name": "Over-budget Effect", "forces": 1}
        )
        self.assertEqual(custom.status_code, 200)
        self.assertFalse(Effect.objects.filter(name="Over-budget Effect").exists())
        self.chantry.refresh_from_db()
        self.assertEqual((self.chantry.creation_status, self.chantry.current_ie_points()), (2, 0))

    def test_replayed_background_continue_does_not_skip_the_effect_step(self):
        self.at_step(1, status="Rev", total_points=2, integrated_effects_score=1)
        effect = Effect.objects.create(name="Existing Light", forces=1, matter=1, life=1, prime=1)
        self.chantry.integrated_effects.add(effect)
        continue_post = {"category": "-----"}
        response = self.client.post(self.url, continue_post)
        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        self.chantry.refresh_from_db()
        self.assertEqual((self.chantry.creation_status, self.chantry.current_ie_points()), (2, 0))

        replay = self.client.post(self.url, continue_post)

        self.assertIn(replay.status_code, (200, 302))
        self.chantry.refresh_from_db()
        self.assertEqual((self.chantry.creation_status, self.chantry.current_ie_points()), (2, 0))
        self.assertEqual(list(self.chantry.integrated_effects.all()), [effect])

    def test_paid_background_refund_restores_points_and_removes_the_last_dot(self):
        response = self.client.post(self.url, self.background_post())
        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        rating = self.chantry.backgrounds.get(bg=self.allies)
        self.chantry.refresh_from_db()
        self.assertEqual((rating.rating, self.chantry.points), (1, 8))

        response = self.client.post(self.refund_url("background"), {"rating": rating.pk})

        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        self.assertFalse(self.chantry.backgrounds.filter(pk=rating.pk).exists())
        self.chantry.refresh_from_db()
        self.assertEqual((self.chantry.creation_status, self.chantry.points), (1, 10))

    def test_free_library_refund_reports_the_service_refusal(self):
        self.at_step(1, chantry_type="library")
        library, _ = Background.objects.get_or_create(
            property_name="library", defaults={"name": "Library"}
        )
        rating = self.chantry.backgrounds.create(bg=library, rating=3)

        response = self.client.post(self.refund_url("background"), {"rating": rating.pk})

        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        self.assertIn(
            "The first 3 Library dots are free and cannot be removed.",
            [str(message) for message in get_messages(response.wsgi_request)],
        )
        rating.refresh_from_db()
        self.assertEqual(rating.rating, 3)
        self.chantry.refresh_from_db()
        self.assertEqual(self.chantry.points, 10)

    def test_ie_dot_refund_from_the_effect_step_rewinds_a_returned_chantry(self):
        self.at_step(2, status="Rev", integrated_effects_score=1)
        self.chantry.refresh_from_db()
        self.assertEqual(self.chantry.points, 8)

        response = self.client.post(self.refund_url("ie_dot"), {"ie": "1"})

        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        self.chantry.refresh_from_db()
        self.assertEqual(self.chantry.status, "Rev")
        self.assertEqual(self.chantry.integrated_effects_score, 0)
        self.assertEqual((self.chantry.creation_status, self.chantry.points), (1, 10))

    def test_created_effect_can_be_refunded_without_deleting_it(self):
        self.at_step(2, integrated_effects_score=1)
        self.chantry.refresh_from_db()
        starting_ie_points = self.chantry.current_ie_points()
        data = dict.fromkeys(
            ("correspondence", "time", "spirit", "matter", "life", "entropy", "mind", "prime"), 0
        )
        data.update(select_or_create="on", name="Custom Light", forces=1)

        response = self.client.post(self.url, data)

        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        effect = self.chantry.integrated_effects.get(name="Custom Light")
        self.assertLess(self.chantry.current_ie_points(), starting_ie_points)

        response = self.client.post(self.refund_url("effect"), {"effect": effect.pk})

        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        self.assertTrue(Effect.objects.filter(pk=effect.pk).exists())
        self.assertFalse(self.chantry.integrated_effects.filter(pk=effect.pk).exists())
        self.chantry.refresh_from_db()
        self.assertEqual(self.chantry.current_ie_points(), starting_ie_points)
        self.assertEqual(self.chantry.creation_status, 2)

    def test_refunds_cannot_change_another_chantrys_rating_or_effect(self):
        other = Chantry.objects.create(
            name="Other purchase owner",
            owner=self.player,
            chronicle=self.chronicle,
            total_points=10,
        )
        rating = other.backgrounds.create(bg=self.allies, rating=1)
        effect = Effect.objects.create(name="Unrelated Bolt", forces=1)
        other.integrated_effects.add(effect)

        background = self.client.post(self.refund_url("background"), {"rating": rating.pk})
        self.assertRedirects(background, self.url, fetch_redirect_response=False)
        self.at_step(2, integrated_effects_score=1)
        effect_removal = self.client.post(self.refund_url("effect"), {"effect": effect.pk})
        self.assertRedirects(effect_removal, self.url, fetch_redirect_response=False)

        rating.refresh_from_db()
        self.assertEqual((rating.chantry_id, rating.rating), (other.pk, 1))
        self.assertTrue(other.integrated_effects.filter(pk=effect.pk).exists())

    def test_refunds_require_the_matching_payload_without_other_purchase_fields(self):
        rating = self.chantry.backgrounds.create(bg=self.allies, rating=1)
        effect = Effect.objects.create(name="Mixed Bolt", forces=1)
        self.chantry.integrated_effects.add(effect)
        mixed = {"rating": rating.pk, "ie": "1", "effect": effect.pk}
        for purchase, step in (("background", 1), ("ie_dot", 1), ("effect", 2)):
            with self.subTest(purchase=purchase):
                self.at_step(step, integrated_effects_score=2)
                response = self.client.post(self.refund_url(purchase), mixed)
                self.assertRedirects(response, self.url, fetch_redirect_response=False)
                rating.refresh_from_db()
                self.assertEqual(rating.rating, 1)
                self.chantry.refresh_from_db()
                self.assertEqual(self.chantry.integrated_effects_score, 2)
                self.assertTrue(self.chantry.integrated_effects.filter(pk=effect.pk).exists())

    def test_refund_route_requires_post_login_and_full_edit_permission(self):
        rating = self.chantry.backgrounds.create(bg=self.allies, rating=1)
        effect = Effect.objects.create(name="Protected Bolt", forces=1)
        self.chantry.integrated_effects.add(effect)
        cases = (
            ("background", "background", 1, {"rating": rating.pk}),
            ("ie_dot", "ie-dot", 1, {"ie": "1"}),
            ("effect", "effect", 2, {"effect": effect.pk}),
        )
        for purchase, path, step, data in cases:
            with self.subTest(purchase=purchase):
                self.at_step(step, integrated_effects_score=1)
                url = self.refund_url(purchase)
                self.assertEqual(
                    url, f"/locations/mage/update/chantry/{self.chantry.pk}/remove-{path}/"
                )
                self.client.force_login(self.player)
                self.assertEqual(self.client.get(url).status_code, 405)
                self.client.logout()
                self.assertEqual(self.client.post(url, data).status_code, 401)
                self.client.force_login(self.other_st)
                self.assertEqual(self.client.post(url, data).status_code, 404)
                self.client.force_login(self.vampire_st)
                self.assertEqual(self.client.post(url, data).status_code, 403)
        self.assertTrue(self.chantry.backgrounds.filter(pk=rating.pk, rating=1).exists())
        self.assertTrue(self.chantry.integrated_effects.filter(pk=effect.pk).exists())
        self.chantry.refresh_from_db()
        self.assertEqual(self.chantry.integrated_effects_score, 1)

    def test_refund_disallows_closed_status_and_the_wrong_wizard_step(self):
        rating = self.chantry.backgrounds.create(bg=self.allies, rating=1)
        effect = Effect.objects.create(name="Stage Bolt", forces=1)
        self.chantry.integrated_effects.add(effect)
        cases = (
            ("background", 1, 2, {"rating": rating.pk}),
            ("ie_dot", 1, 3, {"ie": "1"}),
            ("effect", 2, 1, {"effect": effect.pk}),
        )
        for purchase, valid_step, wrong_step, data in cases:
            for status, step in (("Sub", valid_step), ("App", valid_step), ("Un", wrong_step)):
                with self.subTest(purchase=purchase, status=status, step=step):
                    self.at_step(step, status=status, integrated_effects_score=1)
                    response = self.client.post(self.refund_url(purchase), data)
                    self.assertEqual(response.status_code, 403)
        self.assertTrue(self.chantry.backgrounds.filter(pk=rating.pk, rating=1).exists())
        self.assertTrue(self.chantry.integrated_effects.filter(pk=effect.pk).exists())
        self.chantry.refresh_from_db()
        self.assertEqual(self.chantry.integrated_effects_score, 1)

    def test_background_purchase_refused_by_the_service_re_renders_the_step(self):
        self.at_step(1)
        with patch(
            "locations.forms.mage.chantry.chantry_points.buy_background_dot",
            side_effect=ValidationError("gone"),
        ):
            response = self.client.post(self.url, self.background_post())
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "locations/mage/chantry/point_spend_form.html")
        self.assertContains(response, "gone")
        self.assertFalse(self.chantry.backgrounds.exists())

    def test_ie_purchase_refused_by_the_service_re_renders_the_step(self):
        self.at_step(1)
        with patch(
            "locations.forms.mage.chantry.chantry_points.buy_ie_dot",
            side_effect=ValidationError("gone"),
        ):
            response = self.client.post(
                self.url, {"category": "Integrated Effects", "example": "", "note": ""}
            )
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "locations/mage/chantry/point_spend_form.html")
        self.assertContains(response, "gone")
        self.chantry.refresh_from_db()
        self.assertEqual(self.chantry.integrated_effects_score, 0)

    def test_losing_the_race_for_the_last_points_re_renders_the_step(self):
        """A double click on Buy: the points go between validation and the lock."""
        self.at_step(1)
        original_clean = ChantryPointForm.clean

        def clean_then_lose_the_points(form):
            cleaned_data = original_clean(form)
            Chantry.objects.filter(pk=form.object.pk).update(total_points=0)
            return cleaned_data

        with patch.object(ChantryPointForm, "clean", clean_then_lose_the_points):
            response = self.client.post(self.url, self.background_post())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Allies costs 2 points; 0 remain.")
        self.assertFalse(self.chantry.backgrounds.exists())

    def test_effect_save_refused_re_renders_the_step(self):
        self.at_step(2, integrated_effects_score=1)
        effect = Effect.objects.create(name="Bolt", forces=1)
        with patch.object(ChantryEffectsForm, "save", side_effect=ValidationError("gone")):
            response = self.client.post(self.url, {"select": str(effect.pk)})
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "locations/mage/chantry/effects_form.html")
        self.assertContains(response, "gone")
        self.assertFalse(self.chantry.integrated_effects.exists())

    def test_effect_step_adds_the_chosen_effect(self):
        self.at_step(2, integrated_effects_score=1)
        effect = Effect.objects.create(name="Bolt", forces=1)
        response = self.client.post(self.url, {"select": str(effect.pk)})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(list(self.chantry.integrated_effects.all()), [effect])

    def test_steps_for_a_deleted_chantry_are_404(self):
        for step, data in ((1, self.background_post()), (2, {"select": "1"})):
            with self.subTest(step=step):
                self.at_step(step, integrated_effects_score=1)
                pk = self.chantry.pk
                Chantry.objects.filter(pk=pk).delete()
                self.assertEqual(self.client.get(self.url).status_code, 404)
                self.assertEqual(self.client.post(self.url, data).status_code, 404)
                self.chantry = Chantry.objects.create(
                    name="Bought", owner=self.player, chronicle=self.chronicle, total_points=10
                )
                self.url = self.chantry.get_absolute_url()

    def test_the_forms_use_the_chantry_the_view_resolved(self):
        """The step views hand the forms their instance; nothing refetches it."""
        self.at_step(1)
        with patch.object(Chantry.objects, "get", side_effect=AssertionError("refetched")):
            self.assertEqual(self.client.get(self.url).status_code, 200)
        self.at_step(2, integrated_effects_score=1)
        with patch.object(Chantry.objects, "get", side_effect=AssertionError("refetched")):
            self.assertEqual(self.client.get(self.url).status_code, 200)
