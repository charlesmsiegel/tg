"""Exercise the profile text upgrade against real legacy SQLite columns."""

import importlib
from contextlib import ExitStack
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.test import TransactionTestCase
from django.test.utils import CaptureQueriesContext

from accounts.models import Profile
from tg_schema.schema import format_identifier_sql
from tg_schema.tests.legacy_sqlite import sqlite_rebuild_only

migration = importlib.import_module("tg_schema.migrations.0017_profile_text_not_null")
TABLE = Profile._meta.db_table
TEXT_COLUMNS = ("lines", "veils")


@sqlite_rebuild_only
class ProfileTextNotNullMigrationTests(TransactionTestCase):
    @staticmethod
    def run_migration():
        with connection.schema_editor() as editor:
            migration.enforce_profile_text_not_null(None, editor)

    @staticmethod
    def table_sql(template, **identifiers):
        return format_identifier_sql(connection, template, table=TABLE, **identifiers)

    @staticmethod
    def make_profile(username):
        return get_user_model().objects.create_user(username).profile

    @staticmethod
    def text_nullability():
        with connection.cursor() as cursor:
            columns = connection.introspection.get_table_description(cursor, TABLE)
        return {column.name: column.null_ok for column in columns if column.name in TEXT_COLUMNS}

    @staticmethod
    def sequence():
        with connection.cursor() as cursor:
            cursor.execute("SELECT seq FROM sqlite_sequence WHERE name = %s", [TABLE])
            return cursor.fetchone()[0]

    @staticmethod
    def rebuild_profile(*nullable):
        # This fixture changes the real table while keeping live field metadata current.
        with ExitStack() as stack:
            for name in TEXT_COLUMNS:
                stack.enter_context(
                    patch.object(Profile._meta.get_field(name), "null", name in nullable)
                )
            editor = stack.enter_context(connection.schema_editor())
            editor._remake_table(Profile)

    def restore_current_table(self):
        for name in TEXT_COLUMNS:
            Profile.objects.filter(**{f"{name}__isnull": True}).update(**{name: ""})
        self.rebuild_profile()

    def use_legacy_columns(self, *nullable):
        self.rebuild_profile(*nullable)
        self.addCleanup(self.restore_current_table)

    def assert_migration_does_not_write(self):
        with CaptureQueriesContext(connection) as queries:
            self.run_migration()
        writes = ("ALTER ", "CREATE ", "DROP ", "UPDATE ", "INSERT ", "DELETE ")
        self.assertEqual(
            [query["sql"] for query in queries if query["sql"].lstrip().upper().startswith(writes)],
            [],
        )

    def test_legacy_nulls_are_backfilled_in_one_rebuild_and_other_values_survive(self):
        self.use_legacy_columns(*TEXT_COLUMNS)
        self.assertEqual(self.text_nullability(), {"lines": True, "veils": True})
        first = self.make_profile("legacy_lines")
        second = self.make_profile("legacy_veils")
        Profile.objects.filter(pk=first.pk).update(
            lines=None, veils="  Preserve these veils\n", lines_toggle=True
        )
        Profile.objects.filter(pk=second.pk).update(
            lines="Preserve these lines\n  ", veils=None, veils_toggle=True
        )
        expected = {row["id"]: row for row in Profile.objects.values()}
        expected[first.pk]["lines"] = ""
        expected[second.pk]["veils"] = ""
        discarded = self.make_profile("deleted_profile")
        discarded_pk = discarded.pk
        discarded_user_pk = discarded.user_id
        discarded.user.delete()
        self.assertEqual(self.sequence(), discarded_pk)

        with CaptureQueriesContext(connection) as queries:
            self.run_migration()

        self.assertEqual({row["id"]: row for row in Profile.objects.values()}, expected)
        self.assertEqual(self.text_nullability(), {"lines": False, "veils": False})
        self.assertEqual(
            sum(query["sql"].lstrip().upper().startswith("CREATE TABLE ") for query in queries), 1
        )
        for name in TEXT_COLUMNS:
            with self.subTest(column=name), self.assertRaises(IntegrityError), transaction.atomic():
                Profile.objects.filter(pk=first.pk).update(**{name: None})
        with self.assertRaises(IntegrityError), transaction.atomic():
            Profile.objects.filter(pk=first.pk).update(user_id=discarded_user_pk)

        self.assertEqual(self.sequence(), discarded_pk)
        new = self.make_profile("after_migration")
        self.assertGreater(new.pk, discarded_pk)
        new.refresh_from_db()
        self.assertEqual((new.lines, new.veils), ("", ""))
        self.assert_migration_does_not_write()

    def test_empty_table_keeps_the_last_allocated_primary_key(self):
        self.use_legacy_columns(*TEXT_COLUMNS)
        previous = self.make_profile("last_profile")
        previous_pk = previous.pk
        previous.user.delete()
        self.assertFalse(Profile.objects.exists())

        self.run_migration()

        self.assertEqual(self.text_nullability(), {"lines": False, "veils": False})
        self.assertEqual(self.sequence(), previous_pk)
        self.assertGreater(self.make_profile("next_profile").pk, previous_pk)

    def test_one_column_can_already_be_not_null(self):
        self.use_legacy_columns("veils")
        profile = self.make_profile("partially_upgraded")
        Profile.objects.filter(pk=profile.pk).update(lines="Kept", veils=None)

        self.run_migration()

        profile.refresh_from_db()
        self.assertEqual((profile.lines, profile.veils), ("Kept", ""))
        self.assertEqual(self.text_nullability(), {"lines": False, "veils": False})

    def test_already_current_table_needs_no_writes(self):
        self.assertEqual(self.text_nullability(), {"lines": False, "veils": False})
        self.assert_migration_does_not_write()

    def test_missing_table_is_skipped(self):
        renamed = f"{TABLE}_retired"
        with connection.schema_editor() as editor:
            editor.alter_db_table(Profile, TABLE, renamed)
        try:
            self.assert_migration_does_not_write()
            self.assertNotIn(TABLE, connection.introspection.table_names())
        finally:
            with connection.schema_editor() as editor:
                editor.alter_db_table(Profile, renamed, TABLE)

    def test_one_missing_physical_column_skips_without_backfilling_the_other(self):
        self.use_legacy_columns(*TEXT_COLUMNS)
        profile = self.make_profile("future_profile")
        Profile.objects.filter(pk=profile.pk).update(lines=None)
        with connection.cursor() as cursor:
            cursor.execute(
                self.table_sql(
                    "ALTER TABLE {table} RENAME COLUMN {column} TO {renamed}",
                    column="veils",
                    renamed="retired_veils",
                )
            )
        try:
            self.assert_migration_does_not_write()
            self.assertEqual(self.text_nullability(), {"lines": True})
            self.assertIsNone(Profile.objects.values_list("lines", flat=True).get(pk=profile.pk))
        finally:
            with connection.cursor() as cursor:
                cursor.execute(
                    self.table_sql(
                        "ALTER TABLE {table} RENAME COLUMN {column} TO {renamed}",
                        column="retired_veils",
                        renamed="veils",
                    )
                )

    def test_unmanaged_column_keeps_legacy_table_and_its_values(self):
        self.use_legacy_columns(*TEXT_COLUMNS)
        profile = self.make_profile("custom_profile")
        Profile.objects.filter(pk=profile.pk).update(lines=None)
        with connection.cursor() as cursor:
            cursor.execute(self.table_sql("ALTER TABLE {table} ADD COLUMN private_label TEXT"))
            cursor.execute(
                self.table_sql("UPDATE {table} SET private_label = %s WHERE id = %s"),
                ["Keep this extension", profile.pk],
            )

        self.assert_migration_does_not_write()
        self.assertEqual(self.text_nullability(), {"lines": True, "veils": True})
        with connection.cursor() as cursor:
            cursor.execute(
                self.table_sql("SELECT lines, private_label FROM {table} WHERE id = %s"),
                [profile.pk],
            )
            self.assertEqual(cursor.fetchone(), (None, "Keep this extension"))
