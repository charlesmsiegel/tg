"""tg_schema 0001 adds the scene visibility column to legacy databases."""

import importlib
from unittest.mock import patch

from django.db import connection
from django.test import TransactionTestCase

from game.models import Scene
from tg_schema.schema import table_columns

migration = importlib.import_module("tg_schema.migrations.0001_scene_visibility")
TABLE = Scene._meta.db_table
FIELD = Scene._meta.get_field("visibility")


class SceneVisibilityMigrationTests(TransactionTestCase):
    def restore_column(self):
        if FIELD.column not in table_columns(connection, TABLE):
            with connection.schema_editor() as editor:
                editor.add_field(Scene, FIELD)

    def test_adds_visibility_with_the_default_for_existing_scenes(self):
        scene = Scene.objects.create(name="Legacy scene", visibility=Scene.Visibility.PUBLIC)
        self.addCleanup(self.restore_column)
        with connection.schema_editor() as editor:
            editor.remove_field(Scene, FIELD)
        self.assertNotIn(FIELD.column, table_columns(connection, TABLE))

        with connection.schema_editor() as editor:
            migration.add_scene_visibility(None, editor)

        self.assertIn(FIELD.column, table_columns(connection, TABLE))
        scene.refresh_from_db()
        self.assertEqual(scene.visibility, Scene.Visibility.CHRONICLE)

    def test_existing_visibility_emits_no_ddl(self):
        self.assertIn(FIELD.column, table_columns(connection, TABLE))
        with connection.schema_editor(collect_sql=True) as editor:
            migration.add_scene_visibility(None, editor)
            self.assertEqual(editor.collected_sql, [])

    def test_missing_scene_model_is_skipped(self):
        with (
            patch("tg_schema.schema.live_model", return_value=None),
            connection.schema_editor(collect_sql=True) as editor,
        ):
            migration.add_scene_visibility(None, editor)
            self.assertEqual(editor.collected_sql, [])
