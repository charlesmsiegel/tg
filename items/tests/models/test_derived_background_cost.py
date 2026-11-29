from django.test import TestCase

from items.models.hunter.relic import HunterRelic
from items.models.mage.grimoire import Grimoire
from items.models.mage.wonder import Wonder
from items.models.mummy.relic import MummyRelic
from items.models.mummy.vessel import Vessel
from items.models.vampire.artifact import VampireArtifact
from items.models.werewolf.fetish import Fetish
from items.models.werewolf.talen import Talen
from items.models.wraith.artifact import WraithArtifact
from items.models.wraith.relic import WraithRelic


class DerivedBackgroundCostTests(TestCase):
    def test_cost_follows_saved_rating(self):
        for model, rating_field in (
            (Fetish, "rank"),
            (Talen, "rank"),
            (MummyRelic, "rank"),
            (Vessel, "rank"),
            (WraithArtifact, "level"),
            (WraithRelic, "level"),
        ):
            with self.subTest(model=model):
                item = model.objects.create(
                    name=model.__name__, background_cost=7, **{rating_field: 3}
                )
                item.refresh_from_db()
                self.assertEqual(item.background_cost, 3)

    def test_manually_priced_items_keep_their_cost(self):
        for model, rating in (
            (Wonder, {"rank": 3}),
            (Grimoire, {"rank": 6}),
            (VampireArtifact, {"power_level": 2}),
            (HunterRelic, {"power_level": 2}),
        ):
            with self.subTest(model=model):
                item = model.objects.create(name=model.__name__, background_cost=7, **rating)
                item.refresh_from_db()
                self.assertEqual(item.background_cost, 7)

    def test_saving_only_rating_also_updates_cost(self):
        fetish = Fetish.objects.create(name="Fetish", rank=2)
        fetish.rank = 4
        fetish.save(update_fields=(field for field in ("rank",)))

        fetish.refresh_from_db()
        self.assertEqual((fetish.rank, fetish.background_cost), (4, 4))

    def test_positional_rating_update_also_updates_cost(self):
        relic = WraithRelic.objects.create(name="Relic", level=2)
        relic.level = 4
        relic.save(False, False, None, ("level",), skip_validation=True)

        relic.refresh_from_db()
        self.assertEqual((relic.level, relic.background_cost), (4, 4))

    def test_partial_save_ignores_cost_if_rating_is_omitted(self):
        fetish = Fetish.objects.create(name="Fetish", rank=2)
        fetish.rank = 4
        fetish.description = "Edited description"
        fetish.save(update_fields=("description", "background_cost"))

        fetish.refresh_from_db()
        self.assertEqual(fetish.description, "Edited description")
        self.assertEqual((fetish.rank, fetish.background_cost), (2, 2))

    def test_unrelated_partial_save_leaves_stored_rating_and_cost_alone(self):
        fetish = Fetish.objects.create(name="Fetish", rank=2)
        deferred = Fetish.objects.only("name").get(pk=fetish.pk)
        fetish.rank = 5
        fetish.save()
        deferred.name = "Renamed Fetish"
        deferred.save(update_fields=("name",))

        fetish.refresh_from_db()
        self.assertEqual(fetish.name, "Renamed Fetish")
        self.assertEqual((fetish.rank, fetish.background_cost), (5, 5))

    def test_name_only_save_normalizes_invalid_in_memory_cost_before_validation(self):
        fetish = Fetish.objects.create(name="Fetish", rank=2)
        fetish.name = "Revised Fetish"
        fetish.background_cost = -1

        fetish.save(update_fields=("name",))

        self.assertEqual(fetish.background_cost, 2)
        fetish.refresh_from_db()
        self.assertEqual(fetish.name, "Revised Fetish")
        self.assertEqual((fetish.rank, fetish.background_cost), (2, 2))
