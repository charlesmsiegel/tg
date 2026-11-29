from django.apps import apps
from django.db import DEFAULT_DB_ALIAS
from django.db.models.signals import post_save
from django.test import SimpleTestCase, TestCase

from characters.models.core.character import Character, CharacterModel
from characters.models.core.human import Human
from characters.models.mage.mage import Mage
from game.models import Chronicle, Journal
from game.signals import create_journal_for_character


class JournalSignalRegistrationTests(SimpleTestCase):
    def test_unrelated_save_does_not_dispatch_journal_receiver(self):
        responses = post_save.send(
            sender=Chronicle,
            instance=Chronicle(name="Ordinary Chronicle"),
            created=True,
            raw=False,
            using=DEFAULT_DB_ALIAS,
            update_fields=None,
        )

        self.assertNotIn(create_journal_for_character, [receiver for receiver, _ in responses])


class JournalSignalTests(TestCase):
    def test_creating_a_character_or_concrete_subclass_creates_one_journal(self):
        for model in (CharacterModel, Character, Human, Mage):
            with self.subTest(model=model.__name__):
                character = model.objects.create(name=f"New {model.__name__}")
                journal = Journal.objects.get(character_id=character.pk)
                character.name = f"Renamed {model.__name__}"
                character.save()
                self.assertEqual(Journal.objects.get(character_id=character.pk), journal)

    def test_repeated_ready_does_not_duplicate_character_receiver(self):
        game = apps.get_app_config("game")
        game.ready()
        game.ready()
        character = Human.objects.create(name="Repeated AppConfig")

        responses = post_save.send(
            sender=Human,
            instance=character,
            created=False,
            raw=False,
            using=DEFAULT_DB_ALIAS,
            update_fields=None,
        )

        self.assertEqual(
            [receiver for receiver, _ in responses].count(create_journal_for_character), 1
        )

    def test_raw_character_created_signal_still_provisions_a_journal(self):
        character = Human.objects.create(name="Fixture character")
        Journal.objects.filter(character_id=character.pk).delete()

        post_save.send(
            sender=Human,
            instance=character,
            created=True,
            raw=True,
            using=DEFAULT_DB_ALIAS,
            update_fields=None,
        )

        self.assertTrue(Journal.objects.filter(character_id=character.pk).exists())
