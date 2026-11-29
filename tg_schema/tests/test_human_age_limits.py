"""tg_schema 0009 replaces the Human age checks with the wider 0-65535 range."""

import importlib
from unittest import mock, skipUnless

from django.db import IntegrityError, connection, models, transaction
from django.test import TransactionTestCase

from characters.models.core.human import Human
from tg_schema.schema import table_columns
from tg_schema.tests.legacy_sqlite import sqlite_rebuild_only

migration = importlib.import_module("tg_schema.migrations.0009_human_age_limits")
LEGACY_LIMITS = {"age": 500, "apparent_age": 200}
CHECK_NAMES = {field: f"characters_human_reasonable_{field}" for field in LEGACY_LIMITS}


def run_migration():
    with connection.schema_editor() as schema_editor:
        migration.ensure_age_checks(None, schema_editor)


def constraint_names():
    with connection.cursor() as cursor:
        return set(connection.introspection.get_constraints(cursor, Human._meta.db_table))


class HumanAgeLimitsMigrationTests(TransactionTestCase):
    def restore_age_checks(self):
        self.replace_age_checks(
            check for check in Human._meta.constraints if check.name in CHECK_NAMES.values()
        )

    def replace_age_checks(self, age_checks):
        live_constraints = Human._meta.constraints
        other_constraints = [
            check for check in live_constraints if check.name not in CHECK_NAMES.values()
        ]
        trigger = next(check for check in live_constraints if check.name == CHECK_NAMES["age"])
        # SQLite rebuilds the table from the model metadata when adding a check.
        with (
            mock.patch.object(Human._meta, "constraints", [*other_constraints, *age_checks]),
            connection.schema_editor() as schema_editor,
        ):
            schema_editor.add_constraint(Human, trigger)

    def use_legacy_age_checks(self):
        self.addCleanup(self.restore_age_checks)
        self.replace_age_checks(
            models.CheckConstraint(
                name=CHECK_NAMES[field],
                condition=models.Q(**{f"{field}__isnull": True})
                | models.Q(**{f"{field}__gte": 0, f"{field}__lte": limit}),
            )
            for field, limit in LEGACY_LIMITS.items()
        )

    @skipUnless(connection.vendor == "sqlite", "CHECK definition equivalence uses SQLite schema.")
    def test_existing_current_checks_emit_no_ddl(self):
        with connection.schema_editor(collect_sql=True) as schema_editor:
            migration.ensure_age_checks(None, schema_editor)
        self.assertEqual(schema_editor.collected_sql, [])

    def test_checks_are_kept_and_allow_long_lived_ages(self):
        run_migration()
        run_migration()

        self.assertLessEqual(set(CHECK_NAMES.values()), constraint_names())
        Human.objects.create(name="Elder", age=2000, apparent_age=40)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Human.objects.filter(name="Elder").update(age=-1)

    @sqlite_rebuild_only
    def test_widens_legacy_checks_without_losing_an_existing_human(self):
        elder = Human.objects.create(name="Legacy elder", age=80, apparent_age=40)
        self.use_legacy_age_checks()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Human.objects.filter(pk=elder.pk).update(age=2000)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Human.objects.filter(pk=elder.pk).update(apparent_age=201)

        run_migration()

        elder.refresh_from_db()
        self.assertEqual((elder.name, elder.age, elder.apparent_age), ("Legacy elder", 80, 40))
        Human.objects.filter(pk=elder.pk).update(age=2000, apparent_age=201)
        elder.refresh_from_db()
        self.assertEqual((elder.age, elder.apparent_age), (2000, 201))
        with self.assertRaises(IntegrityError), transaction.atomic():
            Human.objects.filter(pk=elder.pk).update(age=-1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Human.objects.filter(pk=elder.pk).update(apparent_age=-1)

    @sqlite_rebuild_only
    def test_duplicate_named_legacy_check_cannot_hide_behind_the_current_check(self):
        elder = Human.objects.create(name="Legacy elder", age=80)
        self.addCleanup(self.restore_age_checks)
        narrower_check = models.CheckConstraint(
            name=CHECK_NAMES["age"], condition=models.Q(age__lte=LEGACY_LIMITS["age"])
        )
        current_checks = [
            check for check in Human._meta.constraints if check.name in CHECK_NAMES.values()
        ]
        self.replace_age_checks([narrower_check, *current_checks])
        with self.assertRaises(IntegrityError), transaction.atomic():
            Human.objects.filter(pk=elder.pk).update(age=2000)

        run_migration()

        Human.objects.filter(pk=elder.pk).update(age=2000)
        elder.refresh_from_db()
        self.assertEqual(elder.age, 2000)

    @sqlite_rebuild_only
    def test_quoted_null_in_a_legacy_check_is_replaced_by_the_live_check(self):
        elder = Human.objects.create(name="Legacy elder", age=80)
        self.addCleanup(self.restore_age_checks)
        constraint_sql = models.CheckConstraint.constraint_sql

        def with_quoted_null(check, model, schema_editor):
            sql = constraint_sql(check, model, schema_editor)
            if check.name == CHECK_NAMES["age"]:
                return sql.replace(" IS NULL", ' IS "NULL"')
            return sql

        with mock.patch.object(models.CheckConstraint, "constraint_sql", with_quoted_null):
            self.restore_age_checks()
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = %s",
                [Human._meta.db_table],
            )
            self.assertIn(' IS "NULL"', cursor.fetchone()[0])

        run_migration()

        with transaction.atomic(), self.assertRaises(IntegrityError), connection.cursor() as cursor:
            cursor.execute(
                'UPDATE "characters_human" SET "age" = %s WHERE "character_ptr_id" = %s',
                ["NULL", elder.pk],
            )

    @sqlite_rebuild_only
    def test_keeps_unmanaged_indexes_on_the_legacy_table(self):
        self.use_legacy_age_checks()
        with connection.cursor() as cursor:
            cursor.execute('CREATE INDEX "legacy_human_age_test_idx" ON "characters_human" ("age")')
        try:
            with connection.schema_editor(collect_sql=True) as schema_editor:
                migration.ensure_age_checks(None, schema_editor)
            self.assertEqual(schema_editor.collected_sql, [])

            run_migration()

            self.assertIn("legacy_human_age_test_idx", constraint_names())
        finally:
            with connection.cursor() as cursor:
                cursor.execute('DROP INDEX IF EXISTS "legacy_human_age_test_idx"')

    @sqlite_rebuild_only
    def test_a_physical_column_with_a_literal_bracket_is_left_alone(self):
        self.use_legacy_age_checks()
        with connection.cursor() as cursor:
            cursor.execute('ALTER TABLE "characters_human" RENAME COLUMN "age" TO "age]"')
        try:
            with connection.schema_editor(collect_sql=True) as schema_editor:
                migration.ensure_age_checks(None, schema_editor)
            self.assertEqual(schema_editor.collected_sql, [])
            self.assertIn("age]", table_columns(connection, Human._meta.db_table))
        finally:
            with connection.cursor() as cursor:
                cursor.execute('ALTER TABLE "characters_human" RENAME COLUMN "age]" TO "age"')

    @sqlite_rebuild_only
    def test_a_dependent_view_keeps_the_legacy_table_unchanged(self):
        elder = Human.objects.create(name="Legacy elder", age=80)
        self.use_legacy_age_checks()
        with connection.cursor() as cursor:
            cursor.execute(
                'CREATE VIEW "legacy_human_ages" AS SELECT "age" FROM "characters_human"'
            )
        try:
            run_migration()

            with connection.cursor() as cursor:
                cursor.execute('SELECT "age" FROM "legacy_human_ages"')
                self.assertEqual(cursor.fetchall(), [(80,)])
            with self.assertRaises(IntegrityError), transaction.atomic():
                Human.objects.filter(pk=elder.pk).update(age=2000)
        finally:
            with connection.cursor() as cursor:
                cursor.execute('DROP VIEW IF EXISTS "legacy_human_ages"')

    @sqlite_rebuild_only
    def test_installs_the_live_model_age_constraint_and_its_error_message(self):
        self.addCleanup(self.restore_age_checks)
        checks = {check.name: check for check in Human._meta.constraints}
        current_age = checks[CHECK_NAMES["age"]]
        self.replace_age_checks([checks[CHECK_NAMES["apparent_age"]]])
        with (
            connection.schema_editor() as schema_editor,
            mock.patch.object(
                schema_editor, "add_constraint", wraps=schema_editor.add_constraint
            ) as add_constraint,
        ):
            migration.ensure_age_checks(None, schema_editor)

        add_constraint.assert_called_once()
        model, constraint = add_constraint.call_args.args
        self.assertIs(model, Human)
        self.assertIs(constraint, current_age)
        self.assertEqual(constraint.violation_error_message, "Age must be between 0 and 65535")

    def test_skips_when_model_is_gone(self):
        with (
            mock.patch.object(migration, "live_model", return_value=None),
            connection.schema_editor() as schema_editor,
            mock.patch.object(schema_editor, "add_constraint") as add_constraint,
        ):
            migration.ensure_age_checks(None, schema_editor)
        add_constraint.assert_not_called()

    def test_skips_renamed_fields(self):
        with (
            mock.patch.object(migration, "live_field", return_value=None),
            connection.schema_editor() as schema_editor,
            mock.patch.object(schema_editor, "add_constraint") as add_constraint,
        ):
            migration.ensure_age_checks(None, schema_editor)
        add_constraint.assert_not_called()
