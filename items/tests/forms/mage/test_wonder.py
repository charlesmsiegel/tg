"""Tests for WonderForm forms."""

from unittest.mock import patch

from django.test import TestCase

from characters.models.mage.effect import Effect
from characters.models.mage.resonance import Resonance
from items.forms.mage.wonder import WonderForm, WonderResonanceRatingForm
from items.models.mage.artifact import Artifact
from items.models.mage.charm import Charm
from items.models.mage.talisman import Talisman
from items.models.mage.wonder import WonderResonanceRating


class TestWonderResonanceRatingForm(TestCase):
    """Test WonderResonanceRatingForm validation."""

    @classmethod
    def setUpTestData(cls):
        """Create resonance for testing."""
        cls.resonance = Resonance.objects.create(name="Dynamic", entropy=True)

    def test_form_has_required_fields(self):
        """Test that form has all required fields."""
        form = WonderResonanceRatingForm()

        self.assertIn("resonance", form.fields)
        self.assertIn("rating", form.fields)

    def test_rating_min_value(self):
        """Test that rating has minimum value of 0."""
        form = WonderResonanceRatingForm()

        self.assertEqual(form.fields["rating"].min_value, 0)

    def test_rating_max_value(self):
        """Test that rating has maximum value of 5."""
        form = WonderResonanceRatingForm()

        self.assertEqual(form.fields["rating"].max_value, 5)

    def test_rating_initial_value(self):
        """Test that rating has initial value of 0."""
        form = WonderResonanceRatingForm()

        self.assertEqual(form.fields["rating"].initial, 0)

    def test_resonance_is_optional(self):
        """Test that resonance field is optional."""
        form = WonderResonanceRatingForm()

        self.assertFalse(form.fields["resonance"].required)


class TestWonderFormBasics(TestCase):
    """Test basic WonderForm structure and fields."""

    def test_form_has_required_fields(self):
        """Test that form has all required fields."""
        form = WonderForm()

        self.assertIn("wonder_type", form.fields)
        self.assertIn("name", form.fields)
        self.assertIn("description", form.fields)
        self.assertIn("rank", form.fields)
        self.assertIn("arete", form.fields)

    def test_form_has_resonance_formset(self):
        """Test that form has a resonance formset."""
        form = WonderForm()

        self.assertTrue(hasattr(form, "resonance_formset"))

    def test_form_has_effect_formset(self):
        """Test that form has an effect formset."""
        form = WonderForm()

        self.assertTrue(hasattr(form, "effect_formset"))

    def test_name_placeholder(self):
        """Test that name field has correct placeholder."""
        form = WonderForm()

        self.assertEqual(form.fields["name"].widget.attrs.get("placeholder"), "Enter name here")

    def test_description_placeholder(self):
        """Test that description field has correct placeholder."""
        form = WonderForm()

        self.assertEqual(
            form.fields["description"].widget.attrs.get("placeholder"),
            "Enter description here",
        )

    def test_wonder_type_choices(self):
        """Test that wonder_type has correct choices."""
        form = WonderForm()

        choices = form.fields["wonder_type"].choices
        self.assertIn(("charm", "Charm"), choices)
        self.assertIn(("artifact", "Artifact"), choices)
        self.assertIn(("talisman", "Talisman"), choices)


class TestWonderFormValidation(TestCase):
    """Test WonderForm validation rules."""

    @classmethod
    def setUpTestData(cls):
        """Create resonance for testing."""
        cls.resonance = Resonance.objects.create(name="Dynamic", entropy=True)

    def setUp(self):
        """Create an effect for testing."""
        self.effect = Effect.objects.create(name="Test Effect", entropy=1)

    def _get_basic_form_data(self, **overrides):
        """Helper to create basic valid form data."""
        data = {
            "wonder_type": "charm",
            "name": "Test Charm",
            "description": "A test charm",
            "rank": 1,
            "arete": 1,
            # Resonance formset - management form
            "resonance-TOTAL_FORMS": "1",
            "resonance-INITIAL_FORMS": "0",
            "resonance-MIN_NUM_FORMS": "0",
            "resonance-MAX_NUM_FORMS": "1000",
            # Resonance form
            "resonance-0-resonance": str(self.resonance.pk),
            "resonance-0-rating": "1",
            # Effect formset - select existing effect
            "effects-TOTAL_FORMS": "1",
            "effects-INITIAL_FORMS": "0",
            "effects-MIN_NUM_FORMS": "0",
            "effects-MAX_NUM_FORMS": "1000",
            "effects-0-select": str(self.effect.pk),
            "effects-0-name": "dummy",
        }
        data.update(overrides)
        return data

    def test_rank_cannot_be_none(self):
        """Test that rank is required."""
        data = self._get_basic_form_data()
        del data["rank"]

        form = WonderForm(data=data)

        self.assertFalse(form.is_valid())

    def test_arete_required_for_charm(self):
        """Test that arete is required for charms."""
        data = self._get_basic_form_data(wonder_type="charm")
        del data["arete"]

        form = WonderForm(data=data)

        self.assertFalse(form.is_valid())
        self.assertIn("Charms and Talismans must have Arete ratings", str(form.errors))

    def test_arete_not_required_for_artifact(self):
        """An Artifact with a blank Arete validates instead of raising TypeError (U25)."""
        data = self._get_basic_form_data(wonder_type="artifact", rank=1)
        data["arete"] = ""

        form = WonderForm(data=data)

        self.assertTrue(form.is_valid(), f"Form errors: {form.errors}")
        self.assertIsInstance(form.save(), Artifact)

    def test_resonance_total_must_match_or_exceed_rank(self):
        """Test that total resonance must be >= rank."""
        data = self._get_basic_form_data(rank=3, arete=3)
        data["resonance-0-rating"] = "1"

        form = WonderForm(data=data)

        self.assertFalse(form.is_valid())
        self.assertIn("Resonance total must match or exceed rank", str(form.errors))

    def test_charm_and_artifact_reject_an_empty_power_form(self):
        for wonder_type, model in (("charm", Charm), ("artifact", Artifact)):
            with self.subTest(wonder_type=wonder_type):
                data = self._get_basic_form_data(wonder_type=wonder_type)
                data["effects-TOTAL_FORMS"] = "0"
                data["resonance-0-resonance"] = f"New {wonder_type} resonance"
                del data["effects-0-select"]
                del data["effects-0-name"]
                form = WonderForm(data=data)

                self.assertFalse(form.is_valid())
                self.assertIn("Choose or create a power", form.non_field_errors()[0])
                with self.assertRaises(ValueError):
                    form.save()
                self.assertFalse(model.objects.exists())
                self.assertFalse(
                    Resonance.objects.filter(name=data["resonance-0-resonance"]).exists()
                )

    def test_new_power_with_blank_spheres_costs_zero_and_can_be_saved(self):
        data = self._get_basic_form_data()
        del data["effects-0-select"]
        data["effects-0-select_or_create"] = "on"
        data["effects-0-name"] = "Blank spheres"
        for sphere in (
            "correspondence",
            "time",
            "spirit",
            "matter",
            "life",
            "forces",
            "entropy",
            "mind",
            "prime",
        ):
            data[f"effects-0-{sphere}"] = ""
        form = WonderForm(data=data)

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.effect_formset.forms[0].cost(), 0)
        self.assertEqual(form.save().power.cost(), 0)

    def test_initial_uses_the_existing_charm_and_its_power(self):
        charm = Charm.objects.create(
            name="Charm to edit",
            description="Stored description",
            rank=2,
            arete=3,
            power=self.effect,
        )
        WonderResonanceRating.objects.create(wonder=charm, resonance=self.resonance, rating=2)

        form = WonderForm(instance=charm)

        self.assertEqual(form.fields["rank"].label, "Rank")
        self.assertEqual(form["name"].value(), charm.name)
        self.assertEqual(form["description"].value(), charm.description)
        self.assertEqual(form["rank"].value(), charm.rank)
        self.assertEqual(form["arete"].value(), charm.arete)
        self.assertEqual(form["wonder_type"].value(), charm.type)
        self.assertEqual(form.effect_formset.initial_form_count(), 1)
        self.assertEqual(form.effect_formset.forms[0]["select"].value(), self.effect.pk)
        self.assertEqual(form.resonance_formset.forms[0]["resonance"].value(), self.resonance.name)

    def test_missing_management_rows_cannot_clear_a_talismans_powers(self):
        second = Effect.objects.create(name="Another effect", mind=1)
        talisman = Talisman.objects.create(name="Existing Talisman", rank=2, arete=2)
        talisman.powers.add(self.effect, second)
        data = self._get_basic_form_data(
            wonder_type="talisman",
            rank=2,
            arete=2,
            **{"effects-TOTAL_FORMS": "0", "resonance-0-rating": "2"},
        )
        form = WonderForm(data=data, instance=talisman)

        display = WonderForm(instance=talisman)
        self.assertCountEqual(
            [row["select"].value() for row in display.effect_formset.initial_forms],
            [self.effect.pk, second.pk],
        )
        self.assertFalse(form.is_valid())
        self.assertIn("Include the Wonder's existing powers", form.non_field_errors()[0])
        with self.assertRaises(ValueError):
            form.save()
        self.assertCountEqual(talisman.powers.all(), [self.effect, second])

    def test_create_mode_budgets_the_new_power_even_with_an_existing_selection(self):
        charm = Charm.objects.create(name="Existing Charm", rank=1, arete=1, power=self.effect)
        data = self._get_basic_form_data(
            **{
                "effects-INITIAL_FORMS": "1",
                "effects-0-select_or_create": "on",
                "effects-0-name": "Replacement",
                "effects-0-entropy": "2",
            }
        )

        form = WonderForm(data=data, instance=charm)
        self.assertFalse(form.is_valid())
        self.assertIn("maximum cost is 1", form.non_field_errors()[0])

        data["effects-0-entropy"] = "1"
        form = WonderForm(data=data, instance=charm)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.save().power.name, "Replacement")
        self.effect.refresh_from_db()
        self.assertEqual(self.effect.name, "Test Effect")

    def test_power_failure_rolls_back_a_new_wonder_and_resonance(self):
        data = self._get_basic_form_data(
            **{
                "resonance-0-resonance": "New resonance",
                "effects-0-select_or_create": "on",
                "effects-0-name": "New power",
            }
        )
        form = WonderForm(data=data)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertFalse(Resonance.objects.filter(name="New resonance").exists())

        with patch.object(Effect, "save", side_effect=ValueError("Power could not be saved")):
            with self.assertRaisesMessage(ValueError, "Power could not be saved"):
                form.save()

        self.assertFalse(Charm.objects.exists())
        self.assertFalse(Resonance.objects.filter(name="New resonance").exists())


class TestWonderFormSave(TestCase):
    """Test WonderForm save method."""

    @classmethod
    def setUpTestData(cls):
        """Create resonance for testing."""
        cls.resonance = Resonance.objects.create(name="Dynamic", entropy=True)

    def setUp(self):
        """Create an effect for testing."""
        self.effect = Effect.objects.create(name="Test Effect", entropy=1)

    def _get_valid_form_data(self, wonder_type="charm"):
        """Helper to create valid form data."""
        data = {
            "wonder_type": wonder_type,
            "name": "Test Wonder",
            "description": "A test wonder",
            "rank": 1,
            "arete": 1,
            # Resonance formset - management form
            "resonance-TOTAL_FORMS": "1",
            "resonance-INITIAL_FORMS": "0",
            "resonance-MIN_NUM_FORMS": "0",
            "resonance-MAX_NUM_FORMS": "1000",
            # Resonance form
            "resonance-0-resonance": str(self.resonance.pk),
            "resonance-0-rating": "1",
            # Effect formset - select existing effect
            "effects-TOTAL_FORMS": "1",
            "effects-INITIAL_FORMS": "0",
            "effects-MIN_NUM_FORMS": "0",
            "effects-MAX_NUM_FORMS": "1000",
            "effects-0-select": str(self.effect.pk),
            "effects-0-name": "dummy",
        }
        return data

    def test_save_without_validation_does_not_raise_key_error(self):
        """Test that save() without clean() does not raise KeyError.

        This test verifies the fix for issue #1054: the save() method uses
        cleaned_data.get("wonder_type") to determine which class to instantiate.
        If save() is called without is_valid()/clean(), cleaned_data doesn't
        exist and this would fail.
        """
        form = WonderForm(data=self._get_valid_form_data())
        # Do NOT call is_valid() - this simulates calling save without validation
        # The form should handle this gracefully

        # This should not raise an AttributeError or KeyError
        try:
            wonder = form.save(commit=False)
            # If we get here, the form handled missing cleaned_data gracefully
            self.assertIsNotNone(wonder)
        except (AttributeError, KeyError) as e:
            if "cleaned_data" in str(e) or "wonder_type" in str(e):
                self.fail(
                    "save() raised error for undefined cleaned_data - "
                    "is_valid()/clean() was not called first"
                )
            raise

    def test_save_creates_charm_after_validation(self):
        """Test that save creates a charm after proper validation."""
        data = self._get_valid_form_data(wonder_type="charm")

        form = WonderForm(data=data)
        self.assertTrue(form.is_valid(), f"Form errors: {form.errors}")

        wonder = form.save()

        self.assertIsNotNone(wonder)
        self.assertIsInstance(wonder, Charm)
        self.assertEqual(wonder.name, "Test Wonder")
        self.assertEqual(wonder.rank, 1)

    def test_save_creates_artifact_after_validation(self):
        """Test that save creates an artifact after proper validation."""
        # For artifacts, set arete=0 (they don't require arete)
        data = self._get_valid_form_data(wonder_type="artifact")
        data["arete"] = "0"  # Artifacts with 0 arete

        form = WonderForm(data=data)
        self.assertTrue(form.is_valid(), f"Form errors: {form.errors}")

        wonder = form.save()

        self.assertIsNotNone(wonder)
        self.assertIsInstance(wonder, Artifact)
        self.assertEqual(wonder.name, "Test Wonder")

    def test_save_creates_talisman_after_validation(self):
        """Test that save creates a talisman after proper validation."""
        data = self._get_valid_form_data(wonder_type="talisman")

        form = WonderForm(data=data)
        self.assertTrue(form.is_valid(), f"Form errors: {form.errors}")

        wonder = form.save()

        self.assertIsNotNone(wonder)
        self.assertIsInstance(wonder, Talisman)
        self.assertEqual(wonder.name, "Test Wonder")

    def test_save_commit_false_does_not_save_to_db(self):
        """Test that save(commit=False) does not save to database."""
        data = self._get_valid_form_data()

        form = WonderForm(data=data)
        self.assertTrue(form.is_valid())

        wonder = form.save(commit=False)

        self.assertIsNone(wonder.pk)

    def test_save_saves_resonance_formset(self):
        """Test that save also saves resonance formset."""
        data = self._get_valid_form_data()

        form = WonderForm(data=data)
        self.assertTrue(form.is_valid())

        wonder = form.save()

        # Check that resonance was saved

        resonance_ratings = WonderResonanceRating.objects.filter(wonder=wonder)
        self.assertEqual(resonance_ratings.count(), 1)
        self.assertEqual(resonance_ratings.first().rating, 1)

    def test_save_with_effect_for_charm(self):
        """Test that save correctly associates an effect with a charm."""
        data = self._get_valid_form_data(wonder_type="charm")
        # Create effect via the form
        data["effects-0-select_or_create"] = "on"
        data["effects-0-name"] = "Test Power"
        data["effects-0-entropy"] = "1"

        form = WonderForm(data=data)
        self.assertTrue(form.is_valid(), f"Form errors: {form.errors}")

        wonder = form.save()

        # Charms have a single power field
        self.assertIsNotNone(wonder.power)
        self.assertEqual(wonder.power.name, "Test Power")


class TestWonderFormIsValid(TestCase):
    """Test WonderForm is_valid method with formsets."""

    @classmethod
    def setUpTestData(cls):
        """Create resonance for testing."""
        cls.resonance = Resonance.objects.create(name="Dynamic", entropy=True)

    def setUp(self):
        """Create an effect for testing."""
        self.effect = Effect.objects.create(name="Test Effect", entropy=1)

    def test_is_valid_checks_resonance_formset(self):
        """Test that is_valid checks resonance formset validity."""
        data = {
            "wonder_type": "charm",
            "name": "Test Charm",
            "description": "A test charm",
            "rank": 1,
            "arete": 1,
            # Missing resonance management form - invalid
            # Effect formset - management form
            "effects-TOTAL_FORMS": "1",
            "effects-INITIAL_FORMS": "0",
            "effects-MIN_NUM_FORMS": "0",
            "effects-MAX_NUM_FORMS": "1000",
            "effects-0-select": str(self.effect.pk),
            "effects-0-name": "dummy",
        }

        form = WonderForm(data=data)

        self.assertFalse(form.is_valid())

    def test_is_valid_checks_effect_formset(self):
        """Test that is_valid checks effect formset validity."""
        data = {
            "wonder_type": "charm",
            "name": "Test Charm",
            "description": "A test charm",
            "rank": 1,
            "arete": 1,
            # Resonance formset
            "resonance-TOTAL_FORMS": "1",
            "resonance-INITIAL_FORMS": "0",
            "resonance-MIN_NUM_FORMS": "0",
            "resonance-MAX_NUM_FORMS": "1000",
            "resonance-0-resonance": str(self.resonance.pk),
            "resonance-0-rating": "1",
            # Missing effect management form - invalid
        }

        form = WonderForm(data=data)

        self.assertFalse(form.is_valid())


class TestWonderFormFormsetErrorPropagation(TestCase):
    """Test that formset errors are properly propagated to form errors.

    Issue #1067: When nested formsets have validation errors, those errors
    should be clearly communicated to the user through the parent form's
    error system.
    """

    @classmethod
    def setUpTestData(cls):
        """Create resonance for testing."""
        cls.resonance = Resonance.objects.create(name="Dynamic", entropy=True)

    def setUp(self):
        """Create an effect for testing."""
        self.effect = Effect.objects.create(name="Test Effect", entropy=1)

    def _get_valid_form_data(self, wonder_type="charm"):
        """Helper to create valid form data."""
        data = {
            "wonder_type": wonder_type,
            "name": "Test Wonder",
            "description": "A test wonder",
            "rank": 1,
            "arete": 1,
            # Resonance formset - management form
            "resonance-TOTAL_FORMS": "1",
            "resonance-INITIAL_FORMS": "0",
            "resonance-MIN_NUM_FORMS": "0",
            "resonance-MAX_NUM_FORMS": "1000",
            # Resonance form
            "resonance-0-resonance": str(self.resonance.pk),
            "resonance-0-rating": "1",
            # Effect formset - select existing effect
            "effects-TOTAL_FORMS": "1",
            "effects-INITIAL_FORMS": "0",
            "effects-MIN_NUM_FORMS": "0",
            "effects-MAX_NUM_FORMS": "1000",
            "effects-0-select": str(self.effect.pk),
            "effects-0-name": "dummy",
        }
        return data

    def test_invalid_resonance_formset_propagates_error(self):
        """Test that invalid resonance formset adds an error to the form.

        When the resonance formset is invalid, the form should have a
        clear error message about resonance errors.
        """
        data = self._get_valid_form_data()
        # Make resonance formset invalid with bad rating
        data["resonance-0-rating"] = "999"  # Invalid: max is 5

        form = WonderForm(data=data)

        self.assertFalse(form.is_valid())
        # Check that there's an error message about resonance
        all_errors = str(form.errors) + str(form.non_field_errors())
        self.assertTrue(
            "resonance" in all_errors.lower(),
            f"Expected resonance error in form.errors, got: {form.errors}, non_field_errors: {form.non_field_errors()}",
        )

    def test_invalid_effect_formset_propagates_error(self):
        """Test that invalid effect formset adds an error to the form.

        When the effect formset is invalid, the form should have a
        clear error message about effect errors.
        """
        data = self._get_valid_form_data()
        # Make effect formset invalid by using create mode with invalid data
        data["effects-0-select_or_create"] = "on"
        data["effects-0-select"] = ""
        data["effects-0-name"] = ""  # Required field when creating

        form = WonderForm(data=data)

        self.assertFalse(form.is_valid())
        # Check that there's an error message about effect
        all_errors = str(form.errors) + str(form.non_field_errors())
        self.assertTrue(
            "effect" in all_errors.lower(),
            f"Expected effect error in form.errors, got: {form.errors}, non_field_errors: {form.non_field_errors()}",
        )
