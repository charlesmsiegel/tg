"""tg_schema migrations survive later renames: models and fields are looked up when
they run, never imported, and a missing one is skipped."""

import ast
import importlib
from pathlib import Path
from unittest import mock

from django.apps import apps
from django.conf import settings
from django.db import connection
from django.test import SimpleTestCase, TestCase, TransactionTestCase

from tg_schema import schema

MIGRATIONS = Path(schema.__file__).resolve().parent / "migrations"


class RawSqlIdentifiersTests(SimpleTestCase):
    def test_quotes_identifiers_and_leaves_value_placeholders_for_the_cursor(self):
        with mock.patch.object(connection.ops, "quote_name", side_effect=lambda name: f'"{name}"'):
            statement = schema.format_identifier_sql(
                connection,
                "UPDATE {table} SET {column} = %s WHERE {column} = %s",
                table="legacy table",
                column="order",
            )

        self.assertEqual(statement, 'UPDATE "legacy table" SET "order" = %s WHERE "order" = %s')


def local_app_import_roots():
    """Match installed packages at their checkout paths, even with an in-tree venv."""
    base_dir = settings.BASE_DIR.resolve()
    return {
        config.name.split(".")[0]
        for config in apps.get_app_configs()
        if config.name != "tg_schema"
        and Path(config.path).resolve() == base_dir.joinpath(*config.name.split("."))
    }


class LiveLookupTests(TransactionTestCase):
    def test_missing_models_and_fields_are_none(self):
        self.assertIsNone(schema.live_model("game.NoSuchModel"))
        self.assertIsNone(schema.live_model("nosuchapp.Story"))
        story = schema.live_model("game.Story")
        self.assertIsNone(schema.live_field(story, "no_such_field"))
        self.assertIsNone(schema.live_field(None, "chronicle"))
        self.assertEqual(schema.live_field(story, "chronicle").name, "chronicle")

    def test_a_renamed_field_or_model_is_skipped(self):
        with connection.schema_editor(collect_sql=True) as editor:
            self.assertEqual(schema.add_missing_columns(editor, "game.Story", ("gone",)), set())
            self.assertEqual(schema.add_missing_columns(editor, "game.Gone", ("name",)), set())
            self.assertEqual(editor.collected_sql, [])

    def test_every_migration_runs_when_its_models_are_gone(self):
        with mock.patch.object(schema.apps, "get_model", side_effect=LookupError):
            for path in sorted(MIGRATIONS.glob("[0-9]*.py")):
                module = importlib.import_module(f"tg_schema.migrations.{path.stem}")
                operation = module.Migration.operations[0]
                with self.subTest(migration=path.stem):
                    with connection.schema_editor(collect_sql=True) as editor:
                        operation.code(None, editor)


class NoModelImportsTests(TestCase):
    def test_guard_covers_the_installed_project_apps(self):
        local_apps = local_app_import_roots()
        self.assertGreaterEqual(
            local_apps, {"accounts", "characters", "core", "game", "items", "locations", "widgets"}
        )
        self.assertTrue(local_apps.isdisjoint({"django", "daphne", "tg_schema"}))

    def test_migrations_import_no_app_models(self):
        local_apps = local_app_import_roots()
        for path in sorted(MIGRATIONS.glob("[0-9]*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            imported = {
                node.module.split(".")[0]
                for node in ast.walk(tree)
                if isinstance(node, ast.ImportFrom) and node.module
            } | {
                alias.name.split(".")[0]
                for node in ast.walk(tree)
                if isinstance(node, ast.Import)
                for alias in node.names
            }
            with self.subTest(migration=path.stem):
                self.assertFalse(imported & local_apps, "look models up with tg_schema.schema")
