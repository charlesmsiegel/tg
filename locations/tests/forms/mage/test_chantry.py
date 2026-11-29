"""
Tests for Chantry forms.

Tests cover:
- ChantryPointForm: Adding backgrounds and integrated effects
- ChantryEffectsForm: Selecting integrated effects for chantry
- ChantryCreateForm: Creating new chantries
- ChantrySelectOrCreateForm: Selecting existing or creating new chantry
"""

from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.http import QueryDict
from django.template.loader import render_to_string
from django.test import TestCase

from characters.models.core.background_block import Background
from characters.models.mage.effect import Effect
from characters.models.mage.mage import Mage
from characters.tests.utils import mage_setup
from game.models import Chronicle
from locations.forms.mage.chantry import (
    ChantryCreateForm,
    ChantryEffectsForm,
    ChantryPointForm,
    ChantryRemoveForm,
    ChantrySelectOrCreateForm,
)
from locations.models.mage.chantry import Chantry, ChantryBackgroundRating


class TestChantryPointFormSetup(TestCase):
    """Shared setup for ChantryPointForm tests."""

    @classmethod
    def setUpTestData(cls):
        """Create test data for ChantryPointForm tests."""
        mage_setup()
        cls.chantry = Chantry.objects.create(name="Test Chantry", total_points=20)
        cls.background = Background.objects.get(property_name="allies")


class TestChantryPointFormBasics(TestChantryPointFormSetup):
    """Test basic ChantryPointForm structure and fields."""

    def test_form_has_required_fields(self):
        """Test that form has all required fields."""
        form = ChantryPointForm(chantry=self.chantry)

        self.assertIn("category", form.fields)
        self.assertIn("example", form.fields)
        self.assertIn("note", form.fields)
        self.assertIn("display_alt_name", form.fields)

    def test_category_choices_include_integrated_effects(self):
        """Test that category includes Integrated Effects option."""
        form = ChantryPointForm(chantry=self.chantry)

        category_values = [choice[0] for choice in form.fields["category"].choices]

        self.assertIn("Integrated Effects", category_values)
        self.assertIn("New Background", category_values)

    def test_category_excludes_existing_background_when_no_backgrounds(self):
        """Test that Existing Background is excluded when chantry has no backgrounds."""
        form = ChantryPointForm(chantry=self.chantry)

        category_values = [choice[0] for choice in form.fields["category"].choices]

        self.assertNotIn("Existing Background", category_values)

    def test_category_includes_existing_background_when_has_backgrounds(self):
        """Test that Existing Background is included when chantry has backgrounds."""
        ChantryBackgroundRating.objects.create(bg=self.background, chantry=self.chantry, rating=1)
        form = ChantryPointForm(chantry=self.chantry)

        category_values = [choice[0] for choice in form.fields["category"].choices]

        self.assertIn("Existing Background", category_values)

    def test_integrated_effects_excluded_at_max(self):
        """Test that Integrated Effects is excluded when score is at 10."""
        self.chantry.integrated_effects_score = 10
        self.chantry.save()

        form = ChantryPointForm(chantry=self.chantry)

        category_values = [choice[0] for choice in form.fields["category"].choices]

        self.assertNotIn("Integrated Effects", category_values)

    def test_form_keeps_the_given_chantry(self):
        """The view's instance is used as is; the form never refetches it."""
        with patch.object(Chantry.objects, "get", side_effect=AssertionError("refetched")):
            form = ChantryPointForm(chantry=self.chantry)
        self.assertIs(form.object, self.chantry)


class TestChantryPointFormVisibility(TestChantryPointFormSetup):
    """U24: the category decides which of example / note / alternate name show."""

    def test_visibility_follows_category(self):
        form = ChantryPointForm(chantry=self.chantry)
        cases = {
            "-----": (False, False, False),
            "Integrated Effects": (False, False, False),
            "New Background": (True, True, True),
            "Existing Background": (True, False, False),
        }
        for category, expected in cases.items():
            with self.subTest(category=category):
                visible = form.field_visibility({"category": category})
                self.assertEqual(
                    (visible["example"], visible["note"], visible["display_alt_name"]),
                    expected,
                )

    def test_rules_render_for_the_browser(self):
        form = ChantryPointForm(chantry=self.chantry)
        self.assertIn("data-conditional-rules", str(form.conditional_js()))
        self.assertIn("widgets/conditional.js", str(form.media))


class TestChantryPointFormValidation(TestChantryPointFormSetup):
    """Test ChantryPointForm validation logic."""

    def test_clean_requires_example_for_new_background(self):
        """Test that New Background requires an example to be selected."""
        form_data = {
            "category": "New Background",
            "example": "",
            "note": "",
            "display_alt_name": False,
        }

        form = ChantryPointForm(data=form_data, chantry=self.chantry)

        self.assertFalse(form.is_valid())

    def test_clean_requires_example_for_existing_background(self):
        """Test that Existing Background requires an example to be selected."""
        ChantryBackgroundRating.objects.create(bg=self.background, chantry=self.chantry, rating=1)

        form_data = {
            "category": "Existing Background",
            "example": "",
            "note": "",
            "display_alt_name": False,
        }

        form = ChantryPointForm(data=form_data, chantry=self.chantry)

        self.assertFalse(form.is_valid())

    def test_valid_integrated_effects_selection(self):
        """Test that Integrated Effects selection is valid."""
        form_data = {
            "category": "Integrated Effects",
            "example": "",
            "note": "",
            "display_alt_name": False,
        }

        form = ChantryPointForm(data=form_data, chantry=self.chantry)

        self.assertTrue(form.is_valid())


class TestChantryPointFormSave(TestChantryPointFormSetup):
    """Test ChantryPointForm save logic."""

    def test_save_integrated_effects_increases_score(self):
        """Test that saving Integrated Effects increases the score."""
        initial_score = self.chantry.integrated_effects_score

        form_data = {
            "category": "Integrated Effects",
            "example": "",
            "note": "",
            "display_alt_name": False,
        }

        form = ChantryPointForm(data=form_data, chantry=self.chantry)
        self.assertTrue(form.is_valid())
        form.save()

        self.chantry.refresh_from_db()
        self.assertEqual(self.chantry.integrated_effects_score, initial_score + 1)

    def test_save_new_background_creates_rating(self):
        """Test that saving New Background creates a ChantryBackgroundRating."""
        initial_count = ChantryBackgroundRating.objects.count()

        form_data = {
            "category": "New Background",
            "example": str(self.background.pk),
            "note": "Test Note",
            "display_alt_name": False,
        }

        form = ChantryPointForm(data=form_data, chantry=self.chantry)
        self.assertTrue(form.is_valid())
        form.save()

        self.assertEqual(ChantryBackgroundRating.objects.count(), initial_count + 1)

    def test_save_existing_background_increases_rating(self):
        """Test that saving Existing Background increases the rating."""
        bg_rating = ChantryBackgroundRating.objects.create(
            bg=self.background, chantry=self.chantry, rating=1
        )

        form_data = {
            "category": "Existing Background",
            "example": str(bg_rating.pk),
            "note": "",
            "display_alt_name": False,
        }

        form = ChantryPointForm(data=form_data, chantry=self.chantry)
        self.assertTrue(form.is_valid())
        form.save()

        bg_rating.refresh_from_db()
        self.assertEqual(bg_rating.rating, 2)


class TestChantryEffectsFormSetup(TestCase):
    """Shared setup for ChantryEffectsForm tests."""

    @classmethod
    def setUpTestData(cls):
        """Create test data for ChantryEffectsForm tests."""
        mage_setup()
        cls.chantry = Chantry.objects.create(
            name="Test Chantry", total_points=50, integrated_effects_score=3
        )
        cls.effect = Effect.objects.filter(max_sphere__lte=cls.chantry.rank).first()


class TestChantryEffectsFormBasics(TestChantryEffectsFormSetup):
    """Test basic ChantryEffectsForm structure and fields."""

    def test_form_has_select_field(self):
        """Test that form has a select field."""
        form = ChantryEffectsForm(chantry=self.chantry)

        self.assertIn("select", form.fields)

    def test_queryset_excludes_existing_effects(self):
        """Test that queryset excludes effects already in chantry."""
        if self.effect:
            self.chantry.integrated_effects.add(self.effect)

            form = ChantryEffectsForm(chantry=self.chantry)

            self.assertNotIn(self.effect, form.fields["select"].queryset)

    def test_queryset_respects_rank_limit(self):
        """Test that queryset only includes effects within rank limit."""
        form = ChantryEffectsForm(chantry=self.chantry)

        for effect in form.fields["select"].queryset:
            self.assertLessEqual(effect.max_sphere, self.chantry.rank)

    def test_form_keeps_the_given_chantry(self):
        with patch.object(Chantry.objects, "get", side_effect=AssertionError("refetched")):
            form = ChantryEffectsForm(chantry=self.chantry)
        self.assertIs(form.object, self.chantry)


class TestChantryEffectsFormSave(TestChantryEffectsFormSetup):
    """Test ChantryEffectsForm save logic."""

    def test_save_adds_effect_to_chantry(self):
        """Test that saving adds the effect to chantry's integrated effects."""
        if self.effect:
            form_data = {
                "select_or_create": False,
                "select": str(self.effect.pk),
            }

            form = ChantryEffectsForm(data=form_data, chantry=self.chantry)
            if form.is_valid():
                form.save()
                self.assertIn(self.effect, self.chantry.integrated_effects.all())


class TestChantryCreateFormSetup(TestCase):
    """Shared setup for ChantryCreateForm tests."""

    @classmethod
    def setUpTestData(cls):
        """Create test data for ChantryCreateForm tests."""
        mage_setup()
        cls.chronicle = Chronicle.objects.create(name="Test Chronicle")


class TestChantryCreateFormBasics(TestChantryCreateFormSetup):
    """Test basic ChantryCreateForm structure and fields."""

    def test_form_has_required_fields(self):
        """Test that form has all required fields."""
        form = ChantryCreateForm()

        self.assertIn("name", form.fields)
        self.assertIn("chronicle", form.fields)
        self.assertIn("contained_within", form.fields)
        self.assertIn("description", form.fields)
        self.assertIn("faction", form.fields)
        self.assertIn("leadership_type", form.fields)
        self.assertIn("season", form.fields)
        self.assertIn("chantry_type", form.fields)
        self.assertIn("total_points", form.fields)

    def test_total_points_has_min_value(self):
        """Test that total_points has minimum value of 0."""
        form = ChantryCreateForm()

        self.assertEqual(form.fields["total_points"].min_value, 0)

    def test_name_widget_has_placeholder(self):
        """Test that name field has placeholder text."""
        form = ChantryCreateForm()

        self.assertIn("placeholder", form.fields["name"].widget.attrs)

    def test_description_widget_has_placeholder(self):
        """Test that description field has placeholder text."""
        form = ChantryCreateForm()

        self.assertIn("placeholder", form.fields["description"].widget.attrs)


class TestChantryCreateFormValidation(TestChantryCreateFormSetup):
    """Test ChantryCreateForm validation logic."""

    def test_valid_form_data(self):
        """Test that form validates with valid data."""
        form_data = {
            "name": "Test Chantry",
            "chronicle": self.chronicle.pk,
            "description": "A test chantry",
            "total_points": 10,
            "leadership_type": "panel",
            "season": "spring",
            "chantry_type": "exploration",
            "gauntlet": 7,
            "shroud": 7,
            "dimension_barrier": 6,
        }

        form = ChantryCreateForm(data=form_data)

        self.assertTrue(form.is_valid(), f"Form errors: {form.errors}")

    def test_invalid_negative_total_points(self):
        """Test that negative total_points is invalid."""
        form_data = {
            "name": "Test Chantry",
            "total_points": -5,
            "gauntlet": 7,
            "shroud": 7,
            "dimension_barrier": 6,
        }

        form = ChantryCreateForm(data=form_data)

        self.assertFalse(form.is_valid())
        self.assertIn("total_points", form.errors)


class TestChantryCreateFormSave(TestChantryCreateFormSetup):
    """Test ChantryCreateForm save logic."""

    def test_save_creates_chantry(self):
        """Test that saving creates a new Chantry."""
        initial_count = Chantry.objects.count()

        form_data = {
            "name": "New Chantry",
            "description": "A new chantry",
            "total_points": 15,
            "gauntlet": 7,
            "shroud": 7,
            "dimension_barrier": 6,
        }

        form = ChantryCreateForm(data=form_data)
        self.assertTrue(form.is_valid(), f"Form errors: {form.errors}")
        chantry = form.save()

        self.assertEqual(Chantry.objects.count(), initial_count + 1)
        self.assertEqual(chantry.name, "New Chantry")
        self.assertEqual(chantry.total_points, 15)


class TestChantrySelectOrCreateFormSetup(TestCase):
    """Shared setup for ChantrySelectOrCreateForm tests.

    ``own_draft`` is joinable (the player's own unfinished chantry);
    ``existing_chantry`` is another player's approved chantry and is not.
    """

    @classmethod
    def setUpTestData(cls):
        """Create test data for ChantrySelectOrCreateForm tests."""
        mage_setup()
        cls.user = User.objects.create_user(username="testuser", password="password")
        cls.other = User.objects.create_user(username="other", password="password")
        cls.chronicle = Chronicle.objects.create(name="Test Chronicle")
        cls.character = Mage.objects.create(
            name="Test Mage", owner=cls.user, chronicle=cls.chronicle
        )
        cls.own_draft = Chantry.objects.create(
            name="Own Draft",
            owner=cls.user,
            chronicle=cls.chronicle,
            status="Un",
            total_points=20,
        )
        cls.existing_chantry = Chantry.objects.create(
            name="Existing Chantry",
            owner=cls.other,
            chronicle=cls.chronicle,
            status="App",
            total_points=20,
        )

    def joinable(self):
        return (
            ChantrySelectOrCreateForm(character=self.character, points=3)
            .fields["existing_chantry"]
            .queryset
        )


class TestChantrySelectOrCreateFormBasics(TestChantrySelectOrCreateFormSetup):
    """Test basic ChantrySelectOrCreateForm structure and fields."""

    def test_form_has_required_fields(self):
        """The form offers create/select and basics, but no points field."""
        form = ChantrySelectOrCreateForm(character=self.character, points=3)

        self.assertIn("select_or_create", form.fields)
        self.assertNotIn("create_new", form.fields)
        self.assertIn("existing_chantry", form.fields)
        self.assertIn("name", form.fields)
        self.assertIn("description", form.fields)
        self.assertNotIn("total_points", form.fields)
        self.assertNotIn("chronicle", form.fields)

    def test_existing_chantry_queryset_filtered_by_chronicle(self):
        """A draft of the player's own in another chronicle is not offered."""
        other_chronicle = Chronicle.objects.create(name="Other Chronicle")
        elsewhere = Chantry.objects.create(
            name="Elsewhere", owner=self.user, chronicle=other_chronicle, status="Un"
        )

        queryset = self.joinable()

        self.assertIn(self.own_draft, queryset)
        self.assertNotIn(elsewhere, queryset)

    def test_existing_chantry_queryset_excludes_retired_and_deceased(self):
        retired = Chantry.objects.create(
            name="Retired", owner=self.user, chronicle=self.chronicle, status="Ret"
        )
        dead = Chantry.objects.create(
            name="Dead", owner=self.user, chronicle=self.chronicle, status="Dec"
        )

        queryset = self.joinable()

        self.assertNotIn(retired, queryset)
        self.assertNotIn(dead, queryset)
        self.assertIn(self.own_draft, queryset)

    def test_all_fields_optional(self):
        """Test that all fields are optional."""
        form = ChantrySelectOrCreateForm(character=self.character, points=3)

        for field in form.fields.values():
            self.assertFalse(field.required)


class TestChantrySelectOrCreateFormJoinRule(TestChantrySelectOrCreateFormSetup):
    """Only unfinished chantries the player owns, or the character belongs to, take points."""

    def test_another_players_draft_is_not_offered(self):
        draft = Chantry.objects.create(
            name="Their Draft", owner=self.other, chronicle=self.chronicle, status="Un"
        )
        self.assertNotIn(draft, self.joinable())

    def test_approved_and_submitted_chantries_are_not_offered(self):
        own_approved = Chantry.objects.create(
            name="Own Approved", owner=self.user, chronicle=self.chronicle, status="App"
        )
        own_submitted = Chantry.objects.create(
            name="Own Submitted", owner=self.user, chronicle=self.chronicle, status="Sub"
        )
        queryset = self.joinable()
        self.assertNotIn(self.existing_chantry, queryset)
        self.assertNotIn(own_approved, queryset)
        self.assertNotIn(own_submitted, queryset)

    def test_own_drafts_and_returned_chantries_are_offered(self):
        returned = Chantry.objects.create(
            name="Returned", owner=self.user, chronicle=self.chronicle, status="Rev"
        )
        queryset = self.joinable()
        self.assertIn(self.own_draft, queryset)
        self.assertIn(returned, queryset)

    def test_a_draft_the_character_belongs_to_is_offered_once(self):
        shared = Chantry.objects.create(
            name="Shared Draft", owner=self.other, chronicle=self.chronicle, status="Un"
        )
        shared.members.add(self.character)
        queryset = self.joinable()
        self.assertIn(shared, queryset)
        self.assertEqual(queryset.filter(pk=shared.pk).count(), 1)

    def test_post_naming_another_players_draft_is_rejected(self):
        draft = Chantry.objects.create(
            name="Their Draft",
            owner=self.other,
            chronicle=self.chronicle,
            status="Un",
            total_points=7,
        )
        form = ChantrySelectOrCreateForm(
            data={"existing_chantry": draft.pk}, character=self.character, points=3
        )
        self.assertFalse(form.is_valid())
        self.assertIn("existing_chantry", form.errors)
        draft.refresh_from_db()
        self.assertEqual(draft.total_points, 7)

    def test_post_naming_an_approved_chantry_is_rejected(self):
        form = ChantrySelectOrCreateForm(
            data={"existing_chantry": self.existing_chantry.pk},
            character=self.character,
            points=3,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("existing_chantry", form.errors)
        self.existing_chantry.refresh_from_db()
        self.assertEqual(self.existing_chantry.total_points, 20)


class TestChantrySelectOrCreateFormValidation(TestChantrySelectOrCreateFormSetup):
    """Test ChantrySelectOrCreateForm validation logic."""

    def test_valid_select_existing(self):
        """Test that selecting a joinable chantry is valid."""
        form = ChantrySelectOrCreateForm(
            data={"existing_chantry": self.own_draft.pk},
            character=self.character,
            points=5,
        )

        self.assertTrue(form.is_valid())

    def test_invalid_no_selection_when_not_creating(self):
        """Test that not creating and no selection is invalid."""
        form = ChantrySelectOrCreateForm(
            data={"existing_chantry": ""}, character=self.character, points=5
        )

        self.assertFalse(form.is_valid())
        self.assertIn("existing_chantry", form.errors)

    def test_invalid_create_without_name(self):
        form = ChantrySelectOrCreateForm(
            data={"create_new": "on", "name": "   "}, character=self.character, points=5
        )

        self.assertFalse(form.is_valid())
        self.assertIn("name", form.errors)

    def test_prefixed_checkbox_renders_and_binds_both_post_spellings(self):
        for checkbox in ("select_or_create", "create_new"):
            with self.subTest(checkbox=checkbox):
                data = QueryDict(f"chantry-{checkbox}=on&chantry-name=New+Chantry")
                form = ChantrySelectOrCreateForm(
                    data, prefix="chantry", character=self.character, points=10
                )

                self.assertTrue(form.is_valid(), form.errors)
                self.assertTrue(form.is_creating())
                self.assertIs(form.cleaned_data["select_or_create"], True)
                self.assertEqual(set(data), {f"chantry-{checkbox}", "chantry-name"})

                html = render_to_string(
                    "locations/mage/chantry/select_or_create_form.html",
                    {"form": form, "current_background": {"rating": 10}},
                )
                self.assertIn('name="chantry-select_or_create"', html)
                self.assertIn('data-create-or-select-group="chantry-select_or_create"', html)
                self.assertEqual(
                    html.count('data-create-or-select-container="chantry-select_or_create"'), 2
                )
                self.assertNotIn('name="chantry-create_new"', html)

    def test_canonical_checkbox_wins_over_legacy_value(self):
        form = ChantrySelectOrCreateForm(
            QueryDict(
                f"chantry-select_or_create=false&chantry-create_new=on"
                f"&chantry-existing_chantry={self.own_draft.pk}"
            ),
            prefix="chantry",
            character=self.character,
            points=10,
        )

        self.assertTrue(form.is_valid(), form.errors)
        self.assertFalse(form.is_creating())
        self.assertEqual(form.get_selected_object(), self.own_draft)


class TestChantrySelectOrCreateFormSave(TestChantrySelectOrCreateFormSetup):
    """Test ChantrySelectOrCreateForm save logic."""

    def test_save_returns_existing_chantry(self):
        """Test that saving with existing selection returns the existing chantry."""
        form = ChantrySelectOrCreateForm(
            data={"existing_chantry": self.own_draft.pk},
            character=self.character,
            points=5,
        )
        self.assertTrue(form.is_valid())
        chantry = form.save()

        self.assertEqual(chantry.pk, self.own_draft.pk)

    def test_save_adds_exactly_the_points_and_nothing_else(self):
        """Joining adds the points; owner, chronicle and status stay."""
        form = ChantrySelectOrCreateForm(
            data={"existing_chantry": self.own_draft.pk},
            character=self.character,
            points=5,
        )
        self.assertTrue(form.is_valid())
        chantry = form.save()

        self.assertEqual(chantry.total_points, 25)
        self.own_draft.refresh_from_db()
        self.assertEqual(self.own_draft.total_points, 25)
        self.assertEqual(self.own_draft.owner, self.user)
        self.assertEqual(self.own_draft.status, "Un")
        self.assertEqual(self.own_draft.chronicle, self.chronicle)

    def test_save_creates_new_chantry(self):
        """Creating makes an unfinished chantry owned by the character's player."""
        initial_count = Chantry.objects.count()

        form = ChantrySelectOrCreateForm(
            data={"select_or_create": "on", "name": "Created Chantry", "description": "New"},
            character=self.character,
            points=15,
        )
        self.assertTrue(form.is_valid())
        chantry = form.save()

        self.assertEqual(Chantry.objects.count(), initial_count + 1)
        self.assertEqual(chantry.name, "Created Chantry")
        self.assertEqual(chantry.total_points, 15)
        self.assertEqual(chantry.owner, self.user)
        self.assertEqual(chantry.chronicle, self.chronicle)
        self.assertEqual(chantry.status, "Un")
        self.assertEqual(chantry.creation_status, 1)

    def test_save_join_adds_points_to_database_value_even_if_form_instance_stale(self):
        """The join is a single atomic UPDATE, so it uses the DB value, not a stale read."""
        form = ChantrySelectOrCreateForm(
            data={"existing_chantry": self.own_draft.pk},
            character=self.character,
            points=5,
        )
        self.assertTrue(form.is_valid())
        # Simulate another request changing total_points after this form validated but
        # before it saves (the instance the form's cleaned_data holds is now stale).
        Chantry.objects.filter(pk=self.own_draft.pk).update(total_points=100)

        chantry = form.save()

        self.assertEqual(chantry.total_points, 105)
        self.own_draft.refresh_from_db()
        self.assertEqual(self.own_draft.total_points, 105)

    def test_save_join_refuses_a_chantry_approved_meanwhile(self):
        """The status check sits in the UPDATE itself, after validation."""
        form = ChantrySelectOrCreateForm(
            data={"existing_chantry": self.own_draft.pk},
            character=self.character,
            points=5,
        )
        self.assertTrue(form.is_valid())
        Chantry.objects.filter(pk=self.own_draft.pk).update(status="App")
        with self.assertRaises(ValidationError):
            form.save()
        self.own_draft.refresh_from_db()
        self.assertEqual(self.own_draft.total_points, 20)

    def test_save_join_refuses_a_chantry_deleted_meanwhile(self):
        form = ChantrySelectOrCreateForm(
            data={"existing_chantry": self.own_draft.pk},
            character=self.character,
            points=5,
        )
        self.assertTrue(form.is_valid())
        Chantry.objects.filter(pk=self.own_draft.pk).delete()
        with self.assertRaises(ValidationError):
            form.save()


class TestChantrySelectOrCreateFormChronicleLess(TestCase):
    """A chronicle-less character may only join their own chronicle-less drafts."""

    @classmethod
    def setUpTestData(cls):
        mage_setup()
        cls.user = User.objects.create_user(username="homeless", password="password")
        cls.other = User.objects.create_user(username="other_homeless", password="password")
        cls.character = Mage.objects.create(name="Homeless Mage", owner=cls.user, chronicle=None)
        cls.own_chantry = Chantry.objects.create(
            name="Own Chantry-less",
            owner=cls.user,
            chronicle=None,
            status="Un",
            total_points=5,
        )
        cls.other_chantry = Chantry.objects.create(
            name="Other Chantry-less",
            owner=cls.other,
            chronicle=None,
            status="Un",
            total_points=5,
        )

    def joinable(self):
        return (
            ChantrySelectOrCreateForm(character=self.character, points=3)
            .fields["existing_chantry"]
            .queryset
        )

    def test_own_chronicle_less_draft_is_offered(self):
        self.assertIn(self.own_chantry, self.joinable())

    def test_own_draft_in_a_chronicle_is_not_offered(self):
        chronicle = Chronicle.objects.create(name="Somewhere")
        placed = Chantry.objects.create(
            name="Placed", owner=self.user, chronicle=chronicle, status="Un"
        )
        self.assertNotIn(placed, self.joinable())

    def test_other_players_chronicle_less_chantry_is_not_offered(self):
        self.assertNotIn(self.other_chantry, self.joinable())

    def test_post_choosing_other_players_chantry_is_invalid(self):
        form = ChantrySelectOrCreateForm(
            data={"existing_chantry": self.other_chantry.pk},
            character=self.character,
            points=3,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("existing_chantry", form.errors)
        self.other_chantry.refresh_from_db()
        self.assertEqual(self.other_chantry.total_points, 5)


class TestChantrySelectOrCreateFormTypeGrants(TestChantrySelectOrCreateFormSetup):
    def test_creating_library_type_grants_free_library_dots(self):
        form = ChantrySelectOrCreateForm(
            data={"select_or_create": "on", "name": "Stacks", "chantry_type": "library"},
            character=self.character,
            points=4,
        )
        self.assertTrue(form.is_valid(), form.errors)
        chantry = form.save()
        rating = chantry.backgrounds.get(bg__property_name="library")
        self.assertEqual(rating.rating, 3)
        self.assertEqual(chantry.points, 4)


class TestChantryPointFormRules(TestChantryPointFormSetup):
    """Choices and validation follow the points service."""

    def form(self, data=None, **chantry_fields):
        Chantry.objects.filter(pk=self.chantry.pk).update(**chantry_fields)
        self.chantry.refresh_from_db()
        return ChantryPointForm(data=data, chantry=self.chantry)

    def examples(self, form, category):
        return {value for value, _ in form.fields["example"].choices_map[category]}

    def test_new_background_choices_are_allowed_and_affordable(self):
        form = self.form(total_points=4)
        examples = self.examples(form, "New Background")
        self.assertIn(str(self.background.pk), examples)
        requisitions = Background.objects.get(property_name="requisitions")
        self.assertIn(str(requisitions.pk), examples)
        for property_name in ["sanctum", "fame", "avatar"]:
            bg = Background.objects.get(property_name=property_name)
            self.assertNotIn(str(bg.pk), examples)

    def test_capped_rating_not_offered_as_existing(self):
        capped = ChantryBackgroundRating.objects.create(
            bg=self.background, chantry=self.chantry, rating=5
        )
        form = self.form()
        self.assertNotIn("Existing Background", dict(form.fields["category"].choices))
        self.assertNotIn(str(capped.pk), self.examples(form, "Existing Background"))
        self.assertNotIn(str(self.background.pk), self.examples(form, "New Background"))

    def test_no_points_leaves_only_placeholder(self):
        form = self.form(total_points=1)
        self.assertEqual([value for value, _ in form.fields["category"].choices], ["-----"])

    def test_forged_disallowed_background_fails(self):
        fame = Background.objects.get(property_name="fame")
        form = self.form({"category": "New Background", "example": str(fame.pk)})
        self.assertFalse(form.is_valid())

    def test_forged_unaffordable_background_fails(self):
        sanctum = Background.objects.get(property_name="sanctum")
        form = self.form({"category": "New Background", "example": str(sanctum.pk)}, total_points=4)
        self.assertFalse(form.is_valid())

    def test_forged_ie_at_cap_fails(self):
        form = self.form({"category": "Integrated Effects"}, integrated_effects_score=10)
        self.assertFalse(form.is_valid())

    def test_forged_other_chantrys_rating_fails(self):
        other = Chantry.objects.create(name="Other", total_points=20)
        foreign = ChantryBackgroundRating.objects.create(
            bg=self.background, chantry=other, rating=1
        )
        form = self.form({"category": "Existing Background", "example": str(foreign.pk)})
        self.assertFalse(form.is_valid())

    def test_forged_non_numeric_example_fails(self):
        form = self.form({"category": "New Background", "example": "allies"})
        self.assertFalse(form.is_valid())

    def test_save_new_background_keeps_note_and_alt_name(self):
        form = self.form(
            {
                "category": "New Background",
                "example": str(self.background.pk),
                "note": "Old friends",
                "display_alt_name": True,
            }
        )
        self.assertTrue(form.is_valid(), form.errors)
        rating = form.save()
        self.assertEqual(
            (rating.rating, rating.note, rating.display_alt_name), (1, "Old friends", True)
        )
        self.chantry.refresh_from_db()
        self.assertEqual(self.chantry.points, 18)

    def test_save_raises_when_points_were_spent_meanwhile(self):
        form = self.form({"category": "Integrated Effects"}, total_points=2)
        self.assertTrue(form.is_valid())
        Chantry.objects.filter(pk=self.chantry.pk).update(total_points=0)
        with self.assertRaises(ValidationError):
            form.save()


class TestChantryEffectsFormCostLimit(TestCase):
    """Only effects that fit the remaining IE points and chantry rank are offered."""

    @classmethod
    def setUpTestData(cls):
        mage_setup()
        cls.chantry = Chantry.objects.create(
            name="Ward Chantry", total_points=20, integrated_effects_score=1
        )  # rank 2, 4 IE points
        cls.fits = Effect.objects.create(name="Small Ward", forces=2, prime=2)  # cost 4
        cls.too_costly = Effect.objects.create(name="Big Ward", forces=2, prime=2, mind=1)

    def test_queryset_respects_remaining_ie_points(self):
        form = ChantryEffectsForm(chantry=self.chantry)
        self.assertIn(self.fits, form.fields["select"].queryset)
        self.assertNotIn(self.too_costly, form.fields["select"].queryset)


class TestChantryRemoveForm(TestCase):
    @classmethod
    def setUpTestData(cls):
        mage_setup()
        cls.allies = Background.objects.get(property_name="allies")
        cls.library = Background.objects.get(property_name="library")

    def setUp(self):
        self.chantry = Chantry.objects.create(name="Undo Chantry", total_points=20)

    def test_removes_a_background_dot(self):
        rating = ChantryBackgroundRating.objects.create(
            bg=self.allies, chantry=self.chantry, rating=2
        )
        form = ChantryRemoveForm({"rating": rating.pk}, chantry=self.chantry)
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        rating.refresh_from_db()
        self.assertEqual(rating.rating, 1)

    def test_removes_an_ie_dot(self):
        self.chantry.integrated_effects_score = 2
        self.chantry.save()
        form = ChantryRemoveForm({"ie": "on"}, chantry=self.chantry)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.save(), 1)

    def test_removes_an_effect(self):
        effect = Effect.objects.create(name="Chosen", forces=1)
        self.chantry.integrated_effects.add(effect)
        form = ChantryRemoveForm({"effect": effect.pk}, chantry=self.chantry)
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.assertFalse(self.chantry.integrated_effects.exists())

    def test_requires_exactly_one_target(self):
        self.assertFalse(ChantryRemoveForm({}, chantry=self.chantry).is_valid())
        rating = ChantryBackgroundRating.objects.create(
            bg=self.allies, chantry=self.chantry, rating=1
        )
        form = ChantryRemoveForm({"rating": rating.pk, "ie": "on"}, chantry=self.chantry)
        self.assertFalse(form.is_valid())

    def test_targeted_form_only_accepts_its_own_refund_kind(self):
        rating = ChantryBackgroundRating.objects.create(
            bg=self.allies, chantry=self.chantry, rating=1
        )
        self.chantry.integrated_effects_score = 2
        self.chantry.save()
        effect = Effect.objects.create(name="Chosen", forces=1)
        self.chantry.integrated_effects.add(effect)
        values = {"rating": rating.pk, "ie": "on", "effect": effect.pk}

        for target in values:
            for field, value in values.items():
                with self.subTest(target=target, field=field):
                    form = ChantryRemoveForm({field: value}, chantry=self.chantry, target=target)
                    self.assertEqual(form.is_valid(), field == target, form.errors)

    def test_other_chantrys_rating_is_invalid(self):
        other = Chantry.objects.create(name="Other", total_points=20)
        foreign = ChantryBackgroundRating.objects.create(bg=self.allies, chantry=other, rating=2)
        form = ChantryRemoveForm({"rating": foreign.pk}, chantry=self.chantry)
        self.assertFalse(form.is_valid())
        self.assertIn("rating", form.errors)

    def test_other_chantrys_effect_is_invalid(self):
        other = Chantry.objects.create(name="Other", total_points=20)
        foreign_effect = Effect.objects.create(name="Elsewhere", forces=1)
        other.integrated_effects.add(foreign_effect)
        form = ChantryRemoveForm({"effect": foreign_effect.pk}, chantry=self.chantry)
        self.assertFalse(form.is_valid())
        self.assertIn("effect", form.errors)

    def test_free_library_floor_is_invalid(self):
        self.chantry.chantry_type = "library"
        self.chantry.save()
        rating = ChantryBackgroundRating.objects.create(
            bg=self.library, chantry=self.chantry, rating=3
        )
        form = ChantryRemoveForm({"rating": rating.pk}, chantry=self.chantry)
        self.assertFalse(form.is_valid())

    def test_ie_overcommit_is_invalid(self):
        self.chantry.integrated_effects_score = 1
        self.chantry.save()
        self.chantry.integrated_effects.add(Effect.objects.create(name="Used", forces=1))
        form = ChantryRemoveForm({"ie": "on"}, chantry=self.chantry)
        self.assertFalse(form.is_valid())
