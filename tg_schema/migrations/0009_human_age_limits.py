"""Ensure the named Human age checks match the current model.

On SQLite, rebuild a legacy table once after checking its other declarations
and indexes against the live model. A matching table needs no rebuild.
"""

import logging
from collections import Counter

from django.db import migrations
from django.db.models import CheckConstraint
from sqlparse.lexer import tokenize
from sqlparse.tokens import Comment, Name, String, Whitespace

from tg_schema.schema import live_field, live_model, table_columns, table_names

CHECKS = (
    ("age", "characters_human_reasonable_age"),
    ("apparent_age", "characters_human_reasonable_apparent_age"),
)
IDENTIFIER_QUOTES = {('"', '"'), ("`", "`"), ("[", "]")}
SQLITE_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")

logger = logging.getLogger(__name__)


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
    """Separate the named age checks from the rest of a CREATE TABLE statement."""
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
    # A dependent view or trigger can make SQLite reject the replacement rename.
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


def _ensure_sqlite_checks(model, schema_editor, checks):
    connection = schema_editor.connection
    table = model._meta.db_table
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT type, sql FROM sqlite_master WHERE tbl_name = %s AND sql IS NOT NULL",
            [table],
        )
        objects = cursor.fetchall()
    current_sql = next((sql for kind, sql in objects if kind == "table"), None)
    if current_sql is None:
        return

    # Compiling the model can queue DDL. Give that compiler its own queue.
    reference_editor = connection.schema_editor(collect_sql=True)
    reference_editor.deferred_sql = []
    reference_sql, params = reference_editor.table_sql(model)
    check_names = {check.name for check in checks}
    current_shape, current_checks = _sqlite_layout(current_sql, check_names)
    reference_shape, reference_checks = _sqlite_layout(reference_sql, check_names)
    if current_shape is None or reference_shape is None or reference_checks.keys() != check_names:
        logger.info("Skipping age check rebuild for unrecognized SQLite table %s", table)
        return
    outdated = [
        check for check in checks if current_checks.get(check.name) != reference_checks[check.name]
    ]
    if not outdated:
        return

    current_objects = {_sqlite_tokens(sql) for kind, sql in objects if kind != "table"}
    reference_indexes = {
        _sqlite_tokens(str(statement)) for statement in reference_editor._model_indexes_sql(model)
    }
    local_columns = {field.column for field in model._meta.local_concrete_fields}
    if (
        params
        or current_shape != reference_shape
        or table_columns(connection, table) != local_columns
        or current_objects != reference_indexes
    ):
        logger.info("Skipping age check rebuild for incompatible SQLite table %s", table)
        return
    if _has_sqlite_dependents(connection, table):
        logger.info("Skipping age check rebuild for SQLite table %s with dependent objects", table)
        return

    # SQLite's schema editor recreates all live checks in one table rebuild.
    schema_editor.add_constraint(model, outdated[0])


def ensure_age_checks(_apps, schema_editor):
    model = live_model("characters.Human")
    connection = schema_editor.connection
    if model is None or model._meta.db_table not in table_names(connection):
        return
    by_name = {
        check.name: check for check in model._meta.constraints if isinstance(check, CheckConstraint)
    }
    checks = [
        by_name[name] for field, name in CHECKS if name in by_name and live_field(model, field)
    ]
    if not checks:
        return
    if connection.vendor == "sqlite":
        _ensure_sqlite_checks(model, schema_editor, checks)
        return

    # Django's portable constraint metadata records names but omits CHECK expressions.
    with connection.cursor() as cursor:
        existing = connection.introspection.get_constraints(cursor, model._meta.db_table)
    for check in checks:
        if check.name in existing:
            schema_editor.remove_constraint(model, check)
        schema_editor.add_constraint(model, check)


class Migration(migrations.Migration):
    dependencies = [("tg_schema", "0008_unique_scene_read_status")]
    operations = [migrations.RunPython(ensure_age_checks, migrations.RunPython.noop)]
