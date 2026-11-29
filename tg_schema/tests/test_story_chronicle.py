"""tg_schema 0005 adds Story.chronicle exactly once, leaving existing stories unassigned."""

import importlib

from django.db import connection
from django.test import TransactionTestCase

from game.models import Story
from tg_schema.schema import format_identifier_sql, table_columns

migration = importlib.import_module("tg_schema.migrations.0005_story_chronicle")
TABLE = Story._meta.db_table


class StoryChronicleMigrationTests(TransactionTestCase):
    def field(self):
        return Story._meta.get_field("chronicle")

    def restore_column(self):
        if self.field().column not in table_columns(connection, TABLE):
            with connection.schema_editor() as editor:
                editor.add_field(Story, self.field())

    def test_adds_the_missing_column_and_keeps_stories(self):
        self.addCleanup(self.restore_column)
        with connection.schema_editor() as editor:
            editor.remove_field(Story, self.field())
        self.assertNotIn("chronicle_id", table_columns(connection, TABLE))
        with connection.cursor() as cursor:
            cursor.execute(
                format_identifier_sql(
                    connection,
                    "INSERT INTO {table} (name, xp_given) VALUES (%s, %s)",
                    table=TABLE,
                ),
                ["Legacy", False],
            )

        with connection.schema_editor() as editor:
            migration.add_story_chronicle(None, editor)

        self.assertIn("chronicle_id", table_columns(connection, TABLE))
        legacy = Story.objects.get(name="Legacy")
        self.assertIsNone(legacy.chronicle)

    def test_existing_column_is_left_alone(self):
        self.assertIn("chronicle_id", table_columns(connection, TABLE))
        with connection.schema_editor(collect_sql=True) as editor:
            migration.add_story_chronicle(None, editor)
            self.assertEqual(editor.collected_sql, [])
