"""tg_schema 0010 removes duplicate weekly XP requests and makes (week, character) unique."""

import importlib
from datetime import date
from unittest import mock

from django.db import IntegrityError, connection, transaction
from django.test import TransactionTestCase

from characters.models.core.human import Human
from game.models import Week, WeeklyXPRequest
from tg_schema.schema import has_unique_index
from tg_schema.tests.legacy_sqlite import (
    insert_row,
    rebuild_without_unique_constraint,
    sqlite_rebuild_only,
)

migration = importlib.import_module("tg_schema.migrations.0010_unique_weekly_xp_request")

CONSTRAINT_SQL = ', CONSTRAINT "unique_weekly_xp_request" UNIQUE ("week_id", "character_id")'


class UniqueWeeklyXPRequestMigrationTests(TransactionTestCase):
    def setUp(self):
        self.ada = Human.objects.create(name="Ada")
        self.bo = Human.objects.create(name="Bo")
        self.week = Week.objects.create(end_date=date(2024, 1, 14))
        self.next_week = Week.objects.create(end_date=date(2024, 1, 21))

    def legacy_table(self):
        rebuild_without_unique_constraint(
            self, table=migration.TABLE, index=migration.INDEX, constraint_sql=CONSTRAINT_SQL
        )
        # Cleanups run last-in first-out: empty the table before restoring the constraint.
        self.addCleanup(WeeklyXPRequest.objects.all().delete)
        self.assertFalse(has_unique_index(connection, migration.TABLE, migration.INDEX_COLUMNS))

    def insert(self, week, character, approved=False):
        return insert_row(
            migration.TABLE,
            week_id=week and week.pk,
            character_id=character and character.pk,
            finishing=True,
            learning=False,
            rp=False,
            focus=False,
            standingout=False,
            approved=approved,
        )

    def run_migration(self):
        with connection.schema_editor() as editor:
            migration.make_weekly_xp_request_unique(None, editor)

    @sqlite_rebuild_only
    def test_duplicates_keep_the_approved_then_oldest_row_then_the_pair_is_unique(self):
        self.legacy_table()
        self.insert(self.week, self.ada)
        approved = self.insert(self.week, self.ada, approved=True)
        self.insert(self.week, self.ada, approved=True)
        oldest = self.insert(self.week, self.bo)
        self.insert(self.week, self.bo)
        other_week = self.insert(self.next_week, self.ada)

        self.run_migration()

        self.assertEqual(
            sorted(WeeklyXPRequest.objects.values_list("pk", flat=True)),
            sorted([approved, oldest, other_week]),
        )
        self.assertTrue(has_unique_index(connection, migration.TABLE, migration.INDEX_COLUMNS))
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.insert(self.week, self.ada)

    @sqlite_rebuild_only
    def test_an_approved_only_unique_index_does_not_enforce_unique_pending_requests(self):
        self.legacy_table()
        with connection.cursor() as cursor:
            cursor.execute(
                'CREATE UNIQUE INDEX "weekly_xp_approved_only" ON "game_weeklyxprequest" '
                '("week_id", "character_id") WHERE "approved"'
            )
        oldest = self.insert(self.week, self.ada)
        self.insert(self.week, self.ada)

        self.run_migration()

        self.assertEqual(list(WeeklyXPRequest.objects.values_list("pk", flat=True)), [oldest])
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.insert(self.week, self.ada)

    @sqlite_rebuild_only
    def test_rows_without_a_week_or_character_are_kept(self):
        self.legacy_table()
        self.insert(None, self.ada)
        self.insert(None, self.ada)
        self.insert(self.week, None)
        self.run_migration()
        self.assertEqual(WeeklyXPRequest.objects.count(), 3)
        self.assertTrue(has_unique_index(connection, migration.TABLE, migration.INDEX_COLUMNS))

    def test_an_existing_unique_constraint_is_left_alone(self):
        self.assertTrue(has_unique_index(connection, migration.TABLE, migration.INDEX_COLUMNS))
        self.run_migration()
        with connection.cursor() as cursor:
            names = connection.introspection.get_constraints(cursor, migration.TABLE)
        self.assertEqual(
            sum(
                1
                for spec in names.values()
                if spec["unique"] and sorted(spec["columns"]) == ["character_id", "week_id"]
            ),
            1,
        )

    @sqlite_rebuild_only
    def test_a_second_run_changes_nothing(self):
        self.legacy_table()
        self.insert(self.week, self.ada)
        self.insert(self.week, self.ada)
        self.run_migration()
        rows = list(WeeklyXPRequest.objects.values_list("pk", flat=True))
        self.run_migration()
        self.assertEqual(list(WeeklyXPRequest.objects.values_list("pk", flat=True)), rows)

    @sqlite_rebuild_only
    def test_a_renamed_column_is_skipped(self):
        self.legacy_table()
        self.insert(self.week, self.ada)
        self.insert(self.week, self.ada)
        with mock.patch.object(migration, "COLUMNS", migration.COLUMNS | {"renamed_id"}):
            self.run_migration()
        self.assertEqual(WeeklyXPRequest.objects.count(), 2)
        self.assertFalse(has_unique_index(connection, migration.TABLE, migration.INDEX_COLUMNS))
