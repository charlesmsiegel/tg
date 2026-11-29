"""tg_schema 0006 adds the Garou deed-name column exactly once."""

import importlib

from django.apps import apps
from django.db import connection
from django.test import TransactionTestCase

from tg_schema.schema import table_columns

migration = importlib.import_module("tg_schema.migrations.0006_sheet_cover_facts")


class WerewolfDeedNameMigrationTests(TransactionTestCase):
    def fields(self):
        return [
            (model, model._meta.get_field(name))
            for model, names in (
                (apps.get_model(label), names) for label, names in migration.DEED_NAME_FIELDS
            )
            for name in names
        ]

    def restore_columns(self):
        for model, field in self.fields():
            if field.column not in table_columns(connection, model._meta.db_table):
                with connection.schema_editor() as editor:
                    editor.add_field(model, field)

    def test_adds_each_missing_column(self):
        self.addCleanup(self.restore_columns)
        for model, field in self.fields():
            with self.subTest(table=model._meta.db_table, column=field.column):
                # SQLite rebuilds the table from the live model, so drop one
                # column at a time.
                with connection.schema_editor() as editor:
                    editor.remove_field(model, field)
                self.assertNotIn(field.column, table_columns(connection, model._meta.db_table))

                with connection.schema_editor() as editor:
                    migration.add_werewolf_deed_name(None, editor)

                self.assertIn(field.column, table_columns(connection, model._meta.db_table))

    def test_existing_columns_are_left_alone(self):
        for model, field in self.fields():
            self.assertIn(field.column, table_columns(connection, model._meta.db_table))
        with connection.schema_editor(collect_sql=True) as editor:
            migration.add_werewolf_deed_name(None, editor)
            self.assertEqual(editor.collected_sql, [])
