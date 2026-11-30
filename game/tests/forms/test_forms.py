"""Tests for game app forms."""

from datetime import date, datetime, timezone
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils.timezone import now

from characters.models.core.human import Human
from core.constants import GameLine
from game.forms import (
    AddCharForm,
    ChronicleCharacterCreationForm,
    ChronicleItemCreationForm,
    ChronicleLocationCreationForm,
    JournalEntryForm,
    PostForm,
    SceneCreationForm,
    StoryForm,
    STResponseForm,
    WeeklyXPRequestForm,
)
from game.models import (
    Chronicle,
    Gameline,
    Journal,
    JournalEntry,
    ObjectType,
    Post,
    Scene,
    STRelationship,
    Week,
    WeeklyXPRequest,
)
from locations.models.core import LocationModel


class ChronicleObjectCreationFormsTests(TestCase):
    def test_character_exclusions_apply_only_to_character_choices(self):
        storyteller = User.objects.create_user("head-st")
        chronicle = Chronicle.objects.create(name="Chronicle", head_st=storyteller)
        for category in ("char", "loc", "obj"):
            ObjectType.objects.create(name="cabal", type=category, gameline=GameLine.MTA)
        ObjectType.objects.create(name="mage", type="char", gameline=GameLine.MTA)

        cases = (
            (ChronicleCharacterCreationForm, "char_type", {"mage": "Mage"}, False),
            (ChronicleLocationCreationForm, "loc_type", {"cabal": "Cabal"}, True),
            (ChronicleItemCreationForm, "item_type", {"cabal": "Cabal"}, True),
        )
        for form_class, field_name, choices, allowed in cases:
            with self.subTest(form=form_class):
                form = form_class(chronicle=chronicle, user=storyteller)
                self.assertEqual(dict(form.fields[field_name].choices_map[GameLine.MTA]), choices)

                bound = form_class(
                    {"gameline": GameLine.MTA, field_name: "cabal"},
                    chronicle=chronicle,
                    user=storyteller,
                )
                self.assertEqual(bound.is_valid(), allowed, bound.errors)


class TestSceneCreationForm(TestCase):
    """Tests for SceneCreationForm."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.st = User.objects.create_user(
            username="stuser", email="st@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.gameline = Gameline.objects.create(name="Mage: the Ascension")
        STRelationship.objects.create(
            user=self.st,
            chronicle=self.chronicle,
            gameline=self.gameline,
        )
        self.location = LocationModel.objects.create(
            name="Test Location",
            chronicle=self.chronicle,
        )

    def test_form_filters_locations_by_chronicle(self):
        """Test that location queryset is filtered by chronicle."""
        other_chronicle = Chronicle.objects.create(name="Other Chronicle")
        other_location = LocationModel.objects.create(
            name="Other Location",
            chronicle=other_chronicle,
        )

        form = SceneCreationForm(chronicle=self.chronicle)

        self.assertIn(self.location, form.fields["location"].queryset)
        self.assertNotIn(other_location, form.fields["location"].queryset)

    def test_form_valid_data(self):
        """Test form with valid data."""
        form = SceneCreationForm(
            data={
                "name": "Test Scene",
                "location": self.location.pk,
                "date_of_scene": "2024-01-15",
                "gameline": "mta",
            },
            chronicle=self.chronicle,
        )
        self.assertTrue(form.is_valid())

    def test_form_requires_name(self):
        """Test form requires name field."""
        form = SceneCreationForm(
            data={
                "name": "",
                "location": self.location.pk,
                "date_of_scene": "2024-01-15",
                "gameline": "mta",
            },
            chronicle=self.chronicle,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("name", form.errors)

    def test_form_requires_location(self):
        """Test form requires location field."""
        form = SceneCreationForm(
            data={
                "name": "Test Scene",
                "location": "",
                "date_of_scene": "2024-01-15",
                "gameline": "mta",
            },
            chronicle=self.chronicle,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("location", form.errors)


class TestAddCharForm(TestCase):
    """Tests for AddCharForm."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.other_user = User.objects.create_user(
            username="otheruser", email="other@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.location = LocationModel.objects.create(
            name="Test Location",
            chronicle=self.chronicle,
        )
        self.scene = Scene.objects.create(
            name="Test Scene",
            chronicle=self.chronicle,
            location=self.location,
        )
        self.character = Human.objects.create(
            name="Test Character",
            owner=self.user,
            chronicle=self.chronicle,
        )
        self.other_character = Human.objects.create(
            name="Other Character",
            owner=self.other_user,
            chronicle=self.chronicle,
        )

    def test_form_filters_characters_by_owner(self):
        """Test that character queryset is filtered by owner."""
        form = AddCharForm(user=self.user, scene=self.scene)

        self.assertIn(self.character, form.fields["character_to_add"].queryset)
        self.assertNotIn(self.other_character, form.fields["character_to_add"].queryset)

    def test_form_excludes_characters_already_in_scene(self):
        """Test that characters already in scene are excluded."""
        self.scene.characters.add(self.character)

        form = AddCharForm(user=self.user, scene=self.scene)

        self.assertNotIn(self.character, form.fields["character_to_add"].queryset)

    def test_form_filters_by_chronicle(self):
        """Test that only characters from scene's chronicle are shown."""
        other_chronicle = Chronicle.objects.create(name="Other Chronicle")
        other_char = Human.objects.create(
            name="Other Chronicle Char",
            owner=self.user,
            chronicle=other_chronicle,
        )

        form = AddCharForm(user=self.user, scene=self.scene)

        self.assertIn(self.character, form.fields["character_to_add"].queryset)
        self.assertNotIn(other_char, form.fields["character_to_add"].queryset)


class TestPostForm(TestCase):
    """Tests for PostForm."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.location = LocationModel.objects.create(
            name="Test Location",
            chronicle=self.chronicle,
        )
        self.scene = Scene.objects.create(
            name="Test Scene",
            chronicle=self.chronicle,
            location=self.location,
        )
        self.character = Human.objects.create(
            name="Test Character",
            owner=self.user,
            chronicle=self.chronicle,
        )
        self.scene.characters.add(self.character)

    def test_form_filters_characters_in_scene(self):
        """Test that character queryset includes only scene characters."""
        other_char = Human.objects.create(
            name="Other Character",
            owner=self.user,
            chronicle=self.chronicle,
        )

        form = PostForm(user=self.user, scene=self.scene)

        self.assertIn(self.character, form.fields["character"].queryset)
        self.assertNotIn(other_char, form.fields["character"].queryset)

    def test_form_valid_data(self):
        """Test form with valid data."""
        form = PostForm(
            data={
                "character": self.character.pk,
                "display_name": "",
                "message": "Hello, world!",
            },
            user=self.user,
            scene=self.scene,
        )
        self.assertTrue(form.is_valid())

    def test_form_rejects_empty_message(self):
        """Test form rejects empty message."""
        form = PostForm(
            data={
                "character": self.character.pk,
                "display_name": "",
                "message": "",
            },
            user=self.user,
            scene=self.scene,
        )
        self.assertFalse(form.is_valid())

    def test_form_rejects_whitespace_only_message(self):
        """Test form rejects whitespace-only message."""
        form = PostForm(
            data={
                "character": self.character.pk,
                "display_name": "",
                "message": "   ",
            },
            user=self.user,
            scene=self.scene,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("message", form.errors)

    def test_form_character_not_required_when_single_character(self):
        """Test form accepts no character when user has only one character in scene."""
        # User has only one character in the scene, so character is optional
        form = PostForm(
            data={
                "character": "",
                "display_name": "",
                "message": "Hello!",
            },
            user=self.user,
            scene=self.scene,
        )
        self.assertTrue(form.is_valid())

    def test_form_character_required_when_multiple_characters(self):
        """Test form requires character when user has multiple characters in scene."""
        # Add a second character for this user
        second_char = Human.objects.create(
            name="Second Character",
            owner=self.user,
            chronicle=self.chronicle,
        )
        self.scene.characters.add(second_char)

        form = PostForm(
            data={
                "character": "",
                "display_name": "",
                "message": "Hello!",
            },
            user=self.user,
            scene=self.scene,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("character", form.errors)

    def test_form_valid_with_character_when_multiple(self):
        """Test form accepts character selection when user has multiple in scene."""
        second_char = Human.objects.create(
            name="Second Character",
            owner=self.user,
            chronicle=self.chronicle,
        )
        self.scene.characters.add(second_char)

        form = PostForm(
            data={
                "character": self.character.pk,
                "display_name": "",
                "message": "Hello!",
            },
            user=self.user,
            scene=self.scene,
        )
        self.assertTrue(form.is_valid())


class TestStoryForm(TestCase):
    """Tests for StoryForm."""

    def test_form_valid_data(self):
        """Test form with valid data."""
        form = StoryForm(data={"name": "Epic Quest"})
        self.assertTrue(form.is_valid())

    def test_form_requires_name(self):
        """Test form requires name."""
        form = StoryForm(data={"name": ""})
        self.assertFalse(form.is_valid())
        self.assertIn("name", form.errors)

    def test_form_has_placeholder(self):
        """Test form name field has placeholder."""
        form = StoryForm()
        self.assertEqual(
            form.fields["name"].widget.attrs.get("placeholder"),
            "Story Name",
        )


class TestJournalEntryForm(TestCase):
    """Tests for JournalEntryForm."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.character = Human.objects.create(
            name="Test Character",
            owner=self.user,
        )
        self.journal, _ = Journal.objects.get_or_create(character=self.character)

    def test_form_valid_data(self):
        """Test form with valid data."""
        form = JournalEntryForm(
            data={
                "date": "2024-01-15",
                "message": "Today was interesting...",
            },
            instance=self.journal,
        )
        self.assertTrue(form.is_valid())

    def test_form_save_creates_entry(self):
        """Test form save creates journal entry."""
        form = JournalEntryForm(
            data={
                "date": "2024-01-15",
                "message": "A new entry",
            },
            instance=self.journal,
        )
        self.assertTrue(form.is_valid())
        entry = form.save()
        self.assertIsNotNone(entry)
        self.assertEqual(entry.journal, self.journal)
        self.assertIn("A new entry", entry.message)


class TestSTResponseForm(TestCase):
    """Tests for STResponseForm."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.character = Human.objects.create(
            name="Test Character",
            owner=self.user,
        )
        self.journal, _ = Journal.objects.get_or_create(character=self.character)
        self.entry = JournalEntry.objects.create(
            journal=self.journal,
            message="Player entry",
            date=now(),
        )

    def test_form_valid_data(self):
        """Test form with valid data."""
        form = STResponseForm(
            data={"st_message": "ST response here"},
            entry=self.entry,
        )
        self.assertTrue(form.is_valid())

    def test_form_save_updates_entry(self):
        """Test form save updates entry st_message."""
        form = STResponseForm(
            data={"st_message": "Good job!"},
            entry=self.entry,
        )
        self.assertTrue(form.is_valid())
        form.save()
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.st_message, "Good job!")


class TestWeeklyXPRequestForm(TestCase):
    """Tests for WeeklyXPRequestForm."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.location = LocationModel.objects.create(
            name="Test Location",
            chronicle=self.chronicle,
        )
        self.character = Human.objects.create(
            name="Test Character",
            owner=self.user,
            chronicle=self.chronicle,
        )
        self.week = Week.objects.create(end_date=date(2024, 1, 14))
        self.week.characters.add(self.character)
        self.scene = Scene.objects.create(
            name="Test Scene",
            chronicle=self.chronicle,
            location=self.location,
            finished=True,
        )
        self.scene.characters.add(self.character)
        Post.objects.create(
            character=self.character,
            display_name="Test",
            scene=self.scene,
            message="Test post",
            datetime_created=datetime(2024, 1, 10, tzinfo=timezone.utc),
        )

    def test_form_initialization(self):
        """Test form initializes with correct querysets."""
        form = WeeklyXPRequestForm(character=self.character, week=self.week)

        self.assertEqual(
            list(form.fields),
            [
                "finishing",
                "learning",
                "rp",
                "focus",
                "standingout",
                "learning_scene",
                "rp_scene",
                "focus_scene",
                "standingout_scene",
            ],
        )
        for field in ("learning_scene", "rp_scene", "focus_scene", "standingout_scene"):
            with self.subTest(field=field):
                self.assertQuerySetEqual(form.fields[field].queryset, [self.scene])

    def test_claimed_criteria_without_scenes_get_model_errors_on_each_scene_field(self):
        form = WeeklyXPRequestForm(
            data={"learning": True, "rp": True, "focus": True, "standingout": True},
            character=self.character,
            week=self.week,
        )

        self.assertFalse(form.is_valid())
        self.assertEqual(
            dict(form.errors),
            {
                "learning_scene": ["Learning scene required when learning XP is claimed"],
                "rp_scene": ["RP scene required when RP XP is claimed"],
                "focus_scene": ["Focus scene required when focus XP is claimed"],
                "standingout_scene": [
                    "Standing out scene required when standing out XP is claimed"
                ],
            },
        )

    def test_form_player_save(self):
        """Test player_save sets finishing and creates request."""
        form = WeeklyXPRequestForm(
            data={
                "finishing": False,  # player_save should set this to True
                "learning": False,
                "rp": False,
                "focus": False,
                "standingout": False,
            },
            character=self.character,
            week=self.week,
        )
        self.assertTrue(form.is_valid())
        request = form.player_save()

        self.assertTrue(request.finishing)
        self.assertEqual(request.character, self.character)
        self.assertEqual(request.week, self.week)
        self.assertFalse(request.approved)

    def test_form_st_save_approves_and_awards_xp(self):
        request = WeeklyXPRequest.objects.create(
            week=self.week,
            character=self.character,
            finishing=True,
        )
        data = {"finishing": False}
        for criterion in ("learning", "rp", "focus", "standingout"):
            data[criterion] = True
            data[f"{criterion}_scene"] = str(self.scene.pk)
        form = WeeklyXPRequestForm(
            data=data,
            character=self.character,
            week=self.week,
            instance=request,
        )

        self.assertTrue(form.is_valid(), form.errors)
        with patch.object(
            WeeklyXPRequest, "approve", autospec=True, side_effect=WeeklyXPRequest.approve
        ) as approve:
            self.assertIs(form.st_save(), request)
        approve.assert_called_once_with(
            request,
            xp_data={
                "finishing": False,
                "learning": True,
                "learning_scene": self.scene,
                "rp": True,
                "rp_scene": self.scene,
                "focus": True,
                "focus_scene": self.scene,
                "standingout": True,
                "standingout_scene": self.scene,
            },
        )
        request.refresh_from_db()
        self.character.refresh_from_db()

        self.assertTrue(request.approved)
        self.assertFalse(request.finishing)
        self.assertEqual(self.character.xp, 4)
        for criterion in ("learning", "rp", "focus", "standingout"):
            with self.subTest(criterion=criterion):
                self.assertTrue(getattr(request, criterion))
                self.assertEqual(getattr(request, f"{criterion}_scene"), self.scene)

    def test_invalid_scene_choice_and_st_save_leave_request_and_xp_untouched(self):
        outside_week = Scene.objects.create(
            name="Outside this week", finished=True, chronicle=self.chronicle
        )
        outside_week.characters.add(self.character)
        Post.objects.create(
            scene=outside_week,
            character=self.character,
            display_name="Test",
            datetime_created=datetime(2024, 1, 1, tzinfo=timezone.utc),
        )
        request = WeeklyXPRequest.objects.create(week=self.week, character=self.character)
        form = WeeklyXPRequestForm(
            data={"learning": True, "learning_scene": str(outside_week.pk)},
            character=self.character,
            week=self.week,
            instance=request,
        )

        with self.assertRaises(ValueError):
            form.st_save()

        self.assertEqual(list(form.errors), ["learning_scene"])
        self.assertIn(
            "invalid_choice", [error.code for error in form.errors.as_data()["learning_scene"]]
        )
        request.refresh_from_db()
        self.character.refresh_from_db()
        self.assertFalse(request.approved)
        self.assertFalse(request.learning)
        self.assertEqual(self.character.xp, 0)
