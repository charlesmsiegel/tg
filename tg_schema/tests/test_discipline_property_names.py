"""tg_schema 0003 links legacy Discipline rows to Vampire trait fields."""

import importlib
from types import SimpleNamespace
from unittest.mock import patch

from django.db import connection
from django.test import SimpleTestCase, TestCase

from characters.models.vampire.discipline import Discipline
from characters.rules.limits import VAMPIRE_DISCIPLINES

migration = importlib.import_module("tg_schema.migrations.0003_discipline_property_names")


class DisciplinePropertyNameGuardTests(SimpleTestCase):
    def test_frozen_fields_match_the_current_discipline_ratings(self):
        self.assertCountEqual(migration.DISCIPLINE_FIELDS, VAMPIRE_DISCIPLINES.fields)

    def test_missing_property_name_field_skips_before_using_the_connection(self):
        live_field = migration.live_field
        with patch.object(
            migration,
            "live_field",
            side_effect=lambda model, name: (
                None if name == "property_name" else live_field(model, name)
            ),
        ):
            migration.backfill_discipline_property_names(None, SimpleNamespace())


class DisciplinePropertyNameMigrationTests(TestCase):
    def legacy_discipline(self, name):
        discipline = Discipline.objects.create(name=name)
        Discipline.objects.filter(pk=discipline.pk).update(property_name="")
        return discipline

    def run_migration(self):
        migration.backfill_discipline_property_names(None, SimpleNamespace(connection=connection))

    def test_blank_property_names_use_the_same_normalization_as_discipline_save(self):
        titles = [(field.replace("_", " ").title(), field) for field in VAMPIRE_DISCIPLINES.fields]
        expected = {}
        for name, field in [*titles, ("  Présence?!  ", "presence")]:
            legacy = self.legacy_discipline(name)
            self.assertEqual(legacy.property_name, field)
            expected[legacy.pk] = legacy.property_name

        self.run_migration()

        actual = dict(Discipline.objects.filter(pk__in=expected).values_list("pk", "property_name"))
        self.assertEqual(actual, expected)

    def test_backfill_fills_known_blanks_and_preserves_custom_names_on_rerun(self):
        legacy = self.legacy_discipline("Celerity")
        custom = Discipline.objects.create(name="Potence", property_name="custom_potence")
        unrelated = self.legacy_discipline("Homebrew Discipline")

        for _ in range(2):
            self.run_migration()
            legacy.refresh_from_db()
            custom.refresh_from_db()
            unrelated.refresh_from_db()
            self.assertEqual(legacy.property_name, "celerity")
            self.assertEqual(custom.property_name, "custom_potence")
            self.assertEqual(unrelated.property_name, "")

    def test_a_missing_inherited_column_is_skipped(self):
        legacy = self.legacy_discipline("Celerity")
        field = Discipline._meta.get_field("property_name")
        owner_table = field.model._meta.db_table
        original_columns = migration.table_columns

        def without_property_name(db, table):
            columns = original_columns(db, table)
            return columns - {field.column} if table == owner_table else columns

        with patch.object(migration, "table_columns", side_effect=without_property_name):
            self.run_migration()

        legacy.refresh_from_db()
        self.assertEqual(legacy.property_name, "")
