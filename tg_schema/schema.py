"""Helpers for tg_schema migrations: guarded patches for legacy databases.

Local apps (game, characters, locations...) have no migration history: a fresh
database gets their tables from the current models, and these migrations bring an
older database up to date, each change exactly once. They look models and fields
up by name when they run, never at import: a model or field that a later release
renames or removes is skipped (that release's migration owns it), so an old
migration can't crash every ``migrate`` after such a change.
"""

import logging
from collections import Counter

from django.apps import apps
from django.core.exceptions import FieldDoesNotExist

logger = logging.getLogger(__name__)


def live_model(label):
    """The model ``app_label.ModelName`` as the code defines it now, or None."""
    try:
        return apps.get_model(label)
    except LookupError:
        logger.info("Skipping schema lookup for unavailable model %s", label)
        return None


def live_field(model, name):
    """``model``'s field ``name`` as the code defines it now, or None."""
    if model is None:
        return None
    try:
        return model._meta.get_field(name)
    except FieldDoesNotExist:
        logger.info("Skipping schema lookup for unavailable field %s.%s", model._meta.label, name)
        return None


def table_names(connection):
    with connection.cursor() as cursor:
        return set(connection.introspection.table_names(cursor))


def table_columns(connection, table):
    with connection.cursor() as cursor:
        return {
            column.name for column in connection.introspection.get_table_description(cursor, table)
        }


def format_identifier_sql(connection, template, /, **identifiers):
    """Format a fixed SQL template with trusted, code-defined identifiers.

    The caller passes row values separately to execute as bound parameters.
    """
    return template.format(
        **{slot: connection.ops.quote_name(name) for slot, name in identifiers.items()}
    )


def has_unique_index(connection, table, columns):
    """Whether the table has a unique constraint or index on these columns."""
    expected = Counter(columns)
    with connection.cursor() as cursor:
        constraints = connection.introspection.get_constraints(cursor, table)
        matching = {
            name
            for name, spec in constraints.items()
            if spec["unique"] and Counter(spec["columns"]) == expected
        }
        if matching and connection.vendor == "sqlite":
            # Django's SQLite introspection omits the predicate on a partial index.
            cursor.execute(
                format_identifier_sql(connection, "PRAGMA index_list({table})", table=table)
            )
            matching.difference_update(
                name for _, name, _, _, partial in cursor.fetchall() if partial
            )
    return bool(matching)


def ensure_unique_index(schema_editor, table, index, columns):
    """Create an index on an existing table if those columns are not already unique."""
    connection = schema_editor.connection
    columns = tuple(columns)
    if has_unique_index(connection, table, columns):
        return False

    column_slots = {f"column_{number}": column for number, column in enumerate(columns)}
    placeholders = ", ".join("{" + slot + "}" for slot in column_slots)
    statement = format_identifier_sql(
        connection,
        "CREATE UNIQUE INDEX {index} ON {table} (" + placeholders + ")",
        index=index,
        table=table,
        **column_slots,
    )
    schema_editor.execute(statement, params=None)
    return True


def add_missing_columns(schema_editor, label, names):
    """Add each field in ``names`` of model ``label`` whose column the table lacks.

    Test and fresh databases already have the columns (their tables come from the
    current models); older ones get the DDL exactly once. Returns the names added.
    """
    model = live_model(label)
    if model is None:
        return set()
    table = model._meta.db_table
    connection = schema_editor.connection
    if table not in table_names(connection):
        logger.info(
            "Skipping column additions for %s because table %s is unavailable", label, table
        )
        return set()
    columns = table_columns(connection, table)
    added = set()
    for name in names:
        field = live_field(model, name)
        if field is not None and field.column not in columns:
            schema_editor.add_field(model, field)
            added.add(name)
    return added
