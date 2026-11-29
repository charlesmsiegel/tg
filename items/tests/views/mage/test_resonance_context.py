"""The item detail pages render Resonance ratings in one query."""

from django.contrib.auth.models import User
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from characters.models.mage.resonance import Resonance
from items.models.mage import Charm, Periapt, Talisman, WonderResonanceRating


class WonderResonanceContextTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create_user(username="resonance_owner")
        cls.resonances = [
            Resonance.objects.create(name=f"Measured Resonance {letter}") for letter in "ABCDE"
        ]

    def get_detail(self, url):
        with CaptureQueriesContext(connection) as captured:
            response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        # Authentication and notifications can have their own cache-dependent
        # queries. Count only the rating fetch and any standalone FK lookups.
        tables = (WonderResonanceRating._meta.db_table, Resonance._meta.db_table)
        sources = tuple(f"FROM {connection.ops.quote_name(table)}" for table in tables)
        query_count = sum(any(source in query["sql"] for source in sources) for query in captured)
        return response, query_count

    def test_more_ratings_do_not_add_queries_to_item_details(self):
        self.client.force_login(self.owner)
        for model, fields in ((Charm, {}), (Periapt, {"arete": 1}), (Talisman, {})):
            item = model.objects.create(
                name=f"Measured {model.__name__}", rank=1, owner=self.owner, **fields
            )
            urls = (
                item.get_absolute_url(),
                reverse(f"items:mage:{item.type}", args=[item.pk]),
            )
            last = self.resonances[-1]
            WonderResonanceRating.objects.create(wonder=item, resonance=last, rating=2)
            counts = {}
            for url in urls:
                response, counts[url] = self.get_detail(url)
                self.assertContains(response, last.name)

            for resonance in reversed(self.resonances[:-1]):
                WonderResonanceRating.objects.create(wonder=item, resonance=resonance, rating=2)
            missing = WonderResonanceRating.objects.create(wonder=item, resonance=None, rating=1)

            for url in urls:
                with self.subTest(model=model.__name__, url=url):
                    response, expanded_count = self.get_detail(url)
                    for resonance in self.resonances:
                        self.assertContains(response, resonance.name)
                    rows = list(response.context["resonance"])
                    self.assertIn(missing, rows)
                    self.assertEqual(
                        [row.resonance_id for row in rows if row.resonance_id is not None],
                        [resonance.pk for resonance in self.resonances],
                    )
                    self.assertEqual(expanded_count, counts[url])
                    self.assertEqual(expanded_count, 1)
