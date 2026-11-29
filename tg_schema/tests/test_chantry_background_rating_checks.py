"""tg_schema 0016 repairs legacy Chantry ratings and adds stricter checks."""

import importlib
from unittest.mock import ANY, MagicMock, call, patch

from django.db import IntegrityError, connection, models, transaction
from django.test import SimpleTestCase, TransactionTestCase
from django.test.utils import CaptureQueriesContext

from characters.models.core.background_block import Background
from characters.models.core.human import Human
from locations.models.core.location import LocationModel
from locations.models.mage.chantry import Chantry, ChantryBackgroundRating
from tg_schema.schema import table_columns
from tg_schema.tests.legacy_sqlite import sqlite_rebuild_only

migration = importlib.import_module("tg_schema.migrations.0016_chantry_background_rating_checks")
TABLE = ChantryBackgroundRating._meta.db_table
OLD_NAME = "locations_chantrybackgroundrating_rating_range"
CURRENT_NAMES = {
    "locations_chantrybackgroundrating_rating_0_to_5",
    "locations_chantrybackgroundrating_one_link",
}
LEGACY_CHECK = models.CheckConstraint(
    name=OLD_NAME,
    condition=models.Q(rating__gte=0, rating__lte=10),
)


class PostgreSQLChantryBackgroundRatingChecksTests(SimpleTestCase):
    def setUp(self):
        database = MagicMock(name="postgresql_connection")
        database.vendor = "postgresql"
        database.ops.quote_name.side_effect = lambda name: f'"{name}"'
        database.introspection.get_constraints.return_value = {OLD_NAME: {"check": True}}
        self.cursor = database.cursor.return_value.__enter__.return_value
        self.editor = MagicMock(connection=database)

    def run_migration(self, definition):
        self.cursor.fetchone.return_value = (definition,)
        columns = {"rating", "linked_location_id", "linked_character_id"}
        with (
            patch.object(migration, "_migration_model", return_value=ChantryBackgroundRating),
            patch.object(migration, "table_columns", return_value=columns),
        ):
            migration.ensure_chantry_background_rating_checks(None, self.editor)

    def assert_legacy_definition_was_read(self):
        self.cursor.execute.assert_called_once()
        sql, params = self.cursor.execute.call_args.args
        self.assertIn("pg_get_constraintdef", sql)
        self.assertEqual(tuple(params), (TABLE, OLD_NAME))

    def test_custom_predicate_using_the_legacy_name_is_preserved(self):
        self.run_migration("CHECK (((rating >= 2) AND (rating <= 10)))")

        self.editor.execute.assert_not_called()
        self.editor.remove_constraint.assert_not_called()
        self.editor.add_constraint.assert_not_called()
        self.assert_legacy_definition_was_read()

    def test_generated_legacy_predicate_is_repaired_and_replaced(self):
        self.run_migration('CHECK ((("rating" >= 0) AND ("rating" <= 10)))')

        writes = [
            operation
            for operation in self.editor.method_calls
            if operation[0] in {"execute", "remove_constraint", "add_constraint"}
        ]
        self.assertEqual(
            writes,
            [
                call.execute(ANY, (0, 0, 5, 0, 5)),
                call.execute(ANY, params=None),
                call.execute("SET CONSTRAINTS ALL IMMEDIATE", params=None),
                call.remove_constraint(ChantryBackgroundRating, LEGACY_CHECK),
                *(
                    call.add_constraint(ChantryBackgroundRating, check)
                    for check in migration.CHECKS
                ),
            ],
        )
        rating_sql, link_sql, _ = (args[0] for args, _ in self.editor.execute.call_args_list)
        self.assertIn('SET "rating" = CASE', rating_sql)
        self.assertIn('SET "linked_character_id" = NULL', link_sql)
        self.assert_legacy_definition_was_read()


@sqlite_rebuild_only
class ChantryBackgroundRatingChecksMigrationTests(TransactionTestCase):
    def setUp(self):
        self.chantry = Chantry.objects.create(name="Library Chantry")
        self.background = Background.objects.create(name="Library", property_name="library")
        self.location = LocationModel.objects.create(name="Chantry Library")
        self.character = Human.objects.create(name="Chantry Ally")

    def replace_checks(self, constraints):
        # SQLite's editor remakes the table from the model's active metadata.
        with (
            patch.object(ChantryBackgroundRating._meta, "constraints", constraints),
            connection.schema_editor() as editor,
        ):
            editor.add_constraint(ChantryBackgroundRating, LEGACY_CHECK)

    def use_legacy_checks(self, *checks):
        current = ChantryBackgroundRating._meta.constraints
        other_checks = [check for check in current if check.name not in CURRENT_NAMES | {OLD_NAME}]
        self.addCleanup(self.replace_checks, current)
        self.replace_checks([*other_checks, *checks])

    def make_rating(self, **fields):
        rating = ChantryBackgroundRating.objects.create(
            chantry=self.chantry, bg=self.background, **fields
        )
        # Remove any unrepaired fixture row before restoring the live table on failure.
        self.addCleanup(self.row_for(rating.pk).delete)
        return rating

    @staticmethod
    def row_for(pk):
        return ChantryBackgroundRating.objects.filter(pk=pk)

    @staticmethod
    def constraint_names():
        with connection.cursor() as cursor:
            return set(connection.introspection.get_constraints(cursor, TABLE))

    @staticmethod
    def run_migration():
        with connection.schema_editor() as editor:
            migration.ensure_chantry_background_rating_checks(None, editor)

    def assert_no_schema_or_data_writes(self):
        with CaptureQueriesContext(connection) as queries:
            self.run_migration()
        changes = [
            query["sql"]
            for query in queries
            if query["sql"]
            .lstrip()
            .upper()
            .startswith(("CREATE", "DROP", "ALTER", "UPDATE", "INSERT", "DELETE"))
        ]
        self.assertEqual(changes, [])
        with connection.schema_editor(collect_sql=True) as editor:
            migration.ensure_chantry_background_rating_checks(None, editor)
        self.assertEqual(editor.collected_sql, [])

    def assert_checks_reject_invalid_writes(self, row):
        for values in (
            {"rating": -1},
            {"rating": 6},
            {"linked_location_id": self.location.pk, "linked_character_id": self.character.pk},
        ):
            with (
                self.subTest(values=values),
                self.assertRaises(IntegrityError),
                transaction.atomic(),
            ):
                row.update(**values)

    def test_legacy_rows_are_repaired_before_one_rebuild(self):
        self.use_legacy_checks(LEGACY_CHECK)
        rating = self.make_rating(
            rating=5,
            note="Preserve this note",
            url="https://example.test/library/",
            complete=True,
            display_alt_name=True,
        )
        row = self.row_for(rating.pk)
        row.update(rating=8, linked_location=self.location, linked_character=self.character)
        untouched = self.make_rating(rating=0, linked_character=self.character)
        untouched_row = self.row_for(untouched.pk)
        before = row.values().get()
        untouched_before = untouched_row.values().get()
        self.assertEqual(before["rating"], 8)
        self.assertEqual(before["linked_character_id"], self.character.pk)

        with CaptureQueriesContext(connection) as queries:
            self.run_migration()

        create_tables = [
            query["sql"] for query in queries if query["sql"].startswith("CREATE TABLE")
        ]
        self.assertEqual(len(create_tables), 1, create_tables)
        self.assertEqual(row.values().get(), {**before, "rating": 5, "linked_character_id": None})
        self.assertEqual(untouched_row.values().get(), untouched_before)
        self.assertLessEqual(CURRENT_NAMES, self.constraint_names())
        self.assertNotIn(OLD_NAME, self.constraint_names())
        self.assert_checks_reject_invalid_writes(row)
        self.assert_no_schema_or_data_writes()

    def test_legacy_table_without_a_rating_check_clamps_negative_ratings(self):
        self.use_legacy_checks()
        rating = self.make_rating(rating=0)
        row = self.row_for(rating.pk)
        row.update(rating=-3)

        self.run_migration()

        self.assertEqual(row.get().rating, 0)
        self.assertLessEqual(CURRENT_NAMES, self.constraint_names())
        self.assert_checks_reject_invalid_writes(row)

    def test_preclean_clamps_ratings_without_both_link_columns(self):
        self.use_legacy_checks(LEGACY_CHECK)
        rating = self.make_rating(rating=5, linked_location=self.location)
        row = self.row_for(rating.pk)
        row.update(rating=7)
        missing_field = ChantryBackgroundRating._meta.get_field("linked_character")
        with (
            patch.object(ChantryBackgroundRating._meta, "constraints", [LEGACY_CHECK]),
            connection.schema_editor() as editor,
        ):
            editor.remove_field(ChantryBackgroundRating, missing_field)
        self.addCleanup(self.restore_legacy_link_field, missing_field)
        self.assertNotIn(missing_field.column, table_columns(connection, TABLE))

        with CaptureQueriesContext(connection) as queries, connection.schema_editor() as editor:
            migration.repair_chantry_background_ratings(editor)

        self.assertEqual(
            row.values_list("rating", "linked_location_id").get(), (5, self.location.pk)
        )
        changes = [query["sql"] for query in queries if query["sql"].startswith("UPDATE")]
        self.assertEqual(len(changes), 1, changes)
        self.assertNotIn("linked_character_id", changes[0])
        self.assertNotIn(missing_field.column, table_columns(connection, TABLE))

    def restore_legacy_link_field(self, field):
        with (
            patch.object(ChantryBackgroundRating._meta, "constraints", [LEGACY_CHECK]),
            connection.schema_editor() as editor,
        ):
            editor.add_field(ChantryBackgroundRating, field)

    def test_fresh_checks_are_enforced_without_a_rebuild(self):
        rating = self.make_rating(rating=5, linked_location=self.location)

        self.assertLessEqual(CURRENT_NAMES, self.constraint_names())
        self.assertNotIn(OLD_NAME, self.constraint_names())
        self.assert_checks_reject_invalid_writes(self.row_for(rating.pk))
        self.assert_no_schema_or_data_writes()

    def test_custom_predicate_using_the_legacy_name_is_preserved(self):
        self.use_legacy_checks(
            models.CheckConstraint(name=OLD_NAME, condition=models.Q(rating__gte=2, rating__lte=10))
        )
        rating = self.make_rating(rating=5, linked_location=self.location)
        row = self.row_for(rating.pk)
        row.update(rating=8, linked_character=self.character)
        before = row.values().get()
        with self.assertRaises(IntegrityError), transaction.atomic():
            row.update(rating=1)

        with self.subTest("migration makes no writes"):
            self.assert_no_schema_or_data_writes()
        with self.subTest("custom minimum remains enforced"):
            with self.assertRaises(IntegrityError), transaction.atomic():
                row.update(rating=1)
        self.assertEqual(row.values().get(), before)

    def test_unmanaged_index_skips_legacy_table_and_leaves_data_untouched(self):
        self.use_legacy_checks(LEGACY_CHECK)
        rating = self.make_rating(rating=0)
        row = self.row_for(rating.pk)
        row.update(rating=8, linked_location=self.location, linked_character=self.character)
        before = row.values().get()
        with connection.cursor() as cursor:
            cursor.execute(
                'CREATE INDEX "legacy_chantry_rating_test_idx" '
                'ON "locations_chantrybackgroundrating" ("rating")'
            )
        try:
            self.assert_no_schema_or_data_writes()
            self.assertEqual(row.values().get(), before)
            names = self.constraint_names()
            self.assertIn("legacy_chantry_rating_test_idx", names)
            self.assertIn(OLD_NAME, names)
            self.assertTrue(CURRENT_NAMES.isdisjoint(names))
        finally:
            with connection.cursor() as cursor:
                cursor.execute('DROP INDEX IF EXISTS "legacy_chantry_rating_test_idx"')
