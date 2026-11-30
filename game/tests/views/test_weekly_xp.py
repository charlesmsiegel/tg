"""Weekly XP request pages: double submits and concurrent approvals end in a message."""

import sqlite3
from datetime import date
from unittest import mock, skipUnless

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import OperationalError, connection
from django.test import TestCase
from django.urls import reverse

from characters.models.core.human import Human
from game.forms import WeeklyXPRequestForm
from game.models import Chronicle, Gameline, STRelationship, Week, WeeklyXPRequest


def raise_sqlite_lock():
    cause = sqlite3.OperationalError("database is locked")
    if hasattr(sqlite3, "SQLITE_BUSY"):
        cause.sqlite_errorcode = sqlite3.SQLITE_BUSY
    raise OperationalError(str(cause)) from cause


class WeeklyXPRequestPagesTests(TestCase):
    def setUp(self):
        self.player = User.objects.create_user("player", password="pw")
        self.st = User.objects.create_user("st", password="pw")
        chronicle = Chronicle.objects.create(name="Ashes")
        STRelationship.objects.create(
            user=self.st,
            chronicle=chronicle,
            gameline=Gameline.objects.create(name="World of Darkness"),
        )
        self.char = Human.objects.create(
            name="Claimant", owner=self.player, chronicle=chronicle, status="App"
        )
        self.week = Week.objects.create(end_date=date(2024, 1, 14))
        self.week.characters.add(self.char)

    def messages(self, response):
        return [str(m) for m in response.context["messages"]]

    def test_approval_that_loses_a_race_is_reported(self):
        """Another ST approves between the view's check and approve(): no 500, no double XP."""
        xp_request = WeeklyXPRequest.objects.create(character=self.char, week=self.week)
        original = WeeklyXPRequestForm.is_valid

        def approved_meanwhile(form):
            other = WeeklyXPRequest.objects.get(pk=xp_request.pk)
            other.approve()
            return original(form)

        self.client.force_login(self.st)
        with mock.patch.object(WeeklyXPRequestForm, "is_valid", approved_meanwhile):
            response = self.client.post(
                reverse("game:weekly_xp_request:approve", args=[xp_request.pk]),
                {"finishing": True},
                follow=True,
            )
        self.assertEqual(response.status_code, 200)
        self.assertIn("This XP request has already been approved.", self.messages(response))
        self.char.refresh_from_db()
        self.assertEqual(self.char.xp, 1)

    def test_create_that_loses_a_race_files_one_request(self):
        """A request filed between the create view's check and its insert wins."""
        original = WeeklyXPRequestForm.player_save

        def racing_player_save(form, commit=True):
            WeeklyXPRequest.objects.create(character=self.char, week=self.week)
            return original(form, commit=commit)

        self.client.force_login(self.player)
        with mock.patch.object(WeeklyXPRequestForm, "player_save", racing_player_save):
            response = self.client.post(
                reverse("game:weekly_xp_request:create", args=[self.week.pk, self.char.pk]), {}
            )
        self.assertRedirects(
            response,
            reverse("game:week:detail", args=[self.week.pk]),
            fetch_redirect_response=False,
        )
        self.assertEqual(WeeklyXPRequest.objects.filter(character=self.char).count(), 1)

    def test_create_reports_success(self):
        self.client.force_login(self.player)
        response = self.client.post(
            reverse("game:weekly_xp_request:create", args=[self.week.pk, self.char.pk]),
            {},
            follow=True,
        )
        self.assertIn("Weekly XP request submitted successfully!", self.messages(response))
        self.assertTrue(WeeklyXPRequest.objects.get(character=self.char).finishing)

    def test_validation_failure_during_approval_redirects_to_the_pending_request(self):
        request = WeeklyXPRequest.objects.create(character=self.char, week=self.week)
        detail_url = reverse("game:weekly_xp_request:detail", args=[request.pk])
        self.client.force_login(self.st)
        with mock.patch.object(
            WeeklyXPRequest,
            "approve",
            side_effect=ValidationError({"learning_scene": "That scene is unavailable."}),
        ):
            response = self.client.post(
                reverse("game:weekly_xp_request:approve", args=[request.pk]),
                {"finishing": "on"},
                follow=True,
            )

        self.assertRedirects(response, detail_url)
        self.assertIn("That scene is unavailable.", self.messages(response))
        self.assert_request_state(request, approved=False, xp=0)

    def make_batch_request(self, name, **character_fields):
        character_fields.setdefault("owner", self.player)
        character_fields.setdefault("chronicle", self.char.chronicle)
        character = Human.objects.create(name=name, status="App", **character_fields)
        return WeeklyXPRequest.objects.create(character=character, week=self.week)

    def post_batch(self, *request_ids):
        return self.client.post(
            reverse("game:weekly_xp_request:batch_approve"),
            {"request_ids": request_ids},
            HTTP_REFERER=reverse("game:week:detail", args=[self.week.pk]),
            follow=True,
        )

    def assert_request_state(self, request, *, approved, xp):
        request.refresh_from_db()
        self.assertEqual(request.approved, approved)
        self.assertEqual(Human.objects.get(pk=request.character_id).xp, xp)

    def test_batch_skips_a_stale_selection_and_approves_the_remaining_request(self):
        stale = self.make_batch_request("Already decided")
        good = self.make_batch_request("Still pending")
        first_st = User.objects.create_user("first_storyteller", is_staff=True)
        self.client.force_login(first_st)
        response = self.client.post(
            reverse("game:weekly_xp_request:approve", args=[stale.pk]), {"finishing": "on"}
        )
        self.assertEqual(response.status_code, 302)
        self.client.force_login(self.st)

        response = self.post_batch(stale.pk, good.pk)

        self.assertRedirects(response, reverse("game:week:detail", args=[self.week.pk]))
        self.assertIn("Skipped 1 already-approved XP request.", self.messages(response))
        self.assertIn(
            "Successfully approved 1 XP request. Total 1 XP awarded.", self.messages(response)
        )
        self.assert_request_state(stale, approved=True, xp=1)
        self.assert_request_state(good, approved=True, xp=1)

    def test_batch_survives_an_approval_reported_only_after_processing_starts(self):
        good = self.make_batch_request("First selected")
        racing = self.make_batch_request("Approved meanwhile")
        approve = WeeklyXPRequest.approve

        def approve_with_interleaving(record):
            xp = approve(record)
            if record.pk == good.pk:
                approve(WeeklyXPRequest.objects.get(pk=racing.pk))
            return xp

        self.client.force_login(self.st)
        with mock.patch.object(WeeklyXPRequest, "approve", approve_with_interleaving):
            response = self.post_batch(good.pk, racing.pk)

        self.assertRedirects(response, reverse("game:week:detail", args=[self.week.pk]))
        self.assertIn("Skipped 1 already-approved XP request.", self.messages(response))
        self.assertIn(
            "Successfully approved 1 XP request. Total 1 XP awarded.", self.messages(response)
        )
        self.assert_request_state(good, approved=True, xp=1)
        self.assert_request_state(racing, approved=True, xp=1)

    def test_batch_invalid_stored_criteria_roll_back_only_the_invalid_request(self):
        invalid = self.make_batch_request("Invalid legacy criteria")
        good = self.make_batch_request("Valid criteria")
        row = WeeklyXPRequest.objects.filter(pk=invalid.pk)
        row.update(learning=True)
        invalid_before = row.values().get()
        self.client.force_login(self.st)

        response = self.post_batch(invalid.pk, good.pk)

        self.assertRedirects(response, reverse("game:week:detail", args=[self.week.pk]))
        self.assertIn(
            "Could not approve 1 XP request because of invalid data.", self.messages(response)
        )
        self.assertIn(
            "Successfully approved 1 XP request. Total 1 XP awarded.", self.messages(response)
        )
        self.assertEqual(row.values().get(), invalid_before)
        self.assert_request_state(invalid, approved=False, xp=0)
        self.assert_request_state(good, approved=True, xp=1)

    def test_hidden_approved_selection_is_indistinguishable_from_a_missing_request(self):
        good = self.make_batch_request("Visible pending")
        hidden = self.make_batch_request(
            "Hidden approved", chronicle=Chronicle.objects.create(name="Other Chronicle")
        )
        hidden.approve()
        self.client.force_login(self.st)

        response = self.post_batch(good.pk, hidden.pk)
        missing = self.post_batch(good.pk, hidden.pk + 1)

        self.assertEqual(response.status_code, 404)
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(response.content, missing.content)
        self.assert_request_state(good, approved=False, xp=0)
        self.assert_request_state(hidden, approved=True, xp=1)

    def test_visible_request_the_storyteller_cannot_approve_blocks_the_whole_batch(self):
        good = self.make_batch_request("Other player's request")
        own = self.make_batch_request("Storyteller's player character", owner=self.st)
        self.client.force_login(self.st)

        response = self.post_batch(good.pk, own.pk)

        self.assertEqual(response.status_code, 403)
        self.assert_request_state(good, approved=False, xp=0)
        self.assert_request_state(own, approved=False, xp=0)

    @skipUnless(connection.vendor == "sqlite", "Tests a SQLite writer retry.")
    def test_batch_retries_a_sqlite_lock_after_a_sibling_approval_without_double_counting(self):
        first = self.make_batch_request("First before lock")
        second = self.make_batch_request("Temporary writer lock")
        approve = WeeklyXPRequest.approve
        attempts = []

        def transiently_locked(record):
            attempts.append(record.pk)
            if record.pk == second.pk and attempts.count(second.pk) == 1:
                raise_sqlite_lock()
            return approve(record)

        self.client.force_login(self.st)
        with mock.patch.object(WeeklyXPRequest, "approve", transiently_locked):
            response = self.post_batch(first.pk, second.pk)

        self.assertRedirects(response, reverse("game:week:detail", args=[self.week.pk]))
        self.assertEqual(attempts, [first.pk, second.pk, first.pk, second.pk])
        self.assertIn(
            "Successfully approved 2 XP requests. Total 2 XP awarded.", self.messages(response)
        )
        self.assert_request_state(first, approved=True, xp=1)
        self.assert_request_state(second, approved=True, xp=1)

    @skipUnless(connection.vendor == "sqlite", "Tests a persistent SQLite writer lock.")
    def test_unresolved_sqlite_lock_reports_no_approvals(self):
        first = self.make_batch_request("Rolled back before lock")
        second = self.make_batch_request("Still locked")
        approve = WeeklyXPRequest.approve

        def stays_locked(record):
            if record.pk == second.pk:
                raise_sqlite_lock()
            return approve(record)

        self.client.force_login(self.st)
        with mock.patch.object(WeeklyXPRequest, "approve", stays_locked):
            response = self.post_batch(first.pk, second.pk)

        self.assertRedirects(response, reverse("game:week:detail", args=[self.week.pk]))
        self.assertEqual(
            self.messages(response), ["Weekly XP requests are busy. Please try again."]
        )
        self.assert_request_state(first, approved=False, xp=0)
        self.assert_request_state(second, approved=False, xp=0)
