"""WeeklyXPRequest: one request per week and character, and a locked XP award."""

from datetime import date
from unittest import mock

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models.query import QuerySet
from django.test import TestCase

from characters.models.core import Character
from characters.models.core.human import Human
from game.models import Scene, Week, WeeklyXPRequest


class WeeklyXPRequestTests(TestCase):
    def setUp(self):
        self.char = Human.objects.create(name="Claimant")
        self.week = Week.objects.create(end_date=date(2024, 1, 14))

    def test_a_second_request_for_the_week_is_invalid(self):
        WeeklyXPRequest.objects.create(character=self.char, week=self.week)
        with self.assertRaisesMessage(
            ValidationError, "This character already has an XP request for this week."
        ):
            WeeklyXPRequest.objects.create(character=self.char, week=self.week)

    def test_the_database_refuses_a_duplicate(self):
        WeeklyXPRequest.objects.create(character=self.char, week=self.week)
        duplicate = WeeklyXPRequest(character=self.char, week=self.week)
        with self.assertRaises(IntegrityError), transaction.atomic():
            duplicate.save(skip_validation=True)

    def test_other_weeks_are_separate(self):
        other = Week.objects.create(end_date=date(2024, 1, 21))
        WeeklyXPRequest.objects.create(character=self.char, week=self.week)
        WeeklyXPRequest.objects.create(character=self.char, week=other)
        self.assertEqual(WeeklyXPRequest.objects.count(), 2)

    def test_each_criterion_contributes_exactly_one_xp(self):
        request = WeeklyXPRequest(finishing=False)
        self.assertEqual(request.total_xp(), 0)
        for criterion in ("finishing", "learning", "rp", "focus", "standingout"):
            with self.subTest(criterion=criterion):
                setattr(request, criterion, True)
                self.assertEqual(request.total_xp(), 1)
                setattr(request, criterion, False)

    def test_criterion_declaration_names_each_claim_and_its_scene(self):
        self.assertEqual(
            [criterion[:2] for criterion in WeeklyXPRequest.CRITERIA],
            [
                ("finishing", None),
                ("learning", "learning_scene"),
                ("rp", "rp_scene"),
                ("focus", "focus_scene"),
                ("standingout", "standingout_scene"),
            ],
        )

    def test_model_validation_requires_each_claimed_scene(self):
        request = WeeklyXPRequest(learning=True, rp=True, focus=True, standingout=True)

        with self.assertRaises(ValidationError) as raised:
            request.clean()

        self.assertEqual(
            raised.exception.message_dict,
            {
                "learning_scene": ["Learning scene required when learning XP is claimed"],
                "rp_scene": ["RP scene required when RP XP is claimed"],
                "focus_scene": ["Focus scene required when focus XP is claimed"],
                "standingout_scene": [
                    "Standing out scene required when standing out XP is claimed"
                ],
            },
        )

    def test_approve_persists_all_criterion_overrides_and_only_criterion_fields(self):
        request = WeeklyXPRequest.objects.create(character=self.char, week=self.week)
        overrides = {"finishing": False}
        for criterion in ("learning", "rp", "focus", "standingout"):
            overrides[criterion] = True
            overrides[f"{criterion}_scene"] = Scene.objects.create(name=criterion)

        self.assertEqual(request.approve(xp_data={**overrides, "week_id": None}), 4)

        request.refresh_from_db()
        self.char.refresh_from_db()
        self.assertTrue(request.approved)
        self.assertEqual(request.week, self.week)
        self.assertEqual(self.char.xp, 4)
        for field, value in overrides.items():
            with self.subTest(field=field):
                self.assertEqual(getattr(request, field), value)

    def test_approve_rejects_missing_scene_without_awarding_xp(self):
        request = WeeklyXPRequest.objects.create(character=self.char, week=self.week)

        with self.assertRaises(ValidationError) as raised:
            request.approve(xp_data={"focus": True})

        self.assertEqual(list(raised.exception.message_dict), ["focus_scene"])
        self.assertFalse(request.approved)
        request.refresh_from_db()
        self.char.refresh_from_db()
        self.assertFalse(request.approved)
        self.assertFalse(request.focus)
        self.assertEqual(self.char.xp, 0)

    def test_approve_locks_the_character_and_adds_to_its_current_xp(self):
        xp_request = WeeklyXPRequest.objects.create(character=self.char, week=self.week)
        self.assertEqual(xp_request.character.xp, 0)  # cached before the award below
        Character.objects.filter(pk=self.char.pk).update(xp=5)  # e.g. a scene award meanwhile
        original = QuerySet.select_for_update
        with mock.patch.object(
            QuerySet, "select_for_update", autospec=True, side_effect=original
        ) as locks:
            self.assertEqual(xp_request.approve(), 1)
        locked = {call.args[0].model for call in locks.call_args_list}
        self.assertIn(Character, locked)
        self.char.refresh_from_db()
        self.assertEqual(self.char.xp, 6)
