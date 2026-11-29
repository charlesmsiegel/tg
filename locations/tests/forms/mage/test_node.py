"""Tests for NodeForm forms."""

from django.test import TestCase

from characters.models.core import MeritFlaw
from characters.models.mage.focus import Practice
from characters.models.mage.resonance import Resonance
from core.models import Number
from game.models import ObjectType
from locations.forms.mage.node import NodeForm, NodeResonanceRatingForm
from locations.models.core.location import LocationModel
from locations.models.mage.node import Node, NodeMeritFlawRating, NodeResonanceRating


class TestNodeResonanceRatingForm(TestCase):
    """Test NodeResonanceRatingForm validation."""

    @classmethod
    def setUpTestData(cls):
        """Create resonance for testing."""
        cls.resonance = Resonance.objects.create(name="Dynamic", entropy=True)

    def test_form_has_required_fields(self):
        """Test that form has all required fields."""
        form = NodeResonanceRatingForm()

        self.assertIn("resonance", form.fields)
        self.assertIn("rating", form.fields)

    def test_rating_min_value(self):
        """Test that rating has minimum value of 0."""
        form = NodeResonanceRatingForm()

        self.assertEqual(form.fields["rating"].min_value, 0)

    def test_rating_max_value(self):
        """Test that rating has maximum value of 5."""
        form = NodeResonanceRatingForm()

        self.assertEqual(form.fields["rating"].max_value, 5)

    def test_rating_initial_value(self):
        """Test that rating has initial value of 0."""
        form = NodeResonanceRatingForm()

        self.assertEqual(form.fields["rating"].initial, 0)

    def test_resonance_is_optional(self):
        """Test that resonance field is optional."""
        form = NodeResonanceRatingForm()

        self.assertFalse(form.fields["resonance"].required)


class TestNodeFormBasics(TestCase):
    """Test basic NodeForm structure and fields."""

    def test_form_has_required_fields(self):
        """Test that form has all required fields."""
        form = NodeForm()

        self.assertIn("name", form.fields)
        self.assertIn("rank", form.fields)
        self.assertIn("description", form.fields)
        self.assertIn("ratio", form.fields)
        self.assertIn("size", form.fields)
        self.assertIn("quintessence_form", form.fields)
        self.assertIn("tass_form", form.fields)
        self.assertIn("contained_within", form.fields)
        self.assertIn("gauntlet", form.fields)
        self.assertIn("shroud", form.fields)
        self.assertIn("dimension_barrier", form.fields)

    def test_form_has_resonance_formset(self):
        """Test that form has a resonance formset."""
        form = NodeForm()

        self.assertTrue(hasattr(form, "resonance_formset"))

    def test_form_has_merit_flaw_formset(self):
        """Test that form has a merit/flaw formset."""
        form = NodeForm()

        self.assertTrue(hasattr(form, "merit_flaw_formset"))

    def test_form_has_reality_zone_formset(self):
        """Test that form has a reality zone formset."""
        form = NodeForm()

        self.assertTrue(hasattr(form, "reality_zone_formset"))

    def test_name_placeholder(self):
        """Test that name field has correct placeholder."""
        form = NodeForm()

        self.assertEqual(form.fields["name"].widget.attrs.get("placeholder"), "Enter name here")

    def test_description_placeholder(self):
        """Test that description field has correct placeholder."""
        form = NodeForm()

        self.assertEqual(
            form.fields["description"].widget.attrs.get("placeholder"),
            "Enter description here",
        )


class TestNodeFormValidation(TestCase):
    """Test NodeForm validation rules."""

    @classmethod
    def setUpTestData(cls):
        """Create resonance and practices for testing."""
        cls.resonance = Resonance.objects.create(name="Dynamic", entropy=True)
        cls.practice1 = Practice.objects.create(name="High Ritual Magick")
        cls.practice2 = Practice.objects.create(name="Chaos Magick")

    def _get_basic_form_data(self, rank=1, **overrides):
        """Helper to create basic valid form data."""
        data = {
            "name": "Test Node",
            "description": "A test node",
            "rank": rank,
            "ratio": 0,
            "size": 0,
            "quintessence_form": "Golden light",
            "tass_form": "Crystals",
            "gauntlet": 5,
            "shroud": 5,
            "dimension_barrier": 5,
            # Resonance formset - management form
            "resonance-TOTAL_FORMS": "1",
            "resonance-INITIAL_FORMS": "0",
            "resonance-MIN_NUM_FORMS": "0",
            "resonance-MAX_NUM_FORMS": "1000",
            # Resonance form
            "resonance-0-resonance": "Dynamic",
            "resonance-0-rating": str(rank),
            # Merit/Flaw formset - management form
            "merit_flaw-TOTAL_FORMS": "0",
            "merit_flaw-INITIAL_FORMS": "0",
            "merit_flaw-MIN_NUM_FORMS": "0",
            "merit_flaw-MAX_NUM_FORMS": "1000",
            # Reality Zone formset - with practices and ratings that sum to 0
            "reality_zone-TOTAL_FORMS": "2",
            "reality_zone-INITIAL_FORMS": "0",
            "reality_zone-MIN_NUM_FORMS": "0",
            "reality_zone-MAX_NUM_FORMS": "1000",
            "reality_zone-0-practice": str(self.practice1.pk),
            "reality_zone-0-rating": str(rank),
            "reality_zone-1-practice": str(self.practice2.pk),
            "reality_zone-1-rating": str(-rank),
        }
        data.update(overrides)
        return data

    def test_rank_cannot_be_none(self):
        """Test that rank is required."""
        data = self._get_basic_form_data()
        del data["rank"]

        form = NodeForm(data=data)

        self.assertFalse(form.is_valid())

    def test_resonance_total_must_match_or_exceed_rank(self):
        """Test that total resonance must be >= rank."""
        data = self._get_basic_form_data(rank=3)
        data["resonance-0-rating"] = "1"

        form = NodeForm(data=data)

        self.assertFalse(form.is_valid())
        self.assertIn("Resonance total must match or exceed rank", str(form.errors))


class TestNodeFormSave(TestCase):
    """Test NodeForm save method."""

    @classmethod
    def setUpTestData(cls):
        """Create resonance and practices for testing."""
        cls.resonance = Resonance.objects.create(name="Dynamic", entropy=True)
        cls.practice1 = Practice.objects.create(name="High Ritual Magick")
        cls.practice2 = Practice.objects.create(name="Chaos Magick")

    def _get_valid_form_data(self, rank=1):
        """Helper to create valid form data."""
        return {
            "name": "Test Node",
            "description": "A test node",
            "rank": rank,
            "ratio": 0,
            "size": 0,
            "quintessence_form": "Golden light",
            "tass_form": "Crystals",
            "gauntlet": 5,
            "shroud": 5,
            "dimension_barrier": 5,
            # Resonance formset - management form
            "resonance-TOTAL_FORMS": "1",
            "resonance-INITIAL_FORMS": "0",
            "resonance-MIN_NUM_FORMS": "0",
            "resonance-MAX_NUM_FORMS": "1000",
            # Resonance form
            "resonance-0-resonance": "Dynamic",
            "resonance-0-rating": str(rank),
            # Merit/Flaw formset - management form
            "merit_flaw-TOTAL_FORMS": "0",
            "merit_flaw-INITIAL_FORMS": "0",
            "merit_flaw-MIN_NUM_FORMS": "0",
            "merit_flaw-MAX_NUM_FORMS": "1000",
            # Reality Zone formset - with practices and ratings that sum to 0
            "reality_zone-TOTAL_FORMS": "2",
            "reality_zone-INITIAL_FORMS": "0",
            "reality_zone-MIN_NUM_FORMS": "0",
            "reality_zone-MAX_NUM_FORMS": "1000",
            "reality_zone-0-practice": str(self.practice1.pk),
            "reality_zone-0-rating": str(rank),
            "reality_zone-1-practice": str(self.practice2.pk),
            "reality_zone-1-rating": str(-rank),
        }

    def test_save_commit_false_validates_and_sets_default_budget(self):
        form = NodeForm(data=self._get_valid_form_data())
        node = form.save(commit=False)

        self.assertIsNone(node.pk)
        self.assertEqual(node.points, 3)
        self.assertEqual((node.quintessence_per_week, node.tass_per_week), (1, 2))
        self.assertFalse(Node.objects.exists())
        self.assertFalse(NodeResonanceRating.objects.exists())

    def test_invalid_save_raises_value_error_without_persisting_node(self):
        cases = {
            "unbound": None,
            "bad ratio": {**self._get_valid_form_data(), "ratio": "invalid"},
            "bad size": {**self._get_valid_form_data(), "size": "invalid"},
            "insufficient resonance": {**self._get_valid_form_data(), "resonance-0-rating": "0"},
        }
        for label, data in cases.items():
            with self.subTest(case=label):
                with self.assertRaises(ValueError):
                    NodeForm(data=data).save()
                self.assertFalse(Node.objects.exists())

    def test_save_keeps_contained_within(self):
        """The form saves its contained_within selection (U9)."""
        parent = LocationModel.objects.create(name="Old Town")
        data = self._get_valid_form_data()
        data["contained_within"] = [parent.pk]
        form = NodeForm(data=data)
        self.assertTrue(form.is_valid(), f"Form errors: {form.errors}")
        node = form.save()
        self.assertEqual(list(node.contained_within.all()), [parent])

    def test_save_creates_node_after_validation(self):
        """Test that save creates a node after proper validation."""
        data = self._get_valid_form_data()

        form = NodeForm(data=data)
        self.assertTrue(form.is_valid(), f"Form errors: {form.errors}")

        node = form.save()

        self.assertIsNotNone(node)
        self.assertEqual(node.name, "Test Node")
        self.assertEqual(node.rank, 1)

    def test_save_commit_false_does_not_save_to_db(self):
        """Test that save(commit=False) does not save to database."""
        data = self._get_valid_form_data()

        form = NodeForm(data=data)
        self.assertTrue(form.is_valid())

        node = form.save(commit=False)

        self.assertIsNone(node.pk)

    def test_save_calculates_tass_and_quintessence(self):
        """Test that save correctly calculates tass and quintessence per week."""
        data = self._get_valid_form_data(rank=2)
        # Update resonance to match rank
        data["resonance-0-rating"] = "2"
        # Update reality zone to match rank (positive must sum to rank)
        data["reality_zone-0-rating"] = "2"
        data["reality_zone-1-rating"] = "-2"

        form = NodeForm(data=data)
        self.assertTrue(form.is_valid(), f"Form errors: {form.errors}")

        node = form.save()

        # With rank 2, ratio 0 (50%), size 0, and no merits/flaws:
        # points_remaining = 3*2 - (2-2) - 0 - 0 - 0 = 6
        # With ratio=0 -> 0.5, quintessence = int(6 * 0.5) = 3
        # tass = 6 - 3 = 3
        self.assertEqual(node.quintessence_per_week, 3)
        self.assertEqual(node.tass_per_week, 3)

    def test_saved_budget_and_output_agree_with_model_recomputation(self):
        node_type, _ = ObjectType.objects.get_or_create(
            name="node", defaults={"type": "loc", "gameline": "mta"}
        )
        merit = MeritFlaw.objects.create(name="Sacred Ground")
        merit.allowed_types.add(node_type)
        Number.objects.create(value=2)
        rating = Number.objects.create(value=1)
        self.assertNotEqual(rating.pk, rating.value)
        merit.ratings.add(rating)
        data = {
            **self._get_valid_form_data(rank=3),
            "ratio": 1,
            "size": 1,
            "resonance-TOTAL_FORMS": "2",
            "resonance-1-resonance": "Verdant",
            "resonance-1-rating": "1",
            "merit_flaw-TOTAL_FORMS": "1",
            "merit_flaw-0-mf": str(merit.pk),
            "merit_flaw-0-rating": str(rating.pk),
        }

        form = NodeForm(data=data)
        self.assertTrue(form.is_valid(), form.errors)
        node = form.save()
        node.refresh_from_db()

        self.assertEqual(node.total_resonance(), 4)
        self.assertEqual(node.total_mf(), 1)
        self.assertEqual(node.points, 9)
        self.assertEqual((node.quintessence_per_week, node.tass_per_week), (3, 2))
        node.update_output()
        self.assertEqual((node.quintessence_per_week, node.tass_per_week), (3, 2))

    def test_edit_rejects_omitted_or_duplicate_initial_resonance_rows(self):
        node = Node.objects.create(name="Grove", rank=2, points=6)
        first = NodeResonanceRating.objects.create(node=node, resonance=self.resonance, rating=2)
        verdant = Resonance.objects.create(name="Verdant")
        second = NodeResonanceRating.objects.create(node=node, resonance=verdant, rating=1)
        data = self._get_valid_form_data(rank=2)
        cases = {
            "omitted": {
                **data,
                "resonance-TOTAL_FORMS": "1",
                "resonance-INITIAL_FORMS": "1",
                "resonance-0-id": str(first.pk),
            },
            "duplicate": {
                **data,
                "resonance-TOTAL_FORMS": "2",
                "resonance-INITIAL_FORMS": "2",
                "resonance-0-id": str(first.pk),
                "resonance-1-id": str(first.pk),
                "resonance-1-resonance": verdant.name,
                "resonance-1-rating": "1",
            },
        }
        for label, data in cases.items():
            with self.subTest(case=label):
                form = NodeForm(data=data, instance=node)
                self.assertFalse(form.is_valid())
                with self.assertRaises(ValueError):
                    form.save()
                self.assertCountEqual(
                    NodeResonanceRating.objects.filter(node=node).values_list("pk", "rating"),
                    [(first.pk, 2), (second.pk, 1)],
                )
        node.refresh_from_db()
        self.assertEqual(node.name, "Grove")

    def test_stale_description_edit_keeps_output_consistent_with_saved_ratings(self):
        creation_data = self._get_valid_form_data(rank=2)
        node = NodeForm(data=creation_data).save()
        resonance = NodeResonanceRating.objects.get(node=node)
        data = {
            key: value
            for key, value in creation_data.items()
            if not key.startswith("reality_zone-")
        }
        data.update({"resonance-INITIAL_FORMS": "1", "resonance-0-id": str(resonance.pk)})
        rating_edit = NodeForm(
            data={**data, "resonance-0-rating": "3"}, instance=Node.objects.get(pk=node.pk)
        )
        description_edit = NodeForm(
            data={**data, "description": "Updated description"},
            instance=Node.objects.get(pk=node.pk),
        )
        self.assertTrue(rating_edit.is_valid(), rating_edit.errors)
        self.assertTrue(description_edit.is_valid(), description_edit.errors)

        rating_edit.save()
        description_edit.save()

        node.refresh_from_db()
        self.assertEqual(node.description, "Updated description")
        self.assertEqual(node.points, 6)
        resonance.refresh_from_db()
        self.assertEqual(resonance.rating, 3)
        stored_output = (node.quintessence_per_week, node.tass_per_week)
        node.update_output()
        self.assertEqual((node.quintessence_per_week, node.tass_per_week), (2, 3))
        self.assertEqual(stored_output, (node.quintessence_per_week, node.tass_per_week))

    def test_selected_merit_requires_a_rating_before_save(self):
        node_type, _ = ObjectType.objects.get_or_create(
            name="node", defaults={"type": "loc", "gameline": "mta"}
        )
        merit = MeritFlaw.objects.create(name="Sacred Ground")
        merit.allowed_types.add(node_type)
        merit.ratings.add(Number.objects.create(value=1))
        form = NodeForm(
            data={
                **self._get_valid_form_data(),
                "merit_flaw-TOTAL_FORMS": "1",
                "merit_flaw-0-mf": str(merit.pk),
                "merit_flaw-0-rating": "",
            }
        )

        self.assertFalse(form.is_valid())
        self.assertIn("rating", form.merit_flaw_formset.forms[0].errors)
        with self.assertRaises(ValueError):
            form.save()
        self.assertFalse(Node.objects.exists())

    def test_description_edit_keeps_legacy_rating_without_a_merit(self):
        creation_data = self._get_valid_form_data(rank=2)
        node = NodeForm(data=creation_data).save()
        resonance = NodeResonanceRating.objects.get(node=node)
        legacy = NodeMeritFlawRating.objects.create(node=node, mf=None, rating=1)
        data = {
            key: value
            for key, value in creation_data.items()
            if not key.startswith("reality_zone-")
        }
        data.update(
            {
                "description": "Updated description",
                "resonance-INITIAL_FORMS": "1",
                "resonance-0-id": str(resonance.pk),
                "merit_flaw-TOTAL_FORMS": "2",
                "merit_flaw-INITIAL_FORMS": "1",
                "merit_flaw-0-id": str(legacy.pk),
                "merit_flaw-0-mf": "",
                "merit_flaw-0-rating": "",
                "merit_flaw-1-mf": "",
                "merit_flaw-1-rating": "",
            }
        )
        form = NodeForm(data=data, instance=node)

        self.assertTrue(form.is_valid(), form.errors)
        form.save()

        node.refresh_from_db()
        self.assertEqual(node.description, "Updated description")
        self.assertEqual(
            list(NodeMeritFlawRating.objects.filter(node=node).values_list("pk", "mf", "rating")),
            [(legacy.pk, None, 1)],
        )
        self.assertEqual((node.quintessence_per_week, node.tass_per_week), (2, 3))

    def test_save_saves_resonance_formset(self):
        """Test that save also saves resonance formset."""
        data = self._get_valid_form_data()

        form = NodeForm(data=data)
        self.assertTrue(form.is_valid())

        node = form.save()

        # Check that resonance was saved

        resonance_ratings = NodeResonanceRating.objects.filter(node=node)
        self.assertEqual(resonance_ratings.count(), 1)
        self.assertEqual(resonance_ratings.first().rating, 1)


class TestNodeFormIsValid(TestCase):
    """Test NodeForm is_valid method with formsets."""

    def test_is_valid_checks_resonance_formset(self):
        """Test that is_valid checks resonance formset validity."""
        data = {
            "name": "Test Node",
            "description": "A test node",
            "rank": 1,
            "ratio": 0,
            "size": 0,
            "quintessence_form": "Golden light",
            "tass_form": "Crystals",
            "gauntlet": 5,
            "shroud": 5,
            "dimension_barrier": 5,
            # Missing resonance management form - invalid
            # Merit/Flaw formset - management form
            "merit_flaw-TOTAL_FORMS": "0",
            "merit_flaw-INITIAL_FORMS": "0",
            "merit_flaw-MIN_NUM_FORMS": "0",
            "merit_flaw-MAX_NUM_FORMS": "1000",
            # Reality Zone formset - management form
            "reality_zone-TOTAL_FORMS": "0",
            "reality_zone-INITIAL_FORMS": "0",
            "reality_zone-MIN_NUM_FORMS": "0",
            "reality_zone-MAX_NUM_FORMS": "1000",
        }

        form = NodeForm(data=data)

        self.assertFalse(form.is_valid())


class TestNodeFormFormsetErrorPropagation(TestCase):
    """Test that formset errors are properly propagated to form errors.

    Issue #1067: When nested formsets have validation errors, those errors
    should be clearly communicated to the user through the parent form's
    error system.
    """

    @classmethod
    def setUpTestData(cls):
        """Create resonance and practices for testing."""
        cls.resonance = Resonance.objects.create(name="Dynamic", entropy=True)
        cls.practice1 = Practice.objects.create(name="High Ritual Magick")
        cls.practice2 = Practice.objects.create(name="Chaos Magick")

    def _get_valid_form_data(self, rank=1):
        """Helper to create valid form data."""
        return {
            "name": "Test Node",
            "description": "A test node",
            "rank": rank,
            "ratio": 0,
            "size": 0,
            "quintessence_form": "Golden light",
            "tass_form": "Crystals",
            "gauntlet": 5,
            "shroud": 5,
            "dimension_barrier": 5,
            # Resonance formset - management form
            "resonance-TOTAL_FORMS": "1",
            "resonance-INITIAL_FORMS": "0",
            "resonance-MIN_NUM_FORMS": "0",
            "resonance-MAX_NUM_FORMS": "1000",
            # Resonance form
            "resonance-0-resonance": "Dynamic",
            "resonance-0-rating": str(rank),
            # Merit/Flaw formset - management form
            "merit_flaw-TOTAL_FORMS": "0",
            "merit_flaw-INITIAL_FORMS": "0",
            "merit_flaw-MIN_NUM_FORMS": "0",
            "merit_flaw-MAX_NUM_FORMS": "1000",
            # Reality Zone formset - with practices and ratings that sum to 0
            "reality_zone-TOTAL_FORMS": "2",
            "reality_zone-INITIAL_FORMS": "0",
            "reality_zone-MIN_NUM_FORMS": "0",
            "reality_zone-MAX_NUM_FORMS": "1000",
            "reality_zone-0-practice": str(self.practice1.pk),
            "reality_zone-0-rating": str(rank),
            "reality_zone-1-practice": str(self.practice2.pk),
            "reality_zone-1-rating": str(-rank),
        }

    def test_invalid_resonance_formset_propagates_error(self):
        """Test that invalid resonance formset adds an error to the form.

        When the resonance formset is invalid, the form should have a
        clear error message about resonance errors.
        """
        data = self._get_valid_form_data()
        # Make resonance formset invalid with bad rating
        data["resonance-0-rating"] = "999"  # Invalid: max is 5

        form = NodeForm(data=data)

        self.assertFalse(form.is_valid())
        # Check that there's an error message about resonance
        all_errors = str(form.errors) + str(form.non_field_errors())
        self.assertTrue(
            "resonance" in all_errors.lower(),
            f"Expected resonance error in form.errors, got: {form.errors}, non_field_errors: {form.non_field_errors()}",
        )

    def test_invalid_reality_zone_formset_propagates_error(self):
        """Test that invalid reality zone formset adds an error to the form.

        When the reality zone formset is invalid, the form should have a
        clear error message about reality zone errors.
        """
        data = self._get_valid_form_data()
        # Make reality zone formset invalid by removing management form
        del data["reality_zone-TOTAL_FORMS"]

        form = NodeForm(data=data)

        self.assertFalse(form.is_valid())
        # Check that there's an error message about reality zone
        all_errors = str(form.errors) + str(form.non_field_errors())
        self.assertTrue(
            "reality" in all_errors.lower() or "zone" in all_errors.lower(),
            f"Expected reality zone error in form.errors, got: {form.errors}, non_field_errors: {form.non_field_errors()}",
        )
