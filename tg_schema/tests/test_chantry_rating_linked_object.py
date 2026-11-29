"""tg_schema 0002 adds ChantryBackgroundRating's linked-object columns exactly once."""

import importlib
from unittest.mock import patch

from django.db import connection
from django.test import TransactionTestCase

from locations.models.mage.chantry import ChantryBackgroundRating
from tg_schema.schema import table_columns

migration = importlib.import_module("tg_schema.migrations.0002_chantry_rating_linked_object")

TABLE = ChantryBackgroundRating._meta.db_table
LINKED_COLUMNS = {"linked_location_id", "linked_character_id"}
ONE_LINK_CHECK = next(
    check
    for check in ChantryBackgroundRating._meta.constraints
    if check.name == "locations_chantrybackgroundrating_one_link"
)


class ChantryRatingLinkedObjectMigrationTests(TransactionTestCase):
    def fields(self):
        return [ChantryBackgroundRating._meta.get_field(name) for name in migration.LINKED_FIELDS]

    def restore_schema(self):
        columns = table_columns(connection, TABLE)
        missing = [field for field in self.fields() if field.column not in columns]
        with connection.schema_editor() as editor:
            for field in missing:
                editor.add_field(ChantryBackgroundRating, field)
        with connection.cursor() as cursor:
            constraints = connection.introspection.get_constraints(cursor, TABLE)
        if ONE_LINK_CHECK.name not in constraints:
            with connection.schema_editor() as editor:
                editor.add_constraint(ChantryBackgroundRating, ONE_LINK_CHECK)

    def test_adds_each_missing_column(self):
        self.addCleanup(self.restore_schema)
        legacy_checks = [
            check for check in ChantryBackgroundRating._meta.constraints if check != ONE_LINK_CHECK
        ]
        for field in self.fields():
            with self.subTest(column=field.column):
                # Rebuild the historical schema before the check that uses both links.
                with (
                    patch.object(ChantryBackgroundRating._meta, "constraints", legacy_checks),
                    connection.schema_editor() as editor,
                ):
                    editor.remove_field(ChantryBackgroundRating, field)
                self.assertNotIn(field.column, table_columns(connection, TABLE))

                with connection.schema_editor() as editor:
                    migration.add_chantry_rating_linked_object(None, editor)

                self.assertEqual(table_columns(connection, TABLE) & LINKED_COLUMNS, LINKED_COLUMNS)

    def test_existing_columns_are_left_alone(self):
        self.assertEqual(table_columns(connection, TABLE) & LINKED_COLUMNS, LINKED_COLUMNS)
        with connection.schema_editor(collect_sql=True) as editor:
            migration.add_chantry_rating_linked_object(None, editor)
            self.assertEqual(editor.collected_sql, [])
