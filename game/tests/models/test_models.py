"""
Additional tests for game models beyond existing tests.

Tests cover:
- Story model and methods
- Journal model
- Additional Chronicle functionality
- Additional Scene functionality
- Week and XP request edge cases
"""

from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

from django.conf import settings
from django.contrib.admin import AdminSite
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.test import RequestFactory, TestCase, TransactionTestCase
from django.test.utils import CaptureQueriesContext
from django.utils.timezone import now, override

from accounts.dashboard import ProfileDashboard
from characters.models.core import Human
from core.constants import GameLine, XPApprovalStatus
from core.models import CharacterTemplate
from game.admin import PostAdmin
from game.commands import MalformedDiceCommand
from game.models import (
    Chronicle,
    FreebieSpendingRecord,
    Gameline,
    Journal,
    JournalEntry,
    ObjectType,
    Post,
    Scene,
    SettingElement,
    Story,
    StoryXPRequest,
    STRelationship,
    UserSceneReadStatus,
    Week,
    WeeklyXPRequest,
    XPSpendingRequest,
    get_next_sunday,
)
from game.selectors import scene_post_window
from locations.models.core import LocationModel


class TestStory(TestCase):
    """Test the Story model."""

    def setUp(self):
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.user = User.objects.create_user(
            username="st", email="st@test.com", password="password"
        )

    def test_story_creation(self):
        """Test creating a story."""
        story = Story.objects.create(
            name="The Awakening",
        )
        self.assertEqual(story.name, "The Awakening")
        self.assertFalse(story.xp_given)

    def test_story_str_representation(self):
        """Test string representation of a story."""
        story = Story.objects.create(
            name="Test Story",
        )
        self.assertEqual(str(story), "Test Story")

    def test_story_xp_given_flag(self):
        """Test that stories track XP given status."""
        story = Story.objects.create(
            name="Story",
        )
        self.assertFalse(story.xp_given)
        story.xp_given = True
        story.save()
        story.refresh_from_db()
        self.assertTrue(story.xp_given)

    def test_story_get_absolute_url(self):
        """Test that stories have an absolute URL."""
        story = Story.objects.create(
            name="Test Story",
        )
        url = story.get_absolute_url()
        self.assertIn(str(story.pk), url)


class TestJournal(TestCase):
    """Test the Journal model."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="player", email="player@test.com", password="password"
        )
        self.character = Human.objects.create(
            name="Test Character",
            owner=self.user,
        )
        # Journal is auto-created by signal when character is created
        # Use get_or_create to handle both cases
        self.journal, _ = Journal.objects.get_or_create(
            character=self.character,
        )

    def test_journal_creation(self):
        """Test creating a journal for a character."""
        # Compare by pk since Journal.character is FK to CharacterModel (polymorphic)
        self.assertEqual(self.journal.character.pk, self.character.pk)

    def test_journal_str_representation(self):
        """Test string representation of a journal."""
        expected = f"{self.character.name}'s Journal"
        self.assertEqual(str(self.journal), expected)

    def test_journal_add_post(self):
        """Test adding entries to a journal."""
        entry = self.journal.add_post(now(), "Today was an interesting day...")
        self.assertIsNotNone(entry)
        self.assertEqual(entry.journal, self.journal)

    def test_journal_add_post_raises_for_a_malformed_roll(self):
        self.character.temporary_willpower = 3
        self.character.save(update_fields=["temporary_willpower"])

        with self.assertRaises(ValueError):
            self.journal.add_post(now(), "#WP /roll abc")

        self.character.refresh_from_db()
        self.assertEqual(self.character.temporary_willpower, 3)
        self.assertFalse(self.journal.all_entries().exists())

    def test_journal_belongs_to_character(self):
        """Test that journals belong to specific characters."""
        # Compare by pk since Journal.character is FK to CharacterModel (polymorphic)
        self.assertEqual(self.journal.character.pk, self.character.pk)

    def test_journal_all_entries(self):
        """Test getting all entries for a journal."""
        self.journal.add_post(now(), "Entry 1")
        self.journal.add_post(now(), "Entry 2")

        entries = self.journal.all_entries()
        self.assertEqual(entries.count(), 2)


class TestChronicleAdvanced(TestCase):
    """Test advanced Chronicle functionality."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="st", email="st@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")

    def test_chronicle_total_scenes(self):
        """Test counting total scenes in a chronicle."""
        location = LocationModel.objects.create(
            name="Location",
            chronicle=self.chronicle,
        )

        Scene.objects.create(
            name="Scene 1",
            chronicle=self.chronicle,
            location=location,
        )
        Scene.objects.create(
            name="Scene 2",
            chronicle=self.chronicle,
            location=location,
        )

        total = self.chronicle.total_scenes()
        self.assertEqual(total, 2)

    def test_chronicle_can_have_storytellers(self):
        gameline = Gameline.objects.create(name="Test Gameline")
        head = User.objects.create_user("head")
        game_st = User.objects.create_user("game-st")
        self.chronicle.head_st = head
        self.chronicle.save(update_fields=["head_st"])
        self.chronicle.game_storytellers.add(game_st)

        STRelationship.objects.create(
            user=self.user,
            chronicle=self.chronicle,
            gameline=gameline,
        )

        self.assertEqual(self.chronicle.head_st, head)
        self.assertQuerySetEqual(self.chronicle.game_storytellers.all(), [game_st])
        self.assertQuerySetEqual(self.chronicle.gameline_storytellers.all(), [self.user])

    def test_game_name_fields_reject_whitespace(self):
        for model in (Chronicle, Gameline, ObjectType, SettingElement, Story):
            with self.subTest(model=model.__name__):
                name_field = model._meta.get_field("name")
                with self.assertRaises(ValidationError) as error:
                    name_field.clean(" \t", model())
                self.assertEqual([item.code for item in error.exception.error_list], ["required"])

    def test_chronicle_can_have_players(self):
        """Test that chronicles can have player characters."""
        player = User.objects.create_user(
            username="player", email="player@test.com", password="password"
        )
        Human.objects.create(
            name="Player Character",
            owner=player,
            chronicle=self.chronicle,
        )

        characters = Human.objects.filter(chronicle=self.chronicle)
        self.assertEqual(characters.count(), 1)


class TestSceneAdvanced(TestCase):
    """Test advanced Scene functionality."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="player", email="player@test.com", password="password"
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

    def test_scene_xp_tracking(self):
        """Test XP tracking on scenes."""
        scene = Scene.objects.create(
            name="Test Scene",
            chronicle=self.chronicle,
            location=self.location,
        )

        scene.characters.add(self.character)

        # xp_given tracks whether XP has been awarded
        self.assertFalse(scene.xp_given)
        scene.xp_given = True
        scene.save()
        scene.refresh_from_db()
        self.assertTrue(scene.xp_given)
        self.assertIn(self.character, scene.characters.all())

    def test_scene_can_have_multiple_characters(self):
        """Test that scenes can have multiple characters."""
        scene = Scene.objects.create(
            name="Test Scene",
            chronicle=self.chronicle,
            location=self.location,
        )

        char2 = Human.objects.create(
            name="Character 2",
            owner=self.user,
            chronicle=self.chronicle,
        )

        scene.characters.add(self.character, char2)

        self.assertEqual(scene.characters.count(), 2)

    def test_scene_belongs_to_chronicle(self):
        """Test that scenes belong to chronicles."""
        scene = Scene.objects.create(
            name="Test Scene",
            chronicle=self.chronicle,
            location=self.location,
        )

        self.assertEqual(scene.chronicle, self.chronicle)

    def test_scene_has_location(self):
        """Test that scenes have locations."""
        scene = Scene.objects.create(
            name="Test Scene",
            chronicle=self.chronicle,
            location=self.location,
        )

        self.assertEqual(scene.location, self.location)

    def test_scene_close(self):
        """Test closing a scene."""
        scene = Scene.objects.create(
            name="Test Scene",
            chronicle=self.chronicle,
            location=self.location,
        )
        scene.characters.add(self.character)

        self.assertFalse(scene.finished)
        scene.close()
        scene.refresh_from_db()
        self.assertTrue(scene.finished)


class TestWeekAndXPRequests(TestCase):
    """Test Week and XP request functionality."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="player", email="player@test.com", password="password"
        )
        self.st = User.objects.create_user(username="st", email="st@test.com", password="password")
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.location = LocationModel.objects.create(
            name="Test Location",
            chronicle=self.chronicle,
        )
        self.character = Human.objects.create(
            name="Test Character",
            owner=self.user,
            chronicle=self.chronicle,
            xp=10,
        )
        # Create a scene that can be used for all XP request tests
        self.scene = Scene.objects.create(
            name="Test Scene",
            chronicle=self.chronicle,
            location=self.location,
        )

    def test_week_creation(self):
        """Test creating a week for XP tracking."""
        end_date = date.today() + timedelta(days=7)
        week = Week.objects.create(
            end_date=end_date,
        )

        self.assertEqual(week.end_date, end_date)

    def test_week_start_date(self):
        """Test that week start_date is 7 days before end_date."""
        end_date = date.today() + timedelta(days=7)
        week = Week.objects.create(
            end_date=end_date,
        )

        expected_start = end_date - timedelta(days=7)
        self.assertEqual(week.start_date, expected_start)

    def test_xp_request_creation(self):
        """Test creating an XP request."""
        end_date = date.today() + timedelta(days=7)
        week = Week.objects.create(
            end_date=end_date,
        )

        # WeeklyXPRequest requires scene FKs - provide them all
        xp_request = WeeklyXPRequest.objects.create(
            character=self.character,
            week=week,
            finishing=True,
            learning=False,
            learning_scene=self.scene,
            rp_scene=self.scene,
            focus_scene=self.scene,
            standingout_scene=self.scene,
        )

        self.assertEqual(xp_request.character, self.character)
        self.assertTrue(xp_request.finishing)
        self.assertFalse(xp_request.approved)  # Should default to not approved

    def test_xp_request_approval(self):
        """Test approving an XP request."""
        end_date = date.today() + timedelta(days=7)
        week = Week.objects.create(
            end_date=end_date,
        )

        xp_request = WeeklyXPRequest.objects.create(
            character=self.character,
            week=week,
            finishing=True,
            learning_scene=self.scene,
            rp_scene=self.scene,
            focus_scene=self.scene,
            standingout_scene=self.scene,
        )

        # ST approves the request
        xp_request.approved = True
        xp_request.save()

        xp_request.refresh_from_db()
        self.assertTrue(xp_request.approved)

    def test_xp_request_rejection(self):
        """Test that XP requests can be rejected."""
        end_date = date.today() + timedelta(days=7)
        week = Week.objects.create(
            end_date=end_date,
        )

        xp_request = WeeklyXPRequest.objects.create(
            character=self.character,
            week=week,
            finishing=True,
            learning_scene=self.scene,
            rp_scene=self.scene,
            focus_scene=self.scene,
            standingout_scene=self.scene,
        )

        # ST can leave it unapproved (rejected)
        self.assertFalse(xp_request.approved)

    def test_xp_request_total_xp(self):
        """Test calculating total XP from request categories."""
        end_date = date.today() + timedelta(days=7)
        week = Week.objects.create(
            end_date=end_date,
        )

        xp_request = WeeklyXPRequest.objects.create(
            character=self.character,
            week=week,
            finishing=True,
            learning=True,
            learning_scene=self.scene,
            rp=False,
            rp_scene=self.scene,
            focus=False,
            focus_scene=self.scene,
            standingout=False,
            standingout_scene=self.scene,
        )

        # finishing + learning = 2 XP
        self.assertEqual(xp_request.total_xp(), 2)


class TestStrMethods(TestCase):
    """Test __str__ methods for game models."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.gameline = Gameline.objects.create(name="Vampire")
        self.location = LocationModel.objects.create(
            name="Test Location",
            chronicle=self.chronicle,
        )

    def test_journal_entry_str(self):
        """Test JournalEntry __str__ method."""
        character = Human.objects.create(
            name="Test Character",
            owner=self.user,
        )
        journal, _ = Journal.objects.get_or_create(character=character)

        # Create an entry with a specific date
        entry = JournalEntry.objects.create(
            journal=journal,
            message="Test message",
            date=now(),
        )

        # String should contain journal name and date
        str_repr = str(entry)
        self.assertIn("Test Character's Journal", str_repr)
        self.assertIn("-", str_repr)  # Date separator

    def test_journal_entry_str_with_null_journal(self):
        """Test JournalEntry __str__ when journal is null."""
        entry = JournalEntry.objects.create(
            journal=None,
            message="Orphan entry",
            date=now(),
        )

        str_repr = str(entry)
        self.assertIn("No Journal", str_repr)

    def test_st_relationship_str(self):
        """Test STRelationship __str__ method."""
        relationship = STRelationship.objects.create(
            user=self.user,
            chronicle=self.chronicle,
            gameline=self.gameline,
        )

        str_repr = str(relationship)
        self.assertIn("testuser", str_repr)
        self.assertIn("Test Chronicle", str_repr)
        self.assertIn("Vampire", str_repr)

    def test_st_relationship_str_with_nulls(self):
        """Test STRelationship __str__ with null values."""
        # Need to create without validation since we're testing edge cases
        relationship = STRelationship(
            user=None,
            chronicle=None,
            gameline=None,
        )
        # Don't save - just test the __str__ method
        str_repr = str(relationship)
        self.assertIn("No User", str_repr)
        self.assertIn("No Chronicle", str_repr)
        self.assertIn("No Gameline", str_repr)

    def test_story_xp_request_str(self):
        """Test StoryXPRequest __str__ method."""
        story = Story.objects.create(name="Epic Adventure")
        character = Human.objects.create(
            name="Hero Character",
            owner=self.user,
        )

        request = StoryXPRequest.objects.create(
            story=story,
            character=character,
            success=True,
        )

        str_repr = str(request)
        self.assertIn("Hero Character", str_repr)
        self.assertIn("Epic Adventure", str_repr)

    def test_story_xp_request_str_with_nulls(self):
        """Test StoryXPRequest __str__ with null values."""
        request = StoryXPRequest.objects.create(
            story=None,
            character=None,
        )

        str_repr = str(request)
        self.assertIn("No Character", str_repr)
        self.assertIn("No Story", str_repr)


class TestChronicleModel(TestCase):
    """Comprehensive tests for the Chronicle model."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.head_st = User.objects.create_user(
            username="headst", email="headst@test.com", password="password"
        )
        self.game_st = User.objects.create_user(
            username="gamest", email="gamest@test.com", password="password"
        )

    def test_chronicle_str_representation(self):
        """Test Chronicle __str__ returns name."""
        chronicle = Chronicle.objects.create(name="Dark Ages Chronicle")
        self.assertEqual(str(chronicle), "Dark Ages Chronicle")

    def test_chronicle_get_absolute_url(self):
        """Test Chronicle get_absolute_url returns correct URL."""
        chronicle = Chronicle.objects.create(name="Test Chronicle")
        url = chronicle.get_absolute_url()
        self.assertEqual(url, f"/game/chronicle/{chronicle.pk}/")

    def test_chronicle_get_deceased_character_url(self):
        """Test Chronicle get_deceased_character_url."""
        chronicle = Chronicle.objects.create(name="Test Chronicle")
        url = chronicle.get_deceased_character_url()
        self.assertIn(str(chronicle.pk), url)
        self.assertIn("deceased", url)

    def test_chronicle_get_retired_character_url(self):
        """Test Chronicle get_retired_character_url."""
        chronicle = Chronicle.objects.create(name="Test Chronicle")
        url = chronicle.get_retired_character_url()
        self.assertIn(str(chronicle.pk), url)
        self.assertIn("retired", url)

    def test_chronicle_get_npc_url(self):
        """Test Chronicle get_npc_url."""
        chronicle = Chronicle.objects.create(name="Test Chronicle")
        url = chronicle.get_npc_url()
        self.assertIn(str(chronicle.pk), url)
        self.assertIn("npc", url)

    def test_chronicle_storyteller_list(self):
        """Test Chronicle storyteller_list returns comma-separated names."""
        chronicle = Chronicle.objects.create(name="Test Chronicle")
        gameline = Gameline.objects.create(name="Vampire")

        STRelationship.objects.create(
            user=self.user,
            chronicle=chronicle,
            gameline=gameline,
        )

        st_list = chronicle.storyteller_list()
        self.assertIn("testuser", st_list)

    def test_chronicle_add_setting_element(self):
        """Test Chronicle add_setting_element creates and adds element."""

        chronicle = Chronicle.objects.create(name="Test Chronicle")
        chronicle.add_setting_element("The Camarilla", "A secretive sect of vampires")

        self.assertEqual(chronicle.common_knowledge_elements.count(), 1)
        element = chronicle.common_knowledge_elements.first()
        self.assertEqual(element.name, "The Camarilla")
        self.assertEqual(element.description, "A secretive sect of vampires")

    def test_chronicle_get_scenes(self):
        """Test Chronicle get_scenes returns all scenes."""
        chronicle = Chronicle.objects.create(name="Test Chronicle")
        location = LocationModel.objects.create(name="Location", chronicle=chronicle)

        Scene.objects.create(name="Scene 1", chronicle=chronicle, location=location)
        Scene.objects.create(name="Scene 2", chronicle=chronicle, location=location)

        scenes = chronicle.get_scenes()
        self.assertEqual(scenes.count(), 2)

    def test_chronicle_get_active_scenes(self):
        """Test Chronicle get_active_scenes returns only unfinished scenes."""
        chronicle = Chronicle.objects.create(name="Test Chronicle")
        location = LocationModel.objects.create(name="Location", chronicle=chronicle)

        active_scene = Scene.objects.create(
            name="Active Scene", chronicle=chronicle, location=location, finished=False
        )
        finished_scene = Scene.objects.create(
            name="Finished Scene", chronicle=chronicle, location=location, finished=True
        )

        active_scenes = chronicle.get_active_scenes()
        self.assertEqual(active_scenes.count(), 1)
        self.assertIn(active_scene, active_scenes)
        self.assertNotIn(finished_scene, active_scenes)

    def test_chronicle_players_property(self):
        """Test Chronicle players property returns users with characters."""
        chronicle = Chronicle.objects.create(name="Test Chronicle")

        Human.objects.create(
            name="Player Character",
            owner=self.user,
            chronicle=chronicle,
        )

        # The players property should return users with characters in this chronicle
        players = chronicle.players
        self.assertIn(self.user, players)

    def test_chronicle_players_property_is_cached(self):
        """Test Chronicle players property is cached after first access."""
        chronicle = Chronicle.objects.create(name="Test Chronicle")

        Human.objects.create(
            name="Player Character",
            owner=self.user,
            chronicle=chronicle,
        )

        # First access - should populate cache
        players1 = chronicle.players

        # Second access - should return the SAME queryset object (cached)
        players2 = chronicle.players

        # Both should be the same cached queryset object reference
        # Note: cached_property caches the queryset object, not the results
        # When evaluated, the queryset will query current database state
        self.assertIs(players1, players2)

    def test_chronicle_players_property_multiple_characters_same_user(self):
        """Test Chronicle players property returns distinct users."""
        chronicle = Chronicle.objects.create(name="Test Chronicle")

        # Create two characters for the same user
        Human.objects.create(
            name="Player Character 1",
            owner=self.user,
            chronicle=chronicle,
        )
        Human.objects.create(
            name="Player Character 2",
            owner=self.user,
            chronicle=chronicle,
        )

        players = chronicle.players
        # Should only have one entry for the user
        self.assertEqual(players.count(), 1)
        self.assertIn(self.user, players)

    def test_chronicle_is_head_st(self):
        """Test Chronicle is_head_st checks head ST correctly."""
        chronicle = Chronicle.objects.create(name="Test Chronicle", head_st=self.head_st)

        self.assertTrue(chronicle.is_head_st(self.head_st))
        self.assertFalse(chronicle.is_head_st(self.user))

    def test_chronicle_is_game_st(self):
        """Test Chronicle is_game_st checks game STs correctly."""
        chronicle = Chronicle.objects.create(name="Test Chronicle")
        chronicle.game_storytellers.add(self.game_st)

        self.assertTrue(chronicle.is_game_st(self.game_st))
        self.assertFalse(chronicle.is_game_st(self.user))

    def test_chronicle_validation_empty_name(self):
        """Test Chronicle validation rejects empty name."""
        chronicle = Chronicle(name="")
        with self.assertRaises(ValidationError) as context:
            chronicle.full_clean()
        self.assertIn("name", context.exception.message_dict)

    def test_chronicle_validation_invalid_year(self):
        """Test Chronicle validation rejects invalid year."""
        chronicle = Chronicle(name="Test", year=500)
        with self.assertRaises(ValidationError) as context:
            chronicle.full_clean()
        self.assertIn("year", context.exception.message_dict)

    def test_chronicle_add_scene_with_string_location(self):
        """Test Chronicle add_scene can accept location as string."""
        chronicle = Chronicle.objects.create(name="Test Chronicle")
        LocationModel.objects.create(name="The Elysium", chronicle=chronicle)

        scene = chronicle.add_scene("Night at Elysium", "The Elysium")
        self.assertEqual(scene.name, "Night at Elysium")
        self.assertEqual(scene.location.name, "The Elysium")

    def test_chronicle_add_scene_does_not_save_pending_chronicle_changes(self):
        chronicle = Chronicle.objects.create(name="Test Chronicle", theme="Original theme")
        location = LocationModel.objects.create(name="Location", chronicle=chronicle)
        chronicle.theme = "Unsaved theme"
        scene_date = date(2024, 2, 3)

        scene = chronicle.add_scene("New Scene", location, scene_date, GameLine.MTA)

        scene.refresh_from_db()
        self.assertEqual(scene.chronicle_id, chronicle.pk)
        self.assertEqual(scene.location_id, location.pk)
        self.assertEqual(scene.date_of_scene, scene_date)
        self.assertEqual(scene.gameline, GameLine.MTA)
        self.assertEqual(Chronicle.objects.get(pk=chronicle.pk).theme, "Original theme")

    def test_chronicle_add_scene_returns_existing(self):
        """Test Chronicle add_scene returns existing scene if duplicate."""
        chronicle = Chronicle.objects.create(name="Test Chronicle")
        location = LocationModel.objects.create(name="Location", chronicle=chronicle)

        scene1 = chronicle.add_scene("Same Scene", location)
        scene2 = chronicle.add_scene("Same Scene", location)

        self.assertEqual(scene1.pk, scene2.pk)


class TestSceneModel(TestCase):
    """Comprehensive tests for the Scene model."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.location = LocationModel.objects.create(name="Test Location", chronicle=self.chronicle)
        self.character = Human.objects.create(
            name="Test Character",
            owner=self.user,
            chronicle=self.chronicle,
        )

    def test_scene_str_with_name(self):
        """Test Scene __str__ returns name when set."""
        scene = Scene.objects.create(
            name="The Gathering",
            chronicle=self.chronicle,
            location=self.location,
        )
        self.assertEqual(str(scene), "The Gathering")

    def test_scene_str_without_name(self):
        """An unnamed scene is its location and in-game date."""
        scene = Scene.objects.create(
            name="",
            chronicle=self.chronicle,
            location=self.location,
            date_of_scene=date(2024, 3, 9),
        )
        self.assertEqual(str(scene), "Test Location 2024-03-09")

    def test_scene_str_without_name_location_or_date(self):
        """Without a location or in-game date it falls back to the day it was played."""
        scene = Scene.objects.create(name="''", chronicle=self.chronicle, date_of_scene=None)
        self.assertEqual(str(scene), f"Scene {scene.date_played}")

    def test_scene_get_absolute_url(self):
        """Test Scene get_absolute_url returns correct URL."""
        scene = Scene.objects.create(
            name="Test Scene",
            chronicle=self.chronicle,
            location=self.location,
        )
        url = scene.get_absolute_url()
        self.assertEqual(url, f"/game/scene/{scene.pk}/")

    def test_scene_add_character_by_string(self):
        """Test Scene add_character can accept character name as string."""
        scene = Scene.objects.create(
            name="Test Scene",
            chronicle=self.chronicle,
            location=self.location,
        )

        result = scene.add_character("Test Character")
        self.assertEqual(result.pk, self.character.pk)
        self.assertIn(self.character, scene.characters.all())

    def test_scene_most_recent_post(self):
        """Test Scene most_recent_post returns latest post."""

        scene = Scene.objects.create(
            name="Test Scene",
            chronicle=self.chronicle,
            location=self.location,
        )
        scene.characters.add(self.character)

        scene.add_post(self.character, "", "First post")
        post2 = scene.add_post(self.character, "", "Second post")

        recent = scene.most_recent_post()
        self.assertEqual(recent.pk, post2.pk)

    def test_scene_most_recent_post_empty(self):
        """Test Scene most_recent_post returns None when no posts."""
        scene = Scene.objects.create(
            name="Test Scene",
            chronicle=self.chronicle,
            location=self.location,
        )

        self.assertIsNone(scene.most_recent_post())

    def test_scene_total_characters(self):
        """Test Scene total_characters returns correct count."""
        scene = Scene.objects.create(
            name="Test Scene",
            chronicle=self.chronicle,
            location=self.location,
        )
        char2 = Human.objects.create(
            name="Character 2",
            owner=self.user,
            chronicle=self.chronicle,
        )

        scene.characters.add(self.character, char2)
        self.assertEqual(scene.total_characters(), 2)

    def test_scene_total_posts(self):
        """Test Scene total_posts returns correct count."""
        scene = Scene.objects.create(
            name="Test Scene",
            chronicle=self.chronicle,
            location=self.location,
        )
        scene.characters.add(self.character)

        scene.add_post(self.character, "", "Post 1")
        scene.add_post(self.character, "", "Post 2")
        scene.add_post(self.character, "", "Post 3")

        self.assertEqual(scene.total_posts(), 3)

    def test_scene_add_post_storyteller_tag(self):
        """Test Scene add_post handles @storyteller tag."""
        scene = Scene.objects.create(
            name="Test Scene",
            chronicle=self.chronicle,
            location=self.location,
        )
        scene.characters.add(self.character)
        self.character.temporary_willpower = 3
        self.character.save(update_fields=["temporary_willpower"])

        note = "Need ST help #WP /roll invalid"
        result = scene.add_post(self.character, "", f"@storyteller {note}")
        self.assertIsNone(result)
        scene.refresh_from_db()
        self.character.refresh_from_db()
        self.assertTrue(scene.waiting_for_st)
        self.assertEqual(scene.st_message, note)
        self.assertEqual(self.character.temporary_willpower, 3)
        self.assertFalse(Post.objects.filter(scene=scene).exists())

    def test_scene_close_creates_week(self):
        """Test Scene close creates/uses Week for XP tracking."""
        scene = Scene.objects.create(
            name="Test Scene",
            chronicle=self.chronicle,
            location=self.location,
        )
        scene.characters.add(self.character)

        initial_week_count = Week.objects.count()
        scene.close()

        self.assertTrue(scene.finished)
        # Week should be created or reused
        self.assertGreaterEqual(Week.objects.count(), initial_week_count)

    def test_scene_award_xp_prevents_double_award(self):
        """Test Scene award_xp prevents double-awarding."""
        scene = Scene.objects.create(
            name="Test Scene",
            chronicle=self.chronicle,
            location=self.location,
        )
        scene.characters.add(self.character)

        scene.award_xp({self.character: True})

        with self.assertRaises(ValidationError) as context:
            scene.award_xp({self.character: True})
        self.assertEqual(context.exception.code, "xp_already_given")


class ScenePostTransactionTests(TransactionTestCase):
    def test_malformed_command_is_rejected_before_any_scene_write(self):
        character = Human.objects.create(name="Unenrolled storyteller character")
        scene = Scene.objects.create(waiting_for_st=True, st_message="Pending request")

        self.assertFalse(connection.in_atomic_block)
        with CaptureQueriesContext(connection) as queries:
            with self.assertRaises(MalformedDiceCommand):
                scene.add_post(character, "", "/roll invalid", storyteller=True)

        writes = [
            query["sql"]
            for query in queries.captured_queries
            if query["sql"].lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))
        ]
        self.assertEqual(writes, [])
        scene.refresh_from_db()
        self.assertTrue(scene.waiting_for_st)
        self.assertEqual(scene.st_message, "Pending request")
        self.assertFalse(scene.characters.exists())
        self.assertFalse(Post.objects.filter(scene=scene).exists())

    def test_successful_post_syncs_actor_balance_when_its_transaction_commits(self):
        character = Human.objects.create(name="Storyteller character", temporary_willpower=3)
        scene = Scene.objects.create()

        self.assertFalse(connection.in_atomic_block)
        post = scene.add_post(character, "", "Focus #WP")

        self.assertEqual(character.temporary_willpower, 2)
        self.assertFalse(connection.in_atomic_block)
        character.refresh_from_db()
        self.assertEqual(character.temporary_willpower, 2)
        self.assertEqual(Post.objects.get(pk=post.pk).character_id, character.pk)
        self.assertTrue(scene.characters.filter(pk=character.pk).exists())

    def test_post_syncs_final_balance_after_later_write_in_outer_transaction(self):
        character = Human.objects.create(name="Storyteller character", temporary_willpower=3)
        scene = Scene.objects.create()

        self.assertFalse(connection.in_atomic_block)
        with transaction.atomic():
            scene.add_post(character, "", "Focus #WP")
            self.assertEqual(Human.objects.get(pk=character.pk).temporary_willpower, 2)
            self.assertEqual(character.temporary_willpower, 3)
            Human.objects.filter(pk=character.pk).update(temporary_willpower=1)

        self.assertEqual(character.temporary_willpower, 1)
        self.assertEqual(Human.objects.get(pk=character.pk).temporary_willpower, 1)

    def test_failed_post_leaves_caller_balance_and_rolls_back_scene_writes(self):
        character = Human.objects.create(name="Storyteller character", temporary_willpower=3)
        scene = Scene.objects.create(waiting_for_st=True, st_message="Pending request")

        def fail_post_insert(**kwargs):
            self.assertEqual(Human.objects.get(pk=character.pk).temporary_willpower, 2)
            self.assertTrue(scene.characters.filter(pk=character.pk).exists())
            self.assertTrue(Scene.objects.get(pk=scene.pk).waiting_for_st)
            raise RuntimeError("Post insert failed")

        self.assertFalse(connection.in_atomic_block)
        with patch.object(Post.objects, "create", side_effect=fail_post_insert):
            with self.assertRaisesMessage(RuntimeError, "Post insert failed"):
                scene.add_post(character, "", "Focus #WP", storyteller=True)

        self.assertEqual(character.temporary_willpower, 3)
        self.assertTrue(scene.waiting_for_st)
        self.assertEqual(Human.objects.get(pk=character.pk).temporary_willpower, 3)
        stored_scene = Scene.objects.get(pk=scene.pk)
        self.assertTrue(stored_scene.waiting_for_st)
        self.assertEqual(stored_scene.st_message, "Pending request")
        self.assertFalse(scene.characters.exists())
        self.assertFalse(Post.objects.filter(scene=scene).exists())

        post = scene.add_post(character, "", "Focus #WP", storyteller=True)

        self.assertEqual(Post.objects.get(scene=scene).pk, post.pk)
        self.assertEqual(character.temporary_willpower, 2)
        self.assertFalse(Scene.objects.get(pk=scene.pk).waiting_for_st)


class TestSceneQuerySet(TestCase):
    """Test SceneQuerySet custom methods."""

    def setUp(self):
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.location = LocationModel.objects.create(name="Test Location", chronicle=self.chronicle)

    def test_active_queryset(self):
        """Test Scene.objects.active() returns only unfinished scenes."""
        active = Scene.objects.create(
            name="Active",
            chronicle=self.chronicle,
            location=self.location,
            finished=False,
        )
        finished = Scene.objects.create(
            name="Finished",
            chronicle=self.chronicle,
            location=self.location,
            finished=True,
        )

        result = Scene.objects.active()
        self.assertIn(active, result)
        self.assertNotIn(finished, result)

    def test_finished_queryset(self):
        """Test Scene.objects.finished() returns only finished scenes."""
        active = Scene.objects.create(
            name="Active",
            chronicle=self.chronicle,
            location=self.location,
            finished=False,
        )
        finished = Scene.objects.create(
            name="Finished",
            chronicle=self.chronicle,
            location=self.location,
            finished=True,
        )

        result = Scene.objects.finished()
        self.assertNotIn(active, result)
        self.assertIn(finished, result)

    def test_awaiting_xp_queryset(self):
        """Test Scene.objects.awaiting_xp() returns scenes needing XP."""
        no_xp = Scene.objects.create(
            name="Needs XP",
            chronicle=self.chronicle,
            location=self.location,
            finished=True,
            xp_given=False,
        )
        has_xp = Scene.objects.create(
            name="Has XP",
            chronicle=self.chronicle,
            location=self.location,
            finished=True,
            xp_given=True,
        )

        result = Scene.objects.awaiting_xp()
        self.assertIn(no_xp, result)
        self.assertNotIn(has_xp, result)

    def test_waiting_for_st_queryset(self):
        """Test Scene.objects.waiting_for_st()."""
        waiting = Scene.objects.create(
            name="Waiting",
            chronicle=self.chronicle,
            location=self.location,
            waiting_for_st=True,
        )
        not_waiting = Scene.objects.create(
            name="Not Waiting",
            chronicle=self.chronicle,
            location=self.location,
            waiting_for_st=False,
        )

        result = Scene.objects.waiting_for_st()
        self.assertIn(waiting, result)
        self.assertNotIn(not_waiting, result)

    def test_for_chronicle_queryset(self):
        """Test Scene.objects.for_chronicle()."""
        other_chronicle = Chronicle.objects.create(name="Other Chronicle")

        scene1 = Scene.objects.create(
            name="Scene 1",
            chronicle=self.chronicle,
            location=self.location,
        )
        scene2 = Scene.objects.create(
            name="Scene 2",
            chronicle=other_chronicle,
            location=self.location,
        )

        result = Scene.objects.for_chronicle(self.chronicle)
        self.assertIn(scene1, result)
        self.assertNotIn(scene2, result)

    def test_active_for_chronicle_queryset(self):
        """Test Scene.objects.active_for_chronicle()."""
        active = Scene.objects.create(
            name="Active",
            chronicle=self.chronicle,
            location=self.location,
            finished=False,
        )
        finished = Scene.objects.create(
            name="Finished",
            chronicle=self.chronicle,
            location=self.location,
            finished=True,
        )

        result = Scene.objects.active_for_chronicle(self.chronicle)
        self.assertIn(active, result)
        self.assertNotIn(finished, result)


class TestStoryModel(TestCase):
    """Comprehensive tests for the Story model."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")

    def test_story_validation_empty_name(self):
        """Test Story validation rejects empty name."""
        story = Story(name="")
        with self.assertRaises(ValidationError) as context:
            story.full_clean()
        self.assertIn("name", context.exception.message_dict)

    def test_story_award_xp_basic(self):
        """Test Story award_xp awards XP correctly."""
        story = Story.objects.create(name="Epic Quest")
        character = Human.objects.create(
            name="Hero",
            owner=self.user,
            chronicle=self.chronicle,
        )

        initial_xp = character.xp
        story.award_xp(
            {
                character: {
                    "success": True,
                    "danger": True,
                    "growth": False,
                    "drama": False,
                    "duration": 2,
                }
            }
        )

        character.refresh_from_db()
        story.refresh_from_db()

        # success (1) + danger (1) + duration (2) = 4 XP
        self.assertEqual(character.xp, initial_xp + 4)
        self.assertTrue(story.xp_given)

    def test_story_award_xp_multiple_characters(self):
        """Test Story award_xp works with multiple characters."""
        story = Story.objects.create(name="Group Adventure")
        char1 = Human.objects.create(
            name="Hero 1",
            owner=self.user,
            chronicle=self.chronicle,
        )
        char2 = Human.objects.create(
            name="Hero 2",
            owner=self.user,
            chronicle=self.chronicle,
        )

        story.award_xp(
            {
                char1: {
                    "success": True,
                    "danger": False,
                    "growth": False,
                    "drama": False,
                    "duration": 1,
                },
                char2: {
                    "success": True,
                    "danger": True,
                    "growth": True,
                    "drama": True,
                    "duration": 0,
                },
            }
        )

        char1.refresh_from_db()
        char2.refresh_from_db()

        # char1: success (1) + duration (1) = 2
        self.assertEqual(char1.xp, 2)
        # char2: success (1) + danger (1) + growth (1) + drama (1) = 4
        self.assertEqual(char2.xp, 4)

    def test_story_award_xp_prevents_double_award(self):
        """Test Story award_xp prevents double-awarding."""
        story = Story.objects.create(name="One-Time Story")
        character = Human.objects.create(
            name="Hero",
            owner=self.user,
            chronicle=self.chronicle,
        )

        story.award_xp(
            {
                character: {
                    "success": True,
                    "danger": False,
                    "growth": False,
                    "drama": False,
                    "duration": 0,
                }
            }
        )

        with self.assertRaises(ValidationError) as context:
            story.award_xp(
                {
                    character: {
                        "success": True,
                        "danger": False,
                        "growth": False,
                        "drama": False,
                        "duration": 0,
                    }
                }
            )
        self.assertEqual(context.exception.code, "xp_already_given")


class TestWeekModel(TestCase):
    """Comprehensive tests for the Week model."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.location = LocationModel.objects.create(name="Test Location", chronicle=self.chronicle)

    def test_week_str_representation(self):
        """Test Week __str__ shows date range."""
        week = Week.objects.create(end_date=date(2024, 1, 14))
        str_repr = str(week)
        self.assertIn("2024-01-07", str_repr)  # start date
        self.assertIn("2024-01-14", str_repr)  # end date

    def test_week_get_absolute_url(self):
        """Test Week get_absolute_url returns correct URL."""
        week = Week.objects.create(end_date=date(2024, 1, 14))
        url = week.get_absolute_url()
        self.assertIn(str(week.pk), url)

    def test_week_validation_missing_end_date(self):
        """Test Week validation requires end_date."""
        week = Week(end_date=None)
        with self.assertRaises(ValidationError) as context:
            week.full_clean()
        self.assertIn("end_date", context.exception.message_dict)

    def test_week_ordering(self):
        """Test Weeks are ordered by end_date descending."""
        week1 = Week.objects.create(end_date=date(2024, 1, 7))
        week2 = Week.objects.create(end_date=date(2024, 1, 14))
        week3 = Week.objects.create(end_date=date(2024, 1, 21))

        weeks = list(Week.objects.all())
        self.assertEqual(weeks, [week3, week2, week1])

    def test_closing_without_posts_enrolls_the_same_cast_on_the_week_and_profile(self):
        character = Human.objects.create(
            name="Player character", owner=self.user, chronicle=self.chronicle, status="App"
        )
        scene = Scene.objects.create(name="Empty scene", chronicle=self.chronicle)
        scene.add_character(character)
        scene.close()
        week = Week.objects.get(characters=character)

        queue = ProfileDashboard(self.user.profile).get_unfulfilled_weekly_xp_requests()
        self.assertEqual(queue, [(character, week)])
        self.client.force_login(self.user)
        response = self.client.get(week.get_absolute_url())
        self.assertEqual(response.status_code, 200)
        with self.subTest("week membership"):
            self.assertEqual(list(week.weekly_characters()), [character])
        with self.subTest("visible cast"):
            self.assertEqual(list(response.context["weekly_characters"]), [character])
        with self.subTest("filing link"):
            self.assertEqual(response.context["characters_to_file"], [character])

    def test_transcript_history_does_not_enroll_an_unrecorded_cast_member(self):
        character = Human.objects.create(
            name="Unenrolled character", owner=self.user, chronicle=self.chronicle, status="App"
        )
        played = now()
        week = Week.objects.create(end_date=get_next_sunday(played.date()))
        scene = Scene.objects.create(name="Legacy scene", chronicle=self.chronicle, finished=True)
        scene.characters.add(character)
        Post.objects.create(scene=scene, character=character, datetime_created=played)

        self.assertTrue(week.finished_scenes().filter(pk=scene.pk).exists())
        self.assertFalse(week.weekly_characters().exists())

    def test_close_uses_the_same_local_sunday_as_the_scene_catalog(self):
        character = Human.objects.create(name="Player", owner=self.user, chronicle=self.chronicle)
        scene = Scene.objects.create(name="Late Sunday scene", chronicle=self.chronicle)
        scene.add_character(character)
        Post.objects.create(
            scene=scene,
            character=character,
            datetime_created=datetime(2026, 9, 28, 3, tzinfo=timezone.utc),
        )

        with override("America/Los_Angeles"):
            scene.close()

            week = Week.objects.get(characters=character)
            self.assertEqual(week.end_date, date(2026, 9, 27))
            self.assertTrue(week.finished_scenes().filter(pk=scene.pk).exists())

    def test_scoped_storyteller_sees_enrollment_without_a_visible_transcript(self):
        storyteller = User.objects.create_user("storyteller")
        self.chronicle.head_st = storyteller
        self.chronicle.save(update_fields=["head_st"])
        week = Week.objects.create(end_date=date(2024, 1, 14))
        character = Human.objects.create(
            name="Legacy participant", owner=self.user, chronicle=self.chronicle, status="App"
        )
        week.characters.add(character)
        WeeklyXPRequest.objects.create(week=week, character=character)

        queue = ProfileDashboard(
            storyteller.profile
        ).get_unfulfilled_weekly_xp_requests_to_approve()
        self.assertEqual(queue, [(character, week)])
        self.client.force_login(storyteller)
        response = self.client.get(week.get_absolute_url())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context["weekly_characters"]), [character])

        self.client.force_login(User.objects.create_user("unrelated-reader"))
        response = self.client.get(week.get_absolute_url())
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["weekly_characters"].exists())

    def test_closing_a_stale_scene_preserves_an_awarded_xp_flag(self):
        scene = Scene.objects.create(name="Scene", chronicle=self.chronicle)
        Scene.objects.filter(pk=scene.pk).update(xp_given=True)

        scene.close()

        scene.refresh_from_db()
        self.assertTrue(scene.finished)
        self.assertTrue(scene.xp_given)

    def test_close_rolls_back_enrollment_if_the_scene_cannot_be_saved(self):
        character = Human.objects.create(name="Player", owner=self.user, chronicle=self.chronicle)
        scene = Scene.objects.create(name="Scene", chronicle=self.chronicle)
        scene.add_character(character)

        with patch.object(Scene, "save", side_effect=ValueError("Couldn't save scene")):
            with self.assertRaisesMessage(ValueError, "Couldn't save scene"):
                scene.close()

        self.assertFalse(Week.objects.filter(characters=character).exists())
        self.assertFalse(scene.finished)
        scene.refresh_from_db()
        self.assertFalse(scene.finished)


class TestJournalModel(TestCase):
    """Comprehensive tests for the Journal model."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.character = Human.objects.create(
            name="Test Character",
            owner=self.user,
        )
        self.journal, _ = Journal.objects.get_or_create(character=self.character)

    def test_journal_get_absolute_url(self):
        """Test Journal get_absolute_url returns correct URL."""
        url = self.journal.get_absolute_url()
        self.assertIn(str(self.journal.pk), url)

    def test_journal_add_post_with_roll(self):
        """Test Journal add_post processes roll commands."""
        entry = self.journal.add_post(now(), "Rolling dice /roll 5")
        self.assertIsNotNone(entry)
        self.assertIn("roll of 5 dice", entry.message)

    def test_journal_all_entries_ordering(self):
        """Test Journal all_entries returns entries in correct order."""
        date1 = now()
        date2 = now() + timedelta(days=1)

        self.journal.add_post(date1, "First entry")
        entry2 = self.journal.add_post(date2, "Second entry")

        entries = list(self.journal.all_entries())
        # Ordered by -date, so most recent first
        self.assertEqual(entries[0], entry2)


class TestObjectTypeModel(TestCase):
    """Tests for ObjectType model."""

    def test_object_type_str(self):
        """Test ObjectType __str__ format."""
        obj = ObjectType.objects.create(name="Mage", type="char", gameline="mta")
        expected = "Mage: the Ascension/Character/Mage"
        self.assertEqual(str(obj), expected)

    def test_object_type_validation_empty_name(self):
        """Test ObjectType validation rejects empty name."""
        obj = ObjectType(name="", type="char", gameline="mta")
        with self.assertRaises(ValidationError) as context:
            obj.full_clean()
        self.assertIn("name", context.exception.message_dict)

    def test_object_type_validation_invalid_type(self):
        """Test ObjectType validation rejects invalid type."""
        obj = ObjectType(name="Test", type="invalid", gameline="mta")
        with self.assertRaises(ValidationError) as context:
            obj.full_clean()
        self.assertIn("type", context.exception.message_dict)

    def test_object_type_validation_invalid_gameline(self):
        """Test ObjectType validation rejects invalid gameline."""
        obj = ObjectType(name="Test", type="char", gameline="invalid")
        with self.assertRaises(ValidationError) as context:
            obj.full_clean()
        self.assertIn("gameline", context.exception.message_dict)


class TestSettingElementModel(TestCase):
    """Tests for SettingElement model."""

    def test_setting_element_str(self):
        """Test SettingElement __str__ returns name."""
        element = SettingElement.objects.create(
            name="The Camarilla",
            description="A sect of vampires",
        )
        self.assertEqual(str(element), "The Camarilla")

    def test_setting_element_get_absolute_url(self):
        """Test SettingElement get_absolute_url."""
        element = SettingElement.objects.create(
            name="Test Element",
            description="Description",
        )
        url = element.get_absolute_url()
        self.assertIn(str(element.pk), url)

    def test_setting_element_validation_empty_name(self):
        """Test SettingElement validation rejects empty name."""
        element = SettingElement(name="", description="Test")
        with self.assertRaises(ValidationError) as context:
            element.full_clean()
        self.assertIn("name", context.exception.message_dict)


class TestGamelineModel(TestCase):
    """Tests for Gameline model."""

    def test_gameline_str(self):
        """Test Gameline __str__ returns name."""
        gameline = Gameline.objects.create(name="Vampire: the Masquerade")
        self.assertEqual(str(gameline), "Vampire: the Masquerade")

    def test_gameline_validation_empty_name(self):
        """Test Gameline validation rejects empty name."""
        gameline = Gameline(name="")
        with self.assertRaises(ValidationError) as context:
            gameline.full_clean()
        self.assertIn("name", context.exception.message_dict)


class TestSTRelationshipModel(TestCase):
    """Tests for STRelationship model."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.gameline = Gameline.objects.create(name="Vampire")

    def test_st_relationship_manager_for_user_optimized(self):
        """Test STRelationshipManager.for_user_optimized."""
        STRelationship.objects.create(
            user=self.user,
            chronicle=self.chronicle,
            gameline=self.gameline,
        )

        result = STRelationship.objects.for_user_optimized(self.user)
        self.assertEqual(result.count(), 1)

    def test_st_relationship_unique_constraint(self):
        """Test STRelationship unique constraint."""
        STRelationship.objects.create(
            user=self.user,
            chronicle=self.chronicle,
            gameline=self.gameline,
        )

        # The model's save() calls full_clean() which validates uniqueness
        with self.assertRaises(ValidationError):
            STRelationship.objects.create(
                user=self.user,
                chronicle=self.chronicle,
                gameline=self.gameline,
            )

    def test_st_relationship_validation_missing_user(self):
        """Test STRelationship validation requires user."""
        rel = STRelationship(
            user=None,
            chronicle=self.chronicle,
            gameline=self.gameline,
        )
        with self.assertRaises(ValidationError) as context:
            rel.full_clean()
        self.assertIn("user", context.exception.message_dict)


class TestWeeklyXPRequestModel(TestCase):
    """Tests for WeeklyXPRequest model."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.location = LocationModel.objects.create(name="Test Location", chronicle=self.chronicle)
        self.character = Human.objects.create(
            name="Test Character",
            owner=self.user,
            chronicle=self.chronicle,
        )
        self.week = Week.objects.create(end_date=date(2024, 1, 14))
        self.scene = Scene.objects.create(
            name="Test Scene",
            chronicle=self.chronicle,
            location=self.location,
        )

    def test_weekly_xp_request_str(self):
        """Test WeeklyXPRequest __str__ format."""
        request = WeeklyXPRequest.objects.create(
            week=self.week,
            character=self.character,
            finishing=True,
        )
        str_repr = str(request)
        self.assertIn("Test Character", str_repr)

    def test_weekly_xp_request_total_xp_all_categories(self):
        """Test WeeklyXPRequest total_xp with all categories."""
        request = WeeklyXPRequest(
            week=self.week,
            character=self.character,
            finishing=True,
            learning=True,
            rp=True,
            focus=True,
            standingout=True,
        )
        self.assertEqual(request.total_xp(), 5)

    def test_weekly_xp_request_approve_awards_xp(self):
        """Test WeeklyXPRequest.approve() awards XP to the character."""
        request = WeeklyXPRequest.objects.create(
            week=self.week,
            character=self.character,
            finishing=True,
            learning=False,
        )

        initial_xp = self.character.xp
        xp_awarded = request.approve()

        request.refresh_from_db()
        self.character.refresh_from_db()

        self.assertTrue(request.approved)
        self.assertEqual(xp_awarded, 1)  # finishing only
        self.assertEqual(self.character.xp, initial_xp + 1)

    def test_weekly_xp_request_approve_with_xp_data(self):
        """Test WeeklyXPRequest.approve() with xp_data updates fields."""
        request = WeeklyXPRequest.objects.create(
            week=self.week,
            character=self.character,
            finishing=True,
        )

        initial_xp = self.character.xp
        xp_data = {
            "finishing": True,
            "learning": True,
            "learning_scene": self.scene,
            "rp": True,
            "rp_scene": self.scene,
            "focus": False,
            "standingout": False,
        }
        xp_awarded = request.approve(xp_data=xp_data)

        request.refresh_from_db()
        self.character.refresh_from_db()

        self.assertTrue(request.approved)
        self.assertTrue(request.learning)
        self.assertTrue(request.rp)
        self.assertEqual(xp_awarded, 3)  # finishing + learning + rp
        self.assertEqual(self.character.xp, initial_xp + 3)

    def test_weekly_xp_request_approve_prevents_double_approval(self):
        """Test WeeklyXPRequest.approve() raises error if already approved."""
        request = WeeklyXPRequest.objects.create(
            week=self.week,
            character=self.character,
            finishing=True,
            approved=True,
        )

        with self.assertRaises(ValueError) as context:
            request.approve()
        self.assertIn("already been approved", str(context.exception))

    def test_weekly_xp_request_approve_is_atomic(self):
        """Test WeeklyXPRequest.approve() uses atomic transaction."""

        request = WeeklyXPRequest.objects.create(
            week=self.week,
            character=self.character,
            finishing=True,
        )

        # The approve method is decorated with @transaction.atomic
        # Verify it has the atomic wrapper
        self.assertTrue(hasattr(request.approve, "__wrapped__"))


class TestStoryXPRequestModel(TestCase):
    """Tests for StoryXPRequest model."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.character = Human.objects.create(
            name="Test Character",
            owner=self.user,
            chronicle=self.chronicle,
        )
        self.story = Story.objects.create(name="Epic Story")

    def test_story_xp_request_creation(self):
        """Test StoryXPRequest creation with all fields."""
        request = StoryXPRequest.objects.create(
            story=self.story,
            character=self.character,
            success=True,
            danger=True,
            growth=True,
            drama=True,
            duration=3,
        )

        self.assertEqual(request.story, self.story)
        self.assertEqual(request.character, self.character)
        self.assertTrue(request.success)
        self.assertEqual(request.duration, 3)


class TestXPSpendingRequestModel(TestCase):
    """Tests for XPSpendingRequest model."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.st = User.objects.create_user(
            username="stuser", email="st@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.character = Human.objects.create(
            name="Test Character",
            owner=self.user,
            chronicle=self.chronicle,
        )

    def test_xp_spending_request_str(self):
        """Test XPSpendingRequest __str__ format."""
        request = XPSpendingRequest.objects.create(
            character=self.character,
            trait_name="Strength",
            trait_type="attribute",
            trait_value=4,
            cost=12,
        )
        str_repr = str(request)
        self.assertIn("Test Character", str_repr)
        self.assertIn("Strength", str_repr)

    def test_xp_spending_request_default_pending(self):
        """Test XPSpendingRequest defaults to pending."""
        request = XPSpendingRequest.objects.create(
            character=self.character,
            trait_name="Dexterity",
            trait_type="attribute",
            trait_value=3,
            cost=8,
        )
        self.assertEqual(request.approved, XPApprovalStatus.PENDING)


class TestFreebieSpendingRecordModel(TestCase):
    """Tests for FreebieSpendingRecord model."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.character = Human.objects.create(
            name="Test Character",
            owner=self.user,
            chronicle=self.chronicle,
        )

    def test_freebie_spending_record_str(self):
        """Test FreebieSpendingRecord __str__ format."""
        record = FreebieSpendingRecord.objects.create(
            character=self.character,
            trait_name="Resources",
            trait_type="background",
            trait_value=3,
            cost=3,
        )
        str_repr = str(record)
        self.assertIn("Test Character", str_repr)
        self.assertIn("Resources", str_repr)
        self.assertIn("3 freebies", str_repr)


class TestPostModel(TestCase):
    """Tests for Post model."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.location = LocationModel.objects.create(name="Test Location", chronicle=self.chronicle)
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

    def test_post_str_with_display_name(self):
        """Test Post __str__ with display_name."""
        post = Post.objects.create(
            character=self.character,
            display_name="The Mysterious Stranger",
            scene=self.scene,
            message="Greetings, traveler.",
        )
        str_repr = str(post)
        self.assertIn("The Mysterious Stranger", str_repr)
        self.assertIn("Greetings, traveler.", str_repr)

    def test_post_str_without_display_name(self):
        """Test Post __str__ without display_name uses character name."""
        post = Post.objects.create(
            character=self.character,
            display_name="",
            scene=self.scene,
            message="Hello there.",
        )
        str_repr = str(post)
        self.assertIn("Test Character", str_repr)

    def test_post_manager_for_scene_optimized(self):
        """Test PostManager.for_scene_optimized."""
        self.scene.characters.add(self.character)
        self.scene.add_post(self.character, "", "First post")
        self.scene.add_post(self.character, "", "Second post")

        posts = Post.objects.for_scene_optimized(self.scene)
        self.assertEqual(posts.count(), 2)
        self.assertEqual(posts.first().message, "First post")

    def test_default_post_order_matches_the_live_window_with_imported_timestamps(self):
        timestamp = now()
        posts = [
            Post.objects.create(
                scene=self.scene, character=self.character, datetime_created=created
            )
            for created in (timestamp, timestamp - timedelta(days=1), timestamp)
        ]

        self.assertQuerySetEqual(Post.objects.filter(scene=self.scene), posts)
        window, has_earlier = scene_post_window(self.scene)
        self.assertEqual(window, posts)
        self.assertFalse(has_earlier)
        self.assertEqual(self.scene.most_recent_post(), posts[-1])

    def test_post_admin_displays_creation_time_as_read_only(self):
        post_admin = PostAdmin(Post, AdminSite())
        request = RequestFactory().get("/admin/game/post/")
        request.user = self.user

        self.assertNotIn("datetime_created", post_admin.get_form(request).base_fields)
        self.assertIn("datetime_created", post_admin.get_readonly_fields(request))

    def test_weekly_enrollment_uses_the_greatest_post_timestamp(self):
        latest = datetime(2026, 9, 25, 20, tzinfo=timezone.utc)
        self.scene.characters.add(self.character)
        Post.objects.create(scene=self.scene, character=self.character, datetime_created=latest)
        Post.objects.create(
            scene=self.scene,
            character=self.character,
            datetime_created=latest - timedelta(days=7),
        )

        self.scene.close()

        week = Week.objects.get()
        self.assertEqual(week.end_date, date(2026, 9, 27))
        self.assertQuerySetEqual(week.characters.all(), [self.character])
        self.assertQuerySetEqual(week.finished_scenes(), [self.scene])


class TestUserSceneReadStatus(TestCase):
    """Tests for UserSceneReadStatus model."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.location = LocationModel.objects.create(name="Test Location", chronicle=self.chronicle)
        self.scene = Scene.objects.create(
            name="Test Scene",
            chronicle=self.chronicle,
            location=self.location,
        )

    def test_user_scene_read_status_str(self):
        """Test UserSceneReadStatus __str__ format."""
        status = UserSceneReadStatus.objects.create(
            user=self.user,
            scene=self.scene,
            read=True,
        )
        str_repr = str(status)
        self.assertIn("testuser", str_repr)
        self.assertIn("Test Scene", str_repr)
        self.assertIn("True", str_repr)


class TestGetNextSunday(TestCase):
    """Tests for get_next_sunday utility function."""

    def test_get_next_sunday_from_sunday(self):
        """Test get_next_sunday returns same day if already Sunday."""
        # January 14, 2024 is a Sunday
        sunday = date(2024, 1, 14)
        result = get_next_sunday(sunday)
        self.assertEqual(result, sunday)

    def test_get_next_sunday_from_monday(self):
        """Test get_next_sunday from Monday."""
        # January 15, 2024 is a Monday
        monday = date(2024, 1, 15)
        result = get_next_sunday(monday)
        # Should return January 21, 2024 (Sunday)
        self.assertEqual(result, date(2024, 1, 21))

    def test_get_next_sunday_from_saturday(self):
        """Test get_next_sunday from Saturday."""
        # January 13, 2024 is a Saturday
        saturday = date(2024, 1, 13)
        result = get_next_sunday(saturday)
        # Should return January 14, 2024 (Sunday)
        self.assertEqual(result, date(2024, 1, 14))


class TestRelatedNames(TestCase):
    """Test explicit related_name attributes on ForeignKey fields."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="testuser", email="test@test.com", password="password"
        )
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.gameline = Gameline.objects.create(name="Vampire")
        self.location = LocationModel.objects.create(name="Test Location", chronicle=self.chronicle)
        self.character = Human.objects.create(
            name="Test Character",
            owner=self.user,
            chronicle=self.chronicle,
        )
        self.scene = Scene.objects.create(
            name="Test Scene",
            chronicle=self.chronicle,
            location=self.location,
        )
        self.journal, _ = Journal.objects.get_or_create(character=self.character)

    def test_strelationship_user_related_name(self):
        """Test STRelationship.user has related_name='st_relationships'."""
        STRelationship.objects.create(
            user=self.user,
            chronicle=self.chronicle,
            gameline=self.gameline,
        )

        # Access via the new explicit related_name
        relationships = self.user.st_relationships.all()
        self.assertEqual(relationships.count(), 1)
        self.assertEqual(relationships.first().chronicle, self.chronicle)

    def test_strelationship_chronicle_related_name(self):
        """Test STRelationship.chronicle has related_name='st_relationships'."""
        STRelationship.objects.create(
            user=self.user,
            chronicle=self.chronicle,
            gameline=self.gameline,
        )

        # Access via the new explicit related_name
        relationships = self.chronicle.st_relationships.all()
        self.assertEqual(relationships.count(), 1)
        self.assertEqual(relationships.first().user, self.user)

    def test_strelationship_gameline_related_name(self):
        """Test STRelationship.gameline has related_name='st_relationships'."""
        STRelationship.objects.create(
            user=self.user,
            chronicle=self.chronicle,
            gameline=self.gameline,
        )

        # Access via the new explicit related_name
        relationships = self.gameline.st_relationships.all()
        self.assertEqual(relationships.count(), 1)
        self.assertEqual(relationships.first().chronicle, self.chronicle)

    def test_userscenereadstatus_user_related_name(self):
        """Test UserSceneReadStatus.user has related_name='scene_read_statuses'."""
        UserSceneReadStatus.objects.create(
            user=self.user,
            scene=self.scene,
            read=True,
        )

        # Access via the new explicit related_name
        statuses = self.user.scene_read_statuses.all()
        self.assertEqual(statuses.count(), 1)
        self.assertEqual(statuses.first().scene, self.scene)

    def test_userscenereadstatus_scene_related_name(self):
        """Test UserSceneReadStatus.scene has related_name='user_read_statuses'."""
        UserSceneReadStatus.objects.create(
            user=self.user,
            scene=self.scene,
            read=True,
        )

        # Access via the new explicit related_name
        statuses = self.scene.user_read_statuses.all()
        self.assertEqual(statuses.count(), 1)
        self.assertEqual(statuses.first().user, self.user)

    def test_journalentry_journal_related_name(self):
        """Test JournalEntry.journal has related_name='entries'."""
        JournalEntry.objects.create(
            journal=self.journal,
            message="Test entry",
            date=now(),
        )

        # Access via the new explicit related_name
        entries = self.journal.entries.all()
        self.assertEqual(entries.count(), 1)
        self.assertEqual(entries.first().message, "Test entry")


class STRelationshipIndexTests(TestCase):
    """Tests for STRelationship database indexes."""

    def test_st_relationship_user_field_has_db_index(self):
        """Test that STRelationship.user ForeignKey has db_index=True."""
        user_field = STRelationship._meta.get_field("user")
        self.assertTrue(user_field.db_index)

    def test_st_relationship_chronicle_field_has_db_index(self):
        """Test that STRelationship.chronicle ForeignKey has db_index=True."""
        chronicle_field = STRelationship._meta.get_field("chronicle")
        self.assertTrue(chronicle_field.db_index)

    def test_st_relationship_gameline_field_has_db_index(self):
        """Test that STRelationship.gameline ForeignKey has db_index=True."""
        gameline_field = STRelationship._meta.get_field("gameline")
        self.assertTrue(gameline_field.db_index)


class UserSceneReadStatusIndexTests(TestCase):
    """Tests for UserSceneReadStatus database indexes."""

    def test_user_scene_read_status_user_field_has_db_index(self):
        """Test that UserSceneReadStatus.user ForeignKey has db_index=True."""
        user_field = UserSceneReadStatus._meta.get_field("user")
        self.assertTrue(user_field.db_index)

    def test_user_scene_read_status_scene_field_has_db_index(self):
        """Test that UserSceneReadStatus.scene ForeignKey has db_index=True."""
        scene_field = UserSceneReadStatus._meta.get_field("scene")
        self.assertTrue(scene_field.db_index)

    def test_user_scene_read_status_has_user_scene_composite_index(self):
        """Test that UserSceneReadStatus has a composite index on (user, scene)."""
        indexes = UserSceneReadStatus._meta.indexes
        index_field_sets = [tuple(idx.fields) for idx in indexes]
        self.assertIn(("user", "scene"), index_field_sets)


class TestGamelineColumnChoices(TestCase):
    """Gameline columns accept every configured gameline, Orpheus included."""

    def test_choices_come_from_settings(self):
        for model in (Scene, SettingElement, ObjectType, CharacterTemplate):
            with self.subTest(model=model.__name__):
                field = model._meta.get_field("gameline")
                self.assertEqual(list(field.choices), list(settings.GAMELINE_CHOICES))

    def test_orpheus_setting_element_validates(self):
        element = SettingElement(
            name="The Spirit Chain", description="Ghosts for hire.", gameline="orp"
        )
        element.save()
        self.assertEqual(element.get_gameline_display(), "Orpheus")
