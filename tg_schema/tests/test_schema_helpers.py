"""tg_schema migrations survive later renames: models and fields are looked up when
they run, never imported, and a missing one is skipped."""

import ast
import importlib
import inspect
from pathlib import Path
from unittest import mock

from django.apps import apps
from django.conf import settings
from django.db import connection, migrations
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


class UniqueIndexTests(TransactionTestCase):
    def test_creates_missing_index_with_quoted_column_names(self):
        table = "tg_schema_index_probe"
        index = "tg_schema_index_probe_pair"
        columns = ("select", "value")
        with connection.cursor() as cursor:
            cursor.execute(
                schema.format_identifier_sql(
                    connection,
                    "CREATE TABLE {table} ({reserved} integer, {value} integer)",
                    table=table,
                    reserved="select",
                    value="value",
                )
            )
        self.addCleanup(self.drop_probe_table, table)

        with connection.schema_editor(collect_sql=True) as editor:
            self.assertTrue(schema.ensure_unique_index(editor, table, index, columns))
            self.assertEqual(len(editor.collected_sql), 1)
        self.assertFalse(schema.has_unique_index(connection, table, columns))
        with connection.schema_editor() as editor:
            self.assertTrue(schema.ensure_unique_index(editor, table, index, iter(columns)))
        self.assertTrue(schema.has_unique_index(connection, table, columns))

    def drop_probe_table(self, table):
        with connection.cursor() as cursor:
            cursor.execute(
                schema.format_identifier_sql(connection, "DROP TABLE {table}", table=table)
            )

    def test_existing_constraint_with_reordered_columns_emits_no_sql(self):
        table = "game_userscenereadstatus"
        with connection.schema_editor(collect_sql=True) as editor:
            self.assertFalse(
                schema.ensure_unique_index(
                    editor, table, "duplicate_constraint", ("scene_id", "user_id")
                )
            )
            self.assertEqual(editor.collected_sql, [])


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

    def test_missing_model_field_and_table_are_named_in_skip_logs(self):
        story = schema.live_model("game.Story")
        with self.assertLogs("tg_schema", level="INFO") as captured:
            self.assertIsNone(schema.live_model("game.Scenes"))
            self.assertIsNone(schema.live_field(story, "obsolete_field"))
            with (
                connection.schema_editor(collect_sql=True) as editor,
                mock.patch.object(schema, "table_names", return_value=set()),
            ):
                self.assertEqual(schema.add_missing_columns(editor, "game.Story", ("name",)), set())

        self.assertEqual(
            [record.getMessage() for record in captured.records],
            [
                "Skipping schema lookup for unavailable model game.Scenes",
                "Skipping schema lookup for unavailable field game.Story.obsolete_field",
                "Skipping column additions for game.Story because table game_story is unavailable",
            ],
        )

    def test_guarded_migrations_emit_no_sql_when_models_and_tables_are_missing(self):
        with (
            mock.patch.object(schema.apps, "get_model", side_effect=LookupError),
            mock.patch.object(connection.introspection, "table_names", return_value=[]),
        ):
            for path in sorted(MIGRATIONS.glob("[0-9]*.py")):
                module = importlib.import_module(f"tg_schema.migrations.{path.stem}")
                with self.subTest(migration=path.stem):
                    self.assertEqual(len(module.Migration.operations), 1)
                    (operation,) = module.Migration.operations
                    self.assertIsInstance(operation, migrations.RunPython)
                    self.assertIs(operation.reverse_code, migrations.RunPython.noop)
                    first_parameter = next(iter(inspect.signature(operation.code).parameters))
                    self.assertEqual(first_parameter, "_apps")
                    with connection.schema_editor(collect_sql=True) as editor:
                        with self.assertNumQueries(0):
                            operation.code(None, editor)
                        self.assertEqual(editor.collected_sql, [])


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
