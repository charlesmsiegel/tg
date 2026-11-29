"""tg_schema 0008 merges duplicate scene read statuses and makes (user, scene) unique."""

import importlib
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.test import TransactionTestCase

from characters.models.core.human import Human
from game.models import Chronicle, Post, Scene, UserSceneReadStatus
from tg_schema.schema import has_unique_index
from tg_schema.tests.legacy_sqlite import (
    insert_row,
    rebuild_without_unique_constraint,
    sqlite_rebuild_only,
)

migration = importlib.import_module("tg_schema.migrations.0008_unique_scene_read_status")
CONSTRAINT_SQL = ', CONSTRAINT "unique_user_scene_read_status" UNIQUE ("user_id", "scene_id")'


class UniqueSceneReadStatusMigrationTests(TransactionTestCase):
    def setUp(self):
        users = get_user_model().objects
        self.ada, self.bo = users.create_user("ada"), users.create_user("bo")
        chronicle = Chronicle.objects.create(name="Ashes")
        self.scene = Scene.objects.create(name="Harbour", chronicle=chronicle)
        self.other_scene = Scene.objects.create(name="Tower", chronicle=chronicle)
        speaker = Human.objects.create(name="Speaker", chronicle=chronicle)
        self.first, self.second = (
            Post.objects.create(scene=self.scene, character=speaker, message=text)
            for text in ("First", "Second")
        )

    def legacy_table(self):
        rebuild_without_unique_constraint(
            self, table=migration.TABLE, index=migration.INDEX, constraint_sql=CONSTRAINT_SQL
        )
        # Clear fixture rows before restoring uniqueness, even if the migration failed.
        self.addCleanup(UserSceneReadStatus.objects.all().delete)
        self.assertFalse(has_unique_index(connection, migration.TABLE, migration.INDEX_COLUMNS))

    def insert(self, user, scene, read, marker=None):
        return insert_row(
            migration.TABLE,
            user_id=user and user.pk,
            scene_id=scene and scene.pk,
            read=read,
            last_read_post_id=marker and marker.pk,
        )

    def run_migration(self):
        with connection.schema_editor() as editor:
            migration.make_scene_read_status_unique(None, editor)

    @sqlite_rebuild_only
    def test_duplicates_merge_into_one_row_then_the_pair_is_unique(self):
        self.legacy_table()
        self.insert(self.ada, self.scene, True, self.second)
        self.insert(self.ada, self.scene, False, self.first)
        self.insert(self.ada, self.scene, True, None)
        self.insert(self.bo, self.scene, True, self.first)
        self.insert(self.ada, self.other_scene, False, None)

        self.run_migration()

        ada = UserSceneReadStatus.objects.get(user=self.ada, scene=self.scene)
        self.assertEqual((ada.read, ada.last_read_post), (False, self.second))
        self.assertEqual(UserSceneReadStatus.objects.count(), 3)
        self.assertTrue(has_unique_index(connection, migration.TABLE, migration.INDEX_COLUMNS))
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.insert(self.ada, self.scene, True)

    @sqlite_rebuild_only
    def test_rows_without_a_user_or_scene_are_deleted(self):
        self.legacy_table()
        self.insert(None, self.scene, False)
        self.insert(self.ada, None, False)
        self.insert(self.bo, self.scene, True)
        self.run_migration()
        self.assertEqual(
            list(UserSceneReadStatus.objects.values_list("user", "scene")),
            [(self.bo.pk, self.scene.pk)],
        )

    @sqlite_rebuild_only
    def test_cleanup_restores_the_constraint_with_unmerged_duplicates(self):
        self.legacy_table()
        self.insert(self.ada, self.scene, True)
        self.insert(self.ada, self.scene, False)

        self.assertTrue(self.doCleanups())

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
                if spec["unique"] and sorted(spec["columns"]) == ["scene_id", "user_id"]
            ),
            1,
        )

    def test_a_renamed_marker_column_is_skipped(self):
        with mock.patch.object(migration, "COLUMNS", migration.COLUMNS | {"renamed_id"}):
            UserSceneReadStatus.objects.create(user=self.ada, scene=None)
            self.run_migration()
        self.assertTrue(UserSceneReadStatus.objects.filter(scene=None).exists())

    def test_rows_go_with_their_user_and_scene(self):
        UserSceneReadStatus.objects.create(user=self.ada, scene=self.scene)
        UserSceneReadStatus.objects.create(user=self.bo, scene=self.other_scene)
        self.ada.delete()
        self.other_scene.delete()
        self.assertFalse(UserSceneReadStatus.objects.exists())
