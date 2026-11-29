"""The XP spending service works for every gameline whose model overrides ``spend_xp``."""

from django.contrib.auth.models import User
from django.test import TestCase

from characters.models.changeling.changeling import Changeling
from characters.models.core.attribute_block import Attribute
from characters.models.demon.demon import Demon
from characters.models.demon.thrall import Thrall
from characters.models.hunter.hunter import Hunter
from characters.models.vampire.path import Path
from characters.models.vampire.vampire import Vampire
from characters.models.werewolf.garou import Werewolf
from characters.models.wraith.wraith import Wraith
from characters.services.xp_spending import XPSpendingServiceFactory


class GamelineAttributeXPSpendTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="player")
        self.strength, _ = Attribute.objects.get_or_create(
            name="Strength", property_name="strength"
        )

    def spend_attribute(self, model):
        character = model.objects.create(name=f"Test {model.__name__}", owner=self.user, xp=50)
        service = XPSpendingServiceFactory.get_service(character)
        return service.spend("Attribute", self.strength)

    def test_attribute_spend_for_each_gameline(self):
        for model in (Vampire, Werewolf, Wraith, Changeling, Demon, Thrall, Hunter):
            with self.subTest(model=model.__name__):
                result = self.spend_attribute(model)
                self.assertTrue(result.success, result.error)

    def test_quote_and_spend_agree_on_a_vampires_derived_virtues(self):
        path = Path.objects.create(name="Test path", requires_instinct=False)
        character = Vampire.objects.create(
            name="Legacy path follower",
            owner=self.user,
            path=path,
            conviction=2,
            path_rating=5,
            strength=2,
            xp=12,
        )
        Vampire.objects.filter(pk=character.pk).update(has_conviction=False)
        character.refresh_from_db()
        service = XPSpendingServiceFactory.get_service(character)

        quote = service.quote("Attribute", self.strength)
        self.assertEqual((quote.trait_value, quote.cost), (3, 8))
        self.assertFalse(character.has_conviction)
        result = service.spend("Attribute", self.strength)
        self.assertTrue(result.success, result.error)
        character.refresh_from_db()
        self.assertEqual(character.xp, 4)
        self.assertFalse(character.has_conviction)
