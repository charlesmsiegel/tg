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
from sqlparse.lexer import tokenize
from sqlparse.tokens import Comment, Name, String, Whitespace

logger = logging.getLogger(__name__)
IDENTIFIER_QUOTES = {('"', '"'), ("`", "`"), ("[", "]")}
SQLITE_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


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


def _sqlite_tokens(sql):
    # Keep string values and grouping intact while normalizing SQL spelling.
    tokens = []
    for kind, value in tokenize(sql):
        if kind in Whitespace or kind in Comment or value == ";":
            continue
        if kind in String.Single:
            tokens.append(value)
            continue
        if (value[:1], value[-1:]) in IDENTIFIER_QUOTES:
            identifier = value[1:-1]
            # Quoted keywords and numbers can be string values in SQLite.
            value = (
                identifier
                if list(tokenize(identifier)) == [(Name, identifier)]
                else f'"{identifier}"'
            )
        tokens.append(value.translate(SQLITE_LOWER))
    return tuple(tokens)


def _sqlite_layout(sql, check_names):
    """Separate selected named checks from the other table declarations."""
    tokens = _sqlite_tokens(sql)
    if "(" not in tokens:
        return None, {}
    opening = tokens.index("(")
    start = opening + 1
    depth = 1
    checks = {}
    declarations = []
    for position in range(start, len(tokens)):
        token = tokens[position]
        if token == "(":
            depth += 1
        elif token == ")":
            depth -= 1
        if depth == 0 or (depth == 1 and token == ","):
            declaration = tokens[start:position]
            if (
                declaration[:1] == ("constraint",)
                and declaration[2:3] == ("check",)
                and declaration[1] in check_names
            ):
                checks.setdefault(declaration[1], []).append(declaration)
            else:
                declarations.append(declaration)
            start = position + 1
        if depth == 0:
            return (tokens[:opening], Counter(declarations), tokens[position + 1 :]), checks
    return None, {}


def _has_sqlite_dependents(connection, table):
    table = table.translate(SQLITE_LOWER)
    references = {table, f"'{table}'", f'"{table}"'}
    with connection.cursor() as cursor:
        cursor.execute("SELECT sql FROM sqlite_master WHERE type IN ('view', 'trigger')")
        definitions = cursor.fetchall()
    return any(
        references.intersection(token.translate(SQLITE_LOWER) for token in _sqlite_tokens(sql))
        for (sql,) in definitions
        if sql
    )


def _sqlite_table_objects(connection, table):
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT type, sql FROM sqlite_master WHERE tbl_name = %s AND sql IS NOT NULL",
            [table],
        )
        objects = cursor.fetchall()
    table_sql = next((sql for kind, sql in objects if kind == "table"), None)
    return table_sql, objects


def _sqlite_reference_editor(connection):
    # Compiling the model can queue DDL. Give that compiler its own queue.
    editor = connection.schema_editor(collect_sql=True)
    editor.deferred_sql = []
    return editor


def _sqlite_rebuild_objects_match(reference_editor, model, objects):
    connection = reference_editor.connection
    local_columns = {field.column for field in model._meta.local_concrete_fields}
    current_objects = {_sqlite_tokens(sql) for kind, sql in objects if kind != "table"}
    reference_indexes = {
        _sqlite_tokens(str(statement)) for statement in reference_editor._model_indexes_sql(model)
    }
    return (
        table_columns(connection, model._meta.db_table) == local_columns
        and current_objects == reference_indexes
    )


def sqlite_can_rebuild_nullable_text_columns(schema_editor, model, columns):
    """Check that making plain SQLite text columns non-null will preserve the layout."""
    connection = schema_editor.connection
    table = model._meta.db_table
    current_sql, objects = _sqlite_table_objects(connection, table)
    if current_sql is None:
        return False

    reference_editor = _sqlite_reference_editor(connection)
    reference_sql, params = reference_editor.table_sql(model)
    current_shape, _ = _sqlite_layout(current_sql, ())
    reference_shape, _ = _sqlite_layout(reference_sql, ())
    if params or current_shape is None or reference_shape is None:
        return False

    prefix, declarations, suffix = reference_shape
    expected = declarations.copy()
    for column in columns:
        text_column = f"{schema_editor.quote_name(column)} text"
        if expected.pop(_sqlite_tokens(f"{text_column} NOT NULL"), 0) != 1:
            return False
        explicit_null = _sqlite_tokens(f"{text_column} NULL")
        legacy = explicit_null if current_shape[1][explicit_null] else _sqlite_tokens(text_column)
        expected[legacy] += 1

    return (
        current_shape == (prefix, expected, suffix)
        and _sqlite_rebuild_objects_match(reference_editor, model, objects)
        and not _has_sqlite_dependents(connection, table)
    )


def sqlite_check_for_rebuild(schema_editor, model, checks, *, legacy_checks=()):
    """Return a check to install when a SQLite rebuild is needed and safe."""
    connection = schema_editor.connection
    table = model._meta.db_table
    current_sql, objects = _sqlite_table_objects(connection, table)
    if current_sql is None:
        return None

    reference_editor = _sqlite_reference_editor(connection)
    reference_sql, params = reference_editor.table_sql(model)
    check_names = {check.name for check in checks}
    legacy_definitions = {
        check.name: _sqlite_tokens(str(check.constraint_sql(model, reference_editor)))
        for check in legacy_checks
    }
    current_shape, current_checks = _sqlite_layout(
        current_sql, check_names | legacy_definitions.keys()
    )
    reference_shape, reference_checks = _sqlite_layout(reference_sql, check_names)
    if current_shape is None or reference_shape is None or reference_checks.keys() != check_names:
        logger.info("Skipping check rebuild for unrecognized SQLite table %s", table)
        return None
    if any(
        declaration != expected
        for name, expected in legacy_definitions.items()
        for declaration in current_checks.get(name, ())
    ):
        logger.info("Skipping check rebuild for an unrecognized legacy check on %s", table)
        return None

    outdated = next(
        (
            check
            for check in checks
            if current_checks.get(check.name) != reference_checks[check.name]
        ),
        None,
    )
    if outdated is None:
        if not current_checks.keys() & legacy_definitions.keys():
            return None
        outdated = checks[0]

    if (
        params
        or current_shape != reference_shape
        or not _sqlite_rebuild_objects_match(reference_editor, model, objects)
    ):
        logger.info("Skipping check rebuild for incompatible SQLite table %s", table)
        return None
    if _has_sqlite_dependents(connection, table):
        # An attached view or trigger can prevent the replacement table rename.
        logger.info("Skipping check rebuild for SQLite table %s with dependent objects", table)
        return None
    return outdated
