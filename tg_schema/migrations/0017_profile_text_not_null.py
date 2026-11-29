"""Make Profile safety text non-null, replacing only SQL NULLs with empty strings."""

import logging
from copy import copy

from django.db import migrations

from tg_schema.schema import (
    format_identifier_sql,
    live_field,
    live_model,
    sqlite_can_rebuild_nullable_text_columns,
    table_names,
)

MODEL = "accounts.Profile"
TABLE = "accounts_profile"
COLUMNS = ("lines", "veils")
EMPTY_TEXT = ""

logger = logging.getLogger(__name__)


def _live_text_fields(model):
    fields = tuple(live_field(model, name) for name in COLUMNS)
    if any(
        field is None
        or field not in model._meta.local_concrete_fields
        or field.column != name
        or field.get_internal_type() != "TextField"
        or field.null
        or field.default != EMPTY_TEXT
        or field.has_db_default()
        for name, field in zip(COLUMNS, fields, strict=True)
    ):
        return ()
    return fields


def _nullable_columns(connection):
    with connection.cursor() as cursor:
        description = connection.introspection.get_table_description(cursor, TABLE)
    columns = {column.name: column for column in description}
    if not set(COLUMNS) <= columns.keys():
        return ()
    if connection.vendor == "postgresql":
        try:
            field_types = {
                connection.introspection.get_field_type(columns[name].type_code, columns[name])
                for name in COLUMNS
            }
        except KeyError:
            return ()
        if field_types != {"TextField"}:
            return ()
    return tuple(name for name in COLUMNS if columns[name].null_ok)


def _rebuild_sqlite(schema_editor, model, fields, nullable):
    if not sqlite_can_rebuild_nullable_text_columns(schema_editor, model, nullable):
        logger.info("Skipping NOT NULL rebuild for incompatible SQLite table %s", TABLE)
        return

    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SELECT seq FROM sqlite_sequence WHERE name = %s", [TABLE])
        old_sequence = cursor.fetchone()

    alter_fields = []
    for field in fields:
        if field.column in nullable:
            old_field = copy(field)
            old_field.null = True
            alter_fields.append((old_field, field))

    # Django coalesces the nullable fields during its single INSERT SELECT.
    schema_editor._remake_table(model, alter_fields=alter_fields)

    if old_sequence is not None:
        (high_water,) = old_sequence
        schema_editor.execute(
            "UPDATE sqlite_sequence SET seq = %s WHERE name = %s AND seq < %s",
            (high_water, TABLE, high_water),
        )
        schema_editor.execute(
            "INSERT INTO sqlite_sequence (name, seq) SELECT %s, %s "
            "WHERE NOT EXISTS (SELECT 1 FROM sqlite_sequence WHERE name = %s)",
            (TABLE, high_water, TABLE),
        )


def _tighten_postgresql(schema_editor):
    connection = schema_editor.connection
    # Prevent writes of new NULLs between backfill and constraint enforcement.
    schema_editor.execute(
        format_identifier_sql(
            connection, "LOCK TABLE {table} IN ACCESS EXCLUSIVE MODE", table=TABLE
        )
    )
    for column in _nullable_columns(connection):
        schema_editor.execute(
            format_identifier_sql(
                connection,
                "UPDATE {table} SET {column} = %s WHERE {column} IS NULL",
                table=TABLE,
                column=column,
            ),
            (EMPTY_TEXT,),
        )
        schema_editor.execute(
            format_identifier_sql(
                connection,
                "ALTER TABLE {table} ALTER COLUMN {column} SET NOT NULL",
                table=TABLE,
                column=column,
            )
        )


def enforce_profile_text_not_null(_apps, schema_editor):
    connection = schema_editor.connection
    if connection.vendor not in {"sqlite", "postgresql"}:
        return
    model = live_model(MODEL)
    if model is None or model._meta.db_table != TABLE:
        return
    fields = _live_text_fields(model)
    if not fields or TABLE not in table_names(connection):
        return
    nullable = _nullable_columns(connection)
    if not nullable:
        return

    if connection.vendor == "sqlite":
        _rebuild_sqlite(schema_editor, model, fields, nullable)
    else:
        _tighten_postgresql(schema_editor)


class Migration(migrations.Migration):
    dependencies = [("tg_schema", "0016_chantry_background_rating_checks")]
    operations = [migrations.RunPython(enforce_profile_text_not_null, migrations.RunPython.noop)]
