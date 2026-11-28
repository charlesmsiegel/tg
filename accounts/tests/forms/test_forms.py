"""Tests for accounts forms."""

from django.contrib.auth.models import User
from django.test import TestCase

from accounts.forms import (
    CustomAuthenticationForm,
    CustomUserCreationForm,
    FreebieAwardForm,
    ProfileUpdateForm,
    SceneXP,
    StoryXP,
)
from characters.models.core.human import Human
from core.constants import HeadingChoices
from game.models import Chronicle, Scene, Story
from locations.models.core import LocationModel


class TestCustomUserCreationForm(TestCase):
    """Test CustomUserCreationForm validation and behavior."""

    def test_valid_form(self):
        """Test form with valid data."""
        form = CustomUserCreationForm(
            data={
                "username": "newuser",
                "email": "new@test.com",
                "password1": "testpass123!",
                "password2": "testpass123!",
            }
        )
        self.assertTrue(form.is_valid())

    def test_username_email_must_be_different(self):
        """Test that username and email cannot be the same."""
        form = CustomUserCreationForm(
            data={
                "username": "same@test.com",
                "email": "same@test.com",
                "password1": "testpass123!",
                "password2": "testpass123!",
            }
        )
        self.assertFalse(form.is_valid())
        self.assertIn("Username and Email must be distinct", str(form.errors))

    def test_password_mismatch(self):
        """Test that mismatched passwords are rejected."""
        form = CustomUserCreationForm(
            data={
                "username": "newuser",
                "email": "new@test.com",
                "password1": "testpass123!",
                "password2": "differentpass123!",
            }
        )
        self.assertFalse(form.is_valid())

    def test_email_is_optional(self):
        """Test that email field is optional."""
        form = CustomUserCreationForm(
            data={
                "username": "newuser",
                "email": "",
                "password1": "testpass123!",
                "password2": "testpass123!",
            }
        )
        self.assertTrue(form.is_valid())

    def test_form_saves_email(self):
        """Test that form properly saves email."""
        form = CustomUserCreationForm(
            data={
                "username": "newuser",
                "email": "new@test.com",
                "password1": "testpass123!",
                "password2": "testpass123!",
            }
        )
        user = form.save()
        self.assertEqual(user.email, "new@test.com")

    def test_form_has_tg_form_control_class(self):
        """Test that form fields have tg-form-control class."""
        form = CustomUserCreationForm()
        self.assertIn("tg-form-control", form.fields["username"].widget.attrs.get("class", ""))
        self.assertIn("tg-form-control", form.fields["email"].widget.attrs.get("class", ""))


class TestProfileUpdateForm(TestCase):
    """Test ProfileUpdateForm validation."""

    def setUp(self):
        self.user = User.objects.create_user("testuser", "test@test.com", "password")
        self.profile = self.user.profile

    def test_valid_form(self):
        """Test form with valid data."""
        form = ProfileUpdateForm(
            data={
                "preferred_heading": "mta_heading",
                "theme": "dark",
                "highlight_text": True,
                "discord_id": "user#1234",
                "lines": "No torture scenes",
                "veils": "No graphic violence",
                "discord_toggle": True,
                "lines_toggle": True,
                "veils_toggle": False,
            },
            instance=self.profile,
        )
        self.assertTrue(form.is_valid())

    def test_all_theme_choices_valid(self):
        """Test that all theme choices are valid."""
        for theme in ["light", "dark"]:
            form = ProfileUpdateForm(
                data={
                    "preferred_heading": "wod_heading",
                    "theme": theme,
                    "highlight_text": True,
                    "discord_id": "",
                    "lines": "",
                    "veils": "",
                    "discord_toggle": False,
                    "lines_toggle": False,
                    "veils_toggle": False,
                },
                instance=self.profile,
            )
            self.assertTrue(form.is_valid(), f"Theme {theme} should be valid")

    def test_all_heading_choices_valid(self):
        """Every offered heading validates, Demon's included (U16)."""
        headings = [key for key, _ in HeadingChoices.CHOICES]
        self.assertIn("dtf_heading", headings)
        for heading in headings:
            form = ProfileUpdateForm(
                data={
                    "preferred_heading": heading,
                    "theme": "light",
                    "highlight_text": True,
                    "discord_id": "",
                    "lines": "",
                    "veils": "",
                    "discord_toggle": False,
                    "lines_toggle": False,
                    "veils_toggle": False,
                },
                instance=self.profile,
            )
            self.assertTrue(form.is_valid(), f"Heading {heading} should be valid")

    def test_discord_id_optional(self):
        """Test that discord_id is optional."""
        form = ProfileUpdateForm(
            data={
                "preferred_heading": "wod_heading",
                "theme": "light",
                "highlight_text": True,
                "discord_id": "",
                "lines": "",
                "veils": "",
                "discord_toggle": False,
                "lines_toggle": False,
                "veils_toggle": False,
            },
            instance=self.profile,
        )
        self.assertTrue(form.is_valid())


class TestSceneXPForm(TestCase):
    """Test SceneXP form for awarding XP."""

    def setUp(self):
        self.user = User.objects.create_user("testuser", "test@test.com", "password")
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.location = LocationModel.objects.create(name="Test Location", chronicle=self.chronicle)
        self.scene = Scene.objects.create(
            name="Test Scene", chronicle=self.chronicle, location=self.location
        )
        self.char1 = Human.objects.create(
            name="Character One",
            owner=self.user,
            chronicle=self.chronicle,
            concept="Test",
        )
        self.char2 = Human.objects.create(
            name="Character Two",
            owner=self.user,
            chronicle=self.chronicle,
            concept="Test",
        )
        self.npc = Human.objects.create(
            name="NPC Character",
            owner=self.user,
            chronicle=self.chronicle,
            concept="Test",
            npc=True,
        )
        self.scene.characters.add(self.char1, self.char2, self.npc)

    def test_form_creates_fields_for_non_npc_characters(self):
        """Test that form creates fields for non-NPC characters only."""
        form = SceneXP(scene=self.scene)
        self.assertCountEqual(
            [field.name for field in form.visible_fields()],
            [f"character_{self.char1.pk}", f"character_{self.char2.pk}"],
        )

    def test_same_named_characters_have_distinct_fields_and_clean_without_queries(self):
        self.char2.name = self.char1.name
        self.char2.save(update_fields=["name"])
        first_field = f"character_{self.char1.pk}"
        second_field = f"character_{self.char2.pk}"
        form = SceneXP(data={"award_version": "1", first_field: "on"}, scene=self.scene)

        self.assertCountEqual(
            [field.name for field in form.visible_fields()], [first_field, second_field]
        )
        self.assertEqual(form.fields[first_field].label, self.char1.name)
        self.assertEqual(form.fields[second_field].label, self.char2.name)
        with self.assertNumQueries(0):
            self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data, {self.char1: True, self.char2: False})

    def test_form_awards_xp_to_selected_characters(self):
        """Test that form awards XP correctly."""
        form = SceneXP(
            data={"award_version": "1", f"character_{self.char1.pk}": "on"},
            scene=self.scene,
        )
        self.assertTrue(form.is_valid())
        form.save()
        self.char1.refresh_from_db()
        self.char2.refresh_from_db()
        self.scene.refresh_from_db()
        self.assertEqual(self.char1.xp, 1)
        self.assertEqual(self.char2.xp, 0)
        self.assertTrue(self.scene.xp_given)

    def test_form_marks_scene_xp_given(self):
        """Test that scene is marked as XP given."""
        form = SceneXP(data={"award_version": "1"}, scene=self.scene)
        self.assertTrue(form.is_valid())
        form.save()
        self.scene.refresh_from_db()
        self.assertTrue(self.scene.xp_given)


class TestFreebieAwardForm(TestCase):
    """Test FreebieAwardForm for awarding freebie points."""

    def setUp(self):
        self.user = User.objects.create_user("testuser", "test@test.com", "password")
        self.char = Human.objects.create(name="Test Character", owner=self.user, concept="Test")

    def test_valid_freebie_award(self):
        """Test valid freebie award."""
        initial_freebies = self.char.freebies  # Default is 15
        form = FreebieAwardForm(data={"backstory_freebies": 10}, character=self.char)
        self.assertTrue(form.is_valid())
        form.save()
        self.char.refresh_from_db()
        # Backstory freebies are added to existing freebies
        self.assertEqual(self.char.freebies, initial_freebies + 10)
        self.assertTrue(self.char.freebies_approved)

    def test_freebie_award_max_15(self):
        """Test that maximum freebie award is 15."""
        form = FreebieAwardForm(data={"backstory_freebies": 16}, character=self.char)
        self.assertFalse(form.is_valid())

    def test_freebie_award_min_0(self):
        """Test that minimum freebie award is 0."""
        form = FreebieAwardForm(data={"backstory_freebies": -1}, character=self.char)
        self.assertFalse(form.is_valid())

    def test_freebie_award_adds_to_existing(self):
        """Test that freebie award adds to existing freebies."""
        self.char.freebies = 5
        self.char.save()
        form = FreebieAwardForm(data={"backstory_freebies": 10}, character=self.char)
        form.is_valid()
        form.save()
        self.char.refresh_from_db()
        self.assertEqual(self.char.freebies, 15)


class TestStoryXPForm(TestCase):
    """Test StoryXP form for awarding story XP."""

    def setUp(self):
        self.user = User.objects.create_user("testuser", "test@test.com", "password")
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.story = Story.objects.create(name="Test Story")
        self.char1 = Human.objects.create(
            name="Character One",
            owner=self.user,
            chronicle=self.chronicle,
            concept="Test",
            status="App",
        )
        self.char2 = Human.objects.create(
            name="Character Two",
            owner=self.user,
            chronicle=self.chronicle,
            concept="Test",
            status="App",
        )

    def test_form_creates_fields_for_approved_characters(self):
        """Test that form creates fields for approved characters."""
        form = StoryXP(story=self.story)
        # Form creates fields for each character for success, danger, growth, drama, duration
        self.assertIn("Character One-success", form.fields)
        self.assertIn("Character One-danger", form.fields)
        self.assertIn("Character One-growth", form.fields)
        self.assertIn("Character One-drama", form.fields)
        self.assertIn("Character One-duration", form.fields)

    def test_rows_pair_each_character_with_its_fields_in_topic_order(self):
        form = StoryXP(story=self.story)
        rows = {char.name: [f.name for f in fields] for char, fields in form.rows()}
        self.assertEqual(
            rows["Character One"],
            [f"Character One-{topic}" for topic in StoryXP.TOPICS],
        )
        self.assertIn("Character Two", rows)

    def test_form_clean_processes_data_correctly(self):
        """Test that form clean method processes data into character dict."""
        form = StoryXP(
            data={
                "Character One-success": "on",
                "Character One-danger": "on",
                "Character One-growth": "",
                "Character One-drama": "",
                "Character One-duration": "2",
            },
            story=self.story,
        )
        self.assertTrue(form.is_valid())
        cleaned = form.cleaned_data
        self.assertIn(self.char1, cleaned)
        self.assertTrue(cleaned[self.char1]["success"])
        self.assertTrue(cleaned[self.char1]["danger"])
        self.assertFalse(cleaned[self.char1]["growth"])
        self.assertFalse(cleaned[self.char1]["drama"])
        self.assertEqual(cleaned[self.char1]["duration"], 2)

    def test_form_uses_cleaned_data_not_raw_post(self):
        """Test that form clean() uses cleaned_data instead of self.data."""
        # Submit using proper field names (matching form field definitions)
        form = StoryXP(
            data={
                "Character One-success": "on",
                "Character One-danger": "",
                "Character One-growth": "",
                "Character One-drama": "",
                "Character One-duration": "3",
                "Character Two-success": "",
                "Character Two-danger": "on",
                "Character Two-growth": "",
                "Character Two-drama": "",
                "Character Two-duration": "1",
            },
            story=self.story,
        )
        self.assertTrue(form.is_valid())
        cleaned = form.cleaned_data
        # Verify Character One data
        self.assertIn(self.char1, cleaned)
        self.assertTrue(cleaned[self.char1]["success"])
        self.assertFalse(cleaned[self.char1]["danger"])
        self.assertEqual(cleaned[self.char1]["duration"], 3)
        # Verify Character Two data
        self.assertIn(self.char2, cleaned)
        self.assertFalse(cleaned[self.char2]["success"])
        self.assertTrue(cleaned[self.char2]["danger"])
        self.assertEqual(cleaned[self.char2]["duration"], 1)

    def test_form_validates_duration_is_integer(self):
        """Test that duration field validates as integer."""
        form = StoryXP(
            data={
                "Character One-success": "",
                "Character One-danger": "",
                "Character One-growth": "",
                "Character One-drama": "",
                "Character One-duration": "not_an_integer",
            },
            story=self.story,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("Character One-duration", form.errors)


class TestCustomAuthenticationForm(TestCase):
    """Test CustomAuthenticationForm styling."""

    def test_form_has_tg_form_control_class(self):
        """Test that form fields have tg-form-control class."""
        form = CustomAuthenticationForm()
        self.assertIn("tg-form-control", form.fields["username"].widget.attrs.get("class", ""))
        self.assertIn("tg-form-control", form.fields["password"].widget.attrs.get("class", ""))
