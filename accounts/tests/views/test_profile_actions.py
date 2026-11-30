"""Tests for profile action views (extracted from ProfileView POST handlers)."""

from datetime import date
from unittest import mock

from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from characters.models.core import Ability, Attribute
from characters.models.core.human import Human
from characters.models.mage.effect import Effect
from characters.models.mage.rote import Rote
from game.forms import WeeklyXPRequestForm
from game.models import (
    Chronicle,
    Gameline,
    Post,
    Scene,
    STRelationship,
    UserSceneReadStatus,
    Week,
    WeeklyXPRequest,
)
from items.models.core import ItemModel
from locations.models.core import LocationModel


class TestSceneXPAwardView(TestCase):
    """Test the scene XP award action view."""

    def setUp(self):
        self.user = User.objects.create_user("player", "p@test.com", "password")
        self.st_user = User.objects.create_user("stuser", "st@test.com", "password")
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.gameline = Gameline.objects.create(name="World of Darkness")
        STRelationship.objects.create(
            user=self.st_user, chronicle=self.chronicle, gameline=self.gameline
        )
        self.char = Human.objects.create(
            name="Test Char", owner=self.user, chronicle=self.chronicle, status="App"
        )
        self.scene = Scene.objects.create(
            name="Test Scene", chronicle=self.chronicle, finished=True
        )
        self.scene.characters.add(self.char)
        self.award_version = {f"scene_{self.scene.pk}-award_version": "1"}

    def test_pre_upgrade_submission_leaves_scene_xp_pending(self):
        self.client.force_login(self.st_user)
        url = reverse("accounts:scene_xp_award", kwargs={"scene_pk": self.scene.pk})
        profile = reverse("accounts:profile", kwargs={"pk": self.st_user.profile.pk})

        for version in (None, "0"):
            with self.subTest(version=version):
                data = {f"scene_{self.scene.pk}-{self.char.name}": "on"}
                if version is not None:
                    data[f"scene_{self.scene.pk}-award_version"] = version
                response = self.client.post(url, data, follow=True)

                self.assertRedirects(response, f"{profile}?tab=experience")
                self.assertContains(
                    response, "The scene XP form has changed. Select characters and try again."
                )
                self.char.refresh_from_db()
                self.scene.refresh_from_db()
                self.assertEqual(self.char.xp, 0)
                self.assertFalse(self.scene.xp_given)

    def test_st_can_award_xp(self):
        self.client.force_login(self.st_user)
        url = reverse("accounts:scene_xp_award", kwargs={"scene_pk": self.scene.pk})
        response = self.client.post(
            url, {**self.award_version, f"scene_{self.scene.pk}-character_{self.char.pk}": "on"}
        )
        self.assertEqual(response.status_code, 302)
        self.char.refresh_from_db()
        self.scene.refresh_from_db()
        self.assertEqual(self.char.xp, 1)
        self.assertTrue(self.scene.xp_given)

    def test_st_can_award_xp_to_both_same_named_characters_from_profile(self):
        other = Human.objects.create(
            name=self.char.name, owner=self.user, chronicle=self.chronicle, status="App"
        )
        self.scene.characters.add(other)
        self.client.force_login(self.st_user)
        profile_url = reverse("accounts:profile", kwargs={"pk": self.st_user.profile.pk})
        award_url = reverse("accounts:scene_xp_award", kwargs={"scene_pk": self.scene.pk})
        fields = [f"scene_{self.scene.pk}-character_{char.pk}" for char in (self.char, other)]

        page = self.client.get(profile_url, {"tab": "experience"})
        self.assertContains(page, f'name="scene_{self.scene.pk}-award_version" value="1"', count=1)
        for field in fields:
            with self.subTest(field=field):
                self.assertContains(page, f'name="{field}"', count=1)

        response = self.client.post(
            award_url, {**self.award_version, **dict.fromkeys(fields, "on")}
        )
        self.assertRedirects(
            response, f"{profile_url}?tab=experience", fetch_redirect_response=False
        )
        self.char.refresh_from_db()
        other.refresh_from_db()
        self.scene.refresh_from_db()
        self.assertEqual(self.char.xp, 1)
        self.assertEqual(other.xp, 1)
        self.assertTrue(self.scene.xp_given)

    def test_award_returns_to_experience_tab(self):
        self.client.force_login(self.st_user)
        url = reverse("accounts:scene_xp_award", kwargs={"scene_pk": self.scene.pk})
        response = self.client.post(
            url, {**self.award_version, f"scene_{self.scene.pk}-character_{self.char.pk}": "on"}
        )
        profile_url = reverse("accounts:profile", kwargs={"pk": self.st_user.profile.pk})
        self.assertRedirects(
            response, f"{profile_url}?tab=experience", fetch_redirect_response=False
        )

    def test_non_st_cannot_award_xp(self):
        self.client.force_login(self.user)
        url = reverse("accounts:scene_xp_award", kwargs={"scene_pk": self.scene.pk})
        response = self.client.post(url, {})
        self.assertEqual(response.status_code, 403)

    def test_not_logged_in_redirects(self):
        url = reverse("accounts:scene_xp_award", kwargs={"scene_pk": self.scene.pk})
        response = self.client.post(url)
        # AuthErrorHandlerMiddleware returns 401; plain Django would redirect
        self.assertIn(response.status_code, [302, 401])
        if response.status_code == 302:
            self.assertIn("login", response.url)

    def test_nonexistent_scene_404(self):
        self.client.force_login(self.st_user)
        url = reverse("accounts:scene_xp_award", kwargs={"scene_pk": 99999})
        response = self.client.post(url)
        self.assertEqual(response.status_code, 404)

    def test_double_award_redirects_without_extra_xp(self):
        """Awarding twice (stale tab) redirects gracefully, no extra XP."""
        self.client.force_login(self.st_user)
        url = reverse("accounts:scene_xp_award", kwargs={"scene_pk": self.scene.pk})
        data = {**self.award_version, f"scene_{self.scene.pk}-character_{self.char.pk}": "on"}
        self.client.post(url, data)
        response = self.client.post(url, data)
        self.assertEqual(response.status_code, 302)
        self.char.refresh_from_db()
        self.assertEqual(self.char.xp, 1)


class TestObjectApprovalView(TestCase):
    """Test object approval for character, location, item, rote."""

    def setUp(self):
        self.user = User.objects.create_user("player", "p@test.com", "password")
        self.st_user = User.objects.create_user("stuser", "st@test.com", "password")
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.gameline = Gameline.objects.create(name="World of Darkness")
        STRelationship.objects.create(
            user=self.st_user, chronicle=self.chronicle, gameline=self.gameline
        )
        self.char = Human.objects.create(
            name="Char", owner=self.user, chronicle=self.chronicle, status="Sub"
        )
        self.location = LocationModel.objects.create(
            name="Loc", owner=self.user, chronicle=self.chronicle, status="Sub"
        )
        self.item = ItemModel.objects.create(
            name="Item", owner=self.user, chronicle=self.chronicle, status="Sub"
        )

    def test_st_can_approve_character(self):
        self.client.force_login(self.st_user)
        url = reverse(
            "accounts:object_approval",
            kwargs={"object_type": "character", "pk": self.char.pk},
        )
        response = self.client.post(url)
        self.assertEqual(response.status_code, 302)
        self.char.refresh_from_db()
        self.assertEqual(self.char.status, "App")

    def test_st_can_approve_location(self):
        self.client.force_login(self.st_user)
        url = reverse(
            "accounts:object_approval",
            kwargs={"object_type": "location", "pk": self.location.pk},
        )
        response = self.client.post(url)
        self.assertEqual(response.status_code, 302)
        self.location.refresh_from_db()
        self.assertEqual(self.location.status, "App")

    def test_st_can_approve_item(self):
        self.client.force_login(self.st_user)
        url = reverse(
            "accounts:object_approval",
            kwargs={"object_type": "item", "pk": self.item.pk},
        )
        response = self.client.post(url)
        self.assertEqual(response.status_code, 302)
        self.item.refresh_from_db()
        self.assertEqual(self.item.status, "App")

    def test_st_can_approve_rote(self):
        STRelationship.objects.create(
            user=self.st_user,
            chronicle=self.chronicle,
            gameline=Gameline.objects.create(name="Mage: the Ascension"),
        )

        effect = Effect.objects.create(name="Test Effect")
        attribute = Attribute.objects.create(name="Strength", property_name="strength")
        ability = Ability.objects.create(name="Athletics", property_name="athletics")
        rote = Rote.objects.create(
            name="Test Rote",
            chronicle=self.chronicle,
            status="Sub",
            effect=effect,
            attribute=attribute,
            ability=ability,
        )
        self.client.force_login(self.st_user)
        url = reverse("accounts:object_approval", kwargs={"object_type": "rote", "pk": rote.pk})
        response = self.client.post(url)
        self.assertEqual(response.status_code, 302)
        rote.refresh_from_db()
        self.assertEqual(rote.status, "App")

    def test_non_st_cannot_approve(self):
        self.client.force_login(self.user)
        url = reverse(
            "accounts:object_approval",
            kwargs={"object_type": "character", "pk": self.char.pk},
        )
        response = self.client.post(url)
        self.assertEqual(response.status_code, 403)

    def test_invalid_object_type_404(self):
        self.client.force_login(self.st_user)
        url = reverse("accounts:object_approval", kwargs={"object_type": "bogus", "pk": 1})
        response = self.client.post(url)
        self.assertEqual(response.status_code, 404)

    def test_not_logged_in_redirects(self):
        url = reverse(
            "accounts:object_approval",
            kwargs={"object_type": "character", "pk": self.char.pk},
        )
        response = self.client.post(url)
        # AuthErrorHandlerMiddleware returns 401; plain Django would redirect
        self.assertIn(response.status_code, [302, 401])
        if response.status_code == 302:
            self.assertIn("login", response.url)


class TestImageApprovalView(TestCase):
    """Test image approval for character, location, item."""

    def setUp(self):
        self.user = User.objects.create_user("player", "p@test.com", "password")
        self.st_user = User.objects.create_user("stuser", "st@test.com", "password")
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.gameline = Gameline.objects.create(name="World of Darkness")
        STRelationship.objects.create(
            user=self.st_user, chronicle=self.chronicle, gameline=self.gameline
        )
        self.char = Human.objects.create(
            name="Char",
            owner=self.user,
            chronicle=self.chronicle,
            status="App",
            image_status="sub",
        )

    def test_st_can_approve_image(self):
        self.client.force_login(self.st_user)
        url = reverse(
            "accounts:image_approval",
            kwargs={"object_type": "character", "pk": self.char.pk},
        )
        response = self.client.post(url)
        self.assertEqual(response.status_code, 302)
        self.char.refresh_from_db()
        self.assertEqual(self.char.image_status, "app")

    def test_non_st_cannot_approve_image(self):
        self.client.force_login(self.user)
        url = reverse(
            "accounts:image_approval",
            kwargs={"object_type": "character", "pk": self.char.pk},
        )
        response = self.client.post(url)
        self.assertEqual(response.status_code, 403)

    def test_not_logged_in_redirects(self):
        url = reverse(
            "accounts:image_approval",
            kwargs={"object_type": "character", "pk": self.char.pk},
        )
        response = self.client.post(url)
        # AuthErrorHandlerMiddleware returns 401; plain Django would redirect
        self.assertIn(response.status_code, [302, 401])
        if response.status_code == 302:
            self.assertIn("login", response.url)

    def test_nonexistent_object_404(self):
        self.client.force_login(self.st_user)
        url = reverse(
            "accounts:image_approval",
            kwargs={"object_type": "character", "pk": 99999},
        )
        response = self.client.post(url)
        self.assertEqual(response.status_code, 404)

    def test_invalid_type_404(self):
        self.client.force_login(self.st_user)
        url = reverse("accounts:image_approval", kwargs={"object_type": "bogus", "pk": 1})
        response = self.client.post(url)
        self.assertEqual(response.status_code, 404)


class TestFreebieAwardView(TestCase):
    """Test freebie award action view."""

    def setUp(self):
        self.user = User.objects.create_user("player", "p@test.com", "password")
        self.st_user = User.objects.create_user("stuser", "st@test.com", "password")
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.gameline = Gameline.objects.create(name="World of Darkness")
        STRelationship.objects.create(
            user=self.st_user, chronicle=self.chronicle, gameline=self.gameline
        )
        self.char = Human.objects.create(
            name="Char", owner=self.user, chronicle=self.chronicle, status="Sub"
        )

    def test_st_can_award_freebies(self):
        initial_freebies = self.char.freebies
        self.client.force_login(self.st_user)
        url = reverse("accounts:freebie_award", kwargs={"character_pk": self.char.pk})
        response = self.client.post(url, {"backstory_freebies": 5})
        self.assertEqual(response.status_code, 302)
        self.char.refresh_from_db()
        self.assertEqual(self.char.freebies, initial_freebies + 5)
        self.assertTrue(self.char.freebies_approved)

    def test_non_st_cannot_award_freebies(self):
        self.client.force_login(self.user)
        url = reverse("accounts:freebie_award", kwargs={"character_pk": self.char.pk})
        response = self.client.post(url, {"backstory_freebies": 5})
        self.assertEqual(response.status_code, 403)

    def test_not_logged_in_redirects(self):
        url = reverse("accounts:freebie_award", kwargs={"character_pk": self.char.pk})
        response = self.client.post(url)
        # AuthErrorHandlerMiddleware returns 401; plain Django would redirect
        self.assertIn(response.status_code, [302, 401])
        if response.status_code == 302:
            self.assertIn("login", response.url)

    def test_nonexistent_character_404(self):
        self.client.force_login(self.st_user)
        url = reverse("accounts:freebie_award", kwargs={"character_pk": 99999})
        response = self.client.post(url)
        self.assertEqual(response.status_code, 404)

    def test_invalid_form_redirects_without_awarding(self):
        """Invalid data (over the 0-15 range) redirects and mutates nothing."""
        initial_freebies = self.char.freebies
        self.client.force_login(self.st_user)
        url = reverse("accounts:freebie_award", kwargs={"character_pk": self.char.pk})
        profile = reverse("accounts:profile", kwargs={"pk": self.st_user.profile.pk})
        response = self.client.post(url, {"backstory_freebies": 99}, follow=True)

        self.assertRedirects(response, profile)
        self.assertIn(
            "Backstory freebies: Ensure this value is less than or equal to 15.",
            [str(message) for message in response.context["messages"]],
        )
        self.char.refresh_from_db()
        self.assertEqual(self.char.freebies, initial_freebies)
        self.assertFalse(self.char.freebies_approved)

    def test_repeated_award_is_reported_not_a_server_error(self):
        """A second award (stale tab, double submit) flashes the reason and awards nothing."""
        initial_freebies = self.char.freebies
        self.client.force_login(self.st_user)
        url = reverse("accounts:freebie_award", kwargs={"character_pk": self.char.pk})
        self.client.post(url, {"backstory_freebies": 5})
        response = self.client.post(url, {"backstory_freebies": 5}, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn(
            "Freebies have already been approved for this character",
            [str(m) for m in response.context["messages"]],
        )
        self.char.refresh_from_db()
        self.assertEqual(self.char.freebies, initial_freebies + 5)


class TestWeeklyXPRequestView(TestCase):
    """Test weekly XP request submission."""

    def setUp(self):
        self.user = User.objects.create_user("player", "p@test.com", "password")
        self.other_user = User.objects.create_user("other", "o@test.com", "password")
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.char = Human.objects.create(
            name="Char", owner=self.user, chronicle=self.chronicle, status="App"
        )
        self.week = Week.objects.create(end_date=date.today())
        # A claimable scene: finished, character attached, latest post in week
        self.week.characters.add(self.char)
        self.scene = Scene.objects.create(
            name="Weekly Scene", chronicle=self.chronicle, finished=True
        )
        self.scene.characters.add(self.char)
        Post.objects.create(scene=self.scene, character=self.char, message="hi")

    def test_owner_can_submit_request(self):
        self.client.force_login(self.user)
        url = reverse(
            "accounts:weekly_xp_request",
            kwargs={"week_pk": self.week.pk, "character_pk": self.char.pk},
        )
        response = self.client.post(
            url,
            {
                "learning": True,
                "learning_scene": self.scene.pk,
                "rp": False,
                "focus": False,
                "standingout": False,
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            WeeklyXPRequest.objects.filter(character=self.char, week=self.week).exists()
        )

    def test_invalid_learning_scene_redirects_with_field_error_and_no_request(self):
        stale_scene = Scene.objects.create(
            name="Unfinished Scene", chronicle=self.chronicle, finished=False
        )
        self.client.force_login(self.user)
        url = reverse(
            "accounts:weekly_xp_request",
            kwargs={"week_pk": self.week.pk, "character_pk": self.char.pk},
        )
        profile = reverse("accounts:profile", kwargs={"pk": self.user.profile.pk})

        response = self.client.post(
            url, {"learning": "on", "learning_scene": stale_scene.pk}, follow=True
        )

        self.assertRedirects(response, f"{profile}?tab=experience")
        self.assertContains(
            response,
            "Learning scene: Select a valid choice. That choice is not one of the available choices.",
        )
        self.assertFalse(
            WeeklyXPRequest.objects.filter(character=self.char, week=self.week).exists()
        )
        self.char.refresh_from_db()
        self.assertEqual(self.char.xp, 0)

    def test_missing_learning_scene_flashes_the_field_error_once(self):
        self.client.force_login(self.user)
        url = reverse(
            "accounts:weekly_xp_request",
            kwargs={"week_pk": self.week.pk, "character_pk": self.char.pk},
        )
        profile = reverse("accounts:profile", kwargs={"pk": self.user.profile.pk})

        response = self.client.post(url, {"learning": "on"}, follow=True)

        self.assertRedirects(response, f"{profile}?tab=experience")
        self.assertNotIn(
            "Must include scene for any XP claimed",
            [str(message) for message in response.context["messages"]],
        )
        self.assertContains(
            response, "Learning scene: Learning scene required when learning XP is claimed"
        )
        self.assertFalse(
            WeeklyXPRequest.objects.filter(character=self.char, week=self.week).exists()
        )

    def test_unenrolled_owner_cannot_file_finishing_xp(self):
        self.week.characters.remove(self.char)
        self.client.force_login(self.user)
        url = reverse(
            "accounts:weekly_xp_request",
            kwargs={"week_pk": self.week.pk, "character_pk": self.char.pk},
        )

        response = self.client.post(url, {}, follow=True)

        self.assertContains(response, "This character is not enrolled for weekly XP in this week.")
        self.assertFalse(
            WeeklyXPRequest.objects.filter(character=self.char, week=self.week).exists()
        )

    def test_repeated_submit_files_one_request(self):
        """A double submit is refused with a message instead of filing a duplicate."""
        self.client.force_login(self.user)
        url = reverse(
            "accounts:weekly_xp_request",
            kwargs={"week_pk": self.week.pk, "character_pk": self.char.pk},
        )
        self.client.post(url, {})
        response = self.client.post(url, {}, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn(
            "A weekly XP request for 'Char' was already submitted.",
            [str(m) for m in response.context["messages"]],
        )
        self.assertEqual(
            WeeklyXPRequest.objects.filter(character=self.char, week=self.week).count(), 1
        )

    def test_concurrent_submit_losing_the_constraint_is_reported(self):
        """The request filed between the check and the insert wins; no 500, no duplicate."""
        original = WeeklyXPRequestForm.player_save

        def racing_player_save(form, commit=True):
            WeeklyXPRequest.objects.create(character=self.char, week=self.week)
            return original(form, commit=commit)

        self.client.force_login(self.user)
        url = reverse(
            "accounts:weekly_xp_request",
            kwargs={"week_pk": self.week.pk, "character_pk": self.char.pk},
        )
        with mock.patch.object(WeeklyXPRequestForm, "player_save", racing_player_save):
            response = self.client.post(url, {})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            WeeklyXPRequest.objects.filter(character=self.char, week=self.week).count(), 1
        )

    def test_non_owner_cannot_submit(self):
        self.client.force_login(self.other_user)
        url = reverse(
            "accounts:weekly_xp_request",
            kwargs={"week_pk": self.week.pk, "character_pk": self.char.pk},
        )
        response = self.client.post(url, {})
        self.assertEqual(response.status_code, 403)

    def test_not_logged_in_redirects(self):
        url = reverse(
            "accounts:weekly_xp_request",
            kwargs={"week_pk": self.week.pk, "character_pk": self.char.pk},
        )
        response = self.client.post(url)
        # AuthErrorHandlerMiddleware returns 401; plain Django would redirect
        self.assertIn(response.status_code, [302, 401])
        if response.status_code == 302:
            self.assertIn("login", response.url)

    def test_nonexistent_week_404(self):
        self.client.force_login(self.user)
        url = reverse(
            "accounts:weekly_xp_request",
            kwargs={"week_pk": 99999, "character_pk": self.char.pk},
        )
        response = self.client.post(url)
        self.assertEqual(response.status_code, 404)

    def test_nonexistent_character_404(self):
        self.client.force_login(self.user)
        url = reverse(
            "accounts:weekly_xp_request",
            kwargs={"week_pk": self.week.pk, "character_pk": 99999},
        )
        response = self.client.post(url)
        self.assertEqual(response.status_code, 404)


class TestWeeklyXPApprovalView(TestCase):
    """Test weekly XP approval by ST."""

    def setUp(self):
        self.user = User.objects.create_user("player", "p@test.com", "password")
        self.st_user = User.objects.create_user("stuser", "st@test.com", "password")
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        self.gameline = Gameline.objects.create(name="World of Darkness")
        STRelationship.objects.create(
            user=self.st_user, chronicle=self.chronicle, gameline=self.gameline
        )
        self.char = Human.objects.create(
            name="Char", owner=self.user, chronicle=self.chronicle, status="App"
        )
        self.week = Week.objects.create(end_date=date.today())
        self.xp_request = WeeklyXPRequest.objects.create(character=self.char, week=self.week)

    def test_st_can_approve(self):
        self.client.force_login(self.st_user)
        url = reverse(
            "accounts:weekly_xp_approval",
            kwargs={"week_pk": self.week.pk, "character_pk": self.char.pk},
        )
        response = self.client.post(url, {"finishing": True})
        self.assertEqual(response.status_code, 302)
        self.xp_request.refresh_from_db()
        self.assertTrue(self.xp_request.approved)
        self.char.refresh_from_db()
        self.assertEqual(self.char.xp, 1)  # 1 XP for the finishing category

    def test_validation_failure_during_approval_keeps_the_request_pending(self):
        self.client.force_login(self.st_user)
        url = reverse(
            "accounts:weekly_xp_approval",
            kwargs={"week_pk": self.week.pk, "character_pk": self.char.pk},
        )
        with mock.patch.object(
            WeeklyXPRequest,
            "approve",
            side_effect=ValidationError({"learning_scene": "That scene is unavailable."}),
        ):
            response = self.client.post(url, {"finishing": "on"}, follow=True)

        self.assertContains(response, "That scene is unavailable.")
        self.xp_request.refresh_from_db()
        self.char.refresh_from_db()
        self.assertFalse(self.xp_request.approved)
        self.assertEqual(self.char.xp, 0)

    def test_invalid_learning_scene_redirects_with_field_error_and_no_approval(self):
        stale_scene = Scene.objects.create(
            name="Unfinished Scene", chronicle=self.chronicle, finished=False
        )
        self.client.force_login(self.st_user)
        url = reverse(
            "accounts:weekly_xp_approval",
            kwargs={"week_pk": self.week.pk, "character_pk": self.char.pk},
        )
        profile = reverse("accounts:profile", kwargs={"pk": self.st_user.profile.pk})
        pending = WeeklyXPRequest.objects.filter(pk=self.xp_request.pk)
        before = pending.values().get()

        response = self.client.post(
            url, {"learning": "on", "learning_scene": stale_scene.pk}, follow=True
        )

        self.assertRedirects(response, f"{profile}?tab=experience")
        self.assertContains(
            response,
            "Learning scene: Select a valid choice. That choice is not one of the available choices.",
        )
        self.assertEqual(pending.values().get(), before)
        self.char.refresh_from_db()
        self.assertEqual(self.char.xp, 0)

    def test_non_st_cannot_approve(self):
        self.client.force_login(self.user)
        url = reverse(
            "accounts:weekly_xp_approval",
            kwargs={"week_pk": self.week.pk, "character_pk": self.char.pk},
        )
        response = self.client.post(url, {})
        self.assertEqual(response.status_code, 403)

    def test_nonexistent_week_404(self):
        self.client.force_login(self.st_user)
        url = reverse(
            "accounts:weekly_xp_approval",
            kwargs={"week_pk": 99999, "character_pk": self.char.pk},
        )
        response = self.client.post(url, {"finishing": True})
        self.assertEqual(response.status_code, 404)

    def test_nonexistent_character_404(self):
        self.client.force_login(self.st_user)
        url = reverse(
            "accounts:weekly_xp_approval",
            kwargs={"week_pk": self.week.pk, "character_pk": 99999},
        )
        response = self.client.post(url, {"finishing": True})
        self.assertEqual(response.status_code, 404)

    def test_not_logged_in_redirects(self):
        url = reverse(
            "accounts:weekly_xp_approval",
            kwargs={"week_pk": self.week.pk, "character_pk": self.char.pk},
        )
        response = self.client.post(url)
        # AuthErrorHandlerMiddleware returns 401; plain Django would redirect
        self.assertIn(response.status_code, [302, 401])
        if response.status_code == 302:
            self.assertIn("login", response.url)

    def test_double_approval_redirects_gracefully(self):
        """Approving twice redirects with an error instead of crashing."""
        self.client.force_login(self.st_user)
        url = reverse(
            "accounts:weekly_xp_approval",
            kwargs={"week_pk": self.week.pk, "character_pk": self.char.pk},
        )
        self.client.post(url, {"finishing": True})
        response = self.client.post(url, {"finishing": True})
        self.assertEqual(response.status_code, 302)
        self.char.refresh_from_db()
        self.assertEqual(self.char.xp, 1)  # not double-credited

    def test_no_pending_request_404(self):
        """Approving a week/character pair with no submitted request is a 404."""
        other_week = Week.objects.create(end_date=date.today())
        self.client.force_login(self.st_user)
        url = reverse(
            "accounts:weekly_xp_approval",
            kwargs={"week_pk": other_week.pk, "character_pk": self.char.pk},
        )
        response = self.client.post(url, {"finishing": True})
        self.assertEqual(response.status_code, 404)


class TestMarkSceneReadView(TestCase):
    """Test marking a scene as read."""

    def setUp(self):
        self.user = User.objects.create_user("player", "p@test.com", "password")
        self.chronicle = Chronicle.objects.create(name="Test Chronicle")
        Human.objects.create(name="Player in chronicle", owner=self.user, chronicle=self.chronicle)
        self.scene = Scene.objects.create(
            name="Test Scene", chronicle=self.chronicle, finished=True
        )

    def test_first_mark_read_records_the_latest_post(self):
        Post.objects.create(scene=self.scene, display_name="Storyteller", message="Earlier post")
        latest = Post.objects.create(
            scene=self.scene, display_name="Storyteller", message="Latest post"
        )
        self.assertFalse(
            UserSceneReadStatus.objects.filter(scene=self.scene, user=self.user).exists()
        )
        self.client.force_login(self.user)

        url = reverse("accounts:mark_scene_read", kwargs={"scene_pk": self.scene.pk})
        response = self.client.post(url)

        self.assertRedirects(
            response, self.user.profile.get_absolute_url(), fetch_redirect_response=False
        )
        self.assertEqual(
            [str(message) for message in get_messages(response.wsgi_request)],
            ["Scene 'Test Scene' marked as read!"],
        )
        status = UserSceneReadStatus.objects.get(scene=self.scene, user=self.user)
        self.assertTrue(status.read)
        self.assertEqual(status.last_read_post_id, latest.pk)

    def test_not_logged_in_redirects(self):
        url = reverse("accounts:mark_scene_read", kwargs={"scene_pk": self.scene.pk})
        response = self.client.post(url)
        # AuthErrorHandlerMiddleware returns 401; plain Django would redirect
        self.assertIn(response.status_code, [302, 401])
        if response.status_code == 302:
            self.assertIn("login", response.url)

    def test_nonexistent_scene_404(self):
        self.client.force_login(self.user)
        url = reverse("accounts:mark_scene_read", kwargs={"scene_pk": 99999})
        response = self.client.post(url)
        self.assertEqual(response.status_code, 404)

    def test_user_outside_chronicle_cannot_mark_scene_read(self):
        outsider = User.objects.create_user("outsider")
        self.client.force_login(outsider)

        url = reverse("accounts:mark_scene_read", kwargs={"scene_pk": self.scene.pk})
        response = self.client.post(url)

        self.assertEqual(response.status_code, 404)
        self.assertFalse(
            UserSceneReadStatus.objects.filter(scene=self.scene, user=outsider).exists()
        )

    def test_marking_already_read_scene_is_idempotent(self):
        self.client.force_login(self.user)
        url = reverse("accounts:mark_scene_read", kwargs={"scene_pk": self.scene.pk})
        self.client.post(url)
        response = self.client.post(url)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            UserSceneReadStatus.objects.filter(scene=self.scene, user=self.user).count(),
            1,
        )
