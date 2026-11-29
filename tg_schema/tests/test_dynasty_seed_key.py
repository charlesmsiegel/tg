"""Exercise the seed identity patch against real legacy-schema tables."""

import importlib
from functools import partial
from unittest import mock

from django.db import IntegrityError, connection, models, transaction
from django.test import TransactionTestCase
from django.test.utils import isolate_apps

from tg_schema.schema import format_identifier_sql, table_columns
from tg_schema.tests.legacy_sqlite import sqlite_rowid_only


class DynastySeedMigrationTests(TransactionTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.patch = importlib.import_module("tg_schema.migrations.0014_dynasty_seed_key")

    @isolate_apps()
    def setUp(self):
        class Dynasty(models.Model):
            name = models.CharField(max_length=100, unique=True)
            seed_key = models.CharField(max_length=150, null=True, blank=True, editable=False)

            class Meta:
                app_label = "tg_schema"
                db_table = "dynasty_identity_migration_test"
                constraints = [
                    models.UniqueConstraint(
                        fields=["seed_key"], name="test_unique_dynasty_seed_key"
                    )
                ]

        self.model = Dynasty
        self.lookup = mock.patch.object(self.patch, "live_model", return_value=Dynasty)
        self.lookup.start()
        self.addCleanup(self.lookup.stop)
        self.addCleanup(self.drop_table)

    def drop_table(self):
        with connection.cursor() as cursor:
            cursor.execute(
                format_identifier_sql(
                    connection, "DROP TABLE IF EXISTS {table}", table=self.model._meta.db_table
                )
            )

    def legacy_table(self, *, with_column=False):
        sql = partial(format_identifier_sql, connection, table=self.model._meta.db_table)
        column = ", seed_key varchar(150) NULL" if with_column else ""
        with connection.cursor() as cursor:
            cursor.execute(
                sql(
                    "CREATE TABLE {table} (id integer PRIMARY KEY, "
                    f"name varchar(100) UNIQUE NOT NULL{column})"
                )
            )
            cursor.execute(sql("INSERT INTO {table} (id, name) VALUES (7, %s)"), ["First Dynasty"])

    def run_patch(self):
        with connection.schema_editor() as editor:
            self.patch.add_dynasty_seed_key(None, editor)

    def assert_identity_contract(self):
        title = self.model.objects.get(pk=7)
        self.assertEqual(title.name, "First Dynasty")
        self.assertIsNone(title.seed_key)
        self.model.objects.create(name="Unseeded")
        self.model.objects.create(name="Seeded", seed_key="mummy.dynasty.old_kingdom_1")
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.model.objects.create(name="Duplicate", seed_key="mummy.dynasty.old_kingdom_1")

    @sqlite_rowid_only
    def test_adds_missing_column_and_unique_identity_without_rewriting_rows(self):
        self.legacy_table()
        self.run_patch()
        self.run_patch()
        self.assert_identity_contract()

    @sqlite_rowid_only
    def test_adds_constraint_when_column_already_exists(self):
        self.legacy_table(with_column=True)
        self.run_patch()
        self.assert_identity_contract()

    def test_existing_schema_has_no_ddl_on_repeat(self):
        with connection.schema_editor() as editor:
            editor.create_model(self.model)
        with connection.schema_editor(collect_sql=True) as editor:
            self.patch.add_dynasty_seed_key(None, editor)
            self.assertEqual(editor.collected_sql, [])

    def test_missing_model_field_or_table_is_skipped(self):
        self.run_patch()  # No table.
        with mock.patch.object(self.patch, "live_model", return_value=None):
            self.run_patch()
        self.legacy_table()
        with mock.patch.object(self.patch, "live_field", return_value=None):
            self.run_patch()
        self.assertNotIn("seed_key", table_columns(connection, self.model._meta.db_table))

    @sqlite_rowid_only
    def test_later_model_constraint_removal_does_not_break_historical_patch(self):
        self.legacy_table(with_column=True)
        with mock.patch.object(self.model._meta, "constraints", []):
            self.run_patch()
        with connection.cursor() as cursor:
            constraints = connection.introspection.get_constraints(
                cursor, self.model._meta.db_table
            )
        self.assertTrue(constraints["unique_dynasty_seed_key"]["unique"])
        self.assertEqual(constraints["unique_dynasty_seed_key"]["columns"], ["seed_key"])
        self.assert_identity_contract()
