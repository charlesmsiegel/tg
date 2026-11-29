"""One scene read status per user and scene.

Rows whose user or scene is gone are deleted (they now go with them: CASCADE).
Duplicate rows for a user and scene are merged into the oldest: read only if
every copy was, with the newest marker. Then a unique index on (user, scene) is
added unless the table already has a unique constraint on them (a fresh database
gets it from the model).

Self-contained SQL: the table and columns are named here, not taken from the live
model, so later model changes can't alter what this migration does.
"""

from functools import partial

from django.db import migrations

from tg_schema.schema import ensure_unique_index, format_identifier_sql, table_columns, table_names

TABLE = "game_userscenereadstatus"
INDEX = "unique_user_scene_read_status"
INDEX_COLUMNS = ("user_id", "scene_id")
COLUMNS = {"id", "read", "last_read_post_id", *INDEX_COLUMNS}


def make_scene_read_status_unique(_apps, schema_editor):
    connection = schema_editor.connection
    # A later release that renames the table or these columns owns them (see
    # tg_schema.schema): skip rather than fail every migrate.
    if TABLE not in table_names(connection) or not COLUMNS <= table_columns(connection, TABLE):
        return
    sql = partial(
        format_identifier_sql, connection, table=TABLE, read="read", marker="last_read_post_id"
    )
    with connection.cursor() as cursor:
        cursor.execute(sql("DELETE FROM {table} WHERE user_id IS NULL OR scene_id IS NULL"))
        cursor.execute(
            sql(
                "SELECT user_id, scene_id, MIN(id), MIN(CASE WHEN {read} THEN 1 ELSE 0 END),"
                " MAX({marker}) FROM {table} GROUP BY user_id, scene_id HAVING COUNT(*) > 1"
            )
        )
        update = sql("UPDATE {table} SET {read} = %s, {marker} = %s WHERE id = %s")
        delete = sql("DELETE FROM {table} WHERE user_id = %s AND scene_id = %s AND id <> %s")
        for user_id, scene_id, keep, all_read, newest in cursor.fetchall():
            cursor.execute(update, [bool(all_read), newest, keep])
            cursor.execute(delete, [user_id, scene_id, keep])
    ensure_unique_index(schema_editor, TABLE, INDEX, INDEX_COLUMNS)


class Migration(migrations.Migration):
    dependencies = [("tg_schema", "0007_assign_story_chronicles")]
    operations = [migrations.RunPython(make_scene_read_status_unique, migrations.RunPython.noop)]
