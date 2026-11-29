"""Enforce Chantry rating bounds and one linked object on existing databases.

Clamp out-of-range ratings. For a rating with both links, keep the location
link: it is the one the application reads first. Reversing keeps the repaired
data and the stricter checks.
"""

import logging

from django.db import migrations, models

from tg_schema.schema import (
    format_identifier_sql,
    live_field,
    live_model,
    sqlite_check_for_rebuild,
    table_columns,
    table_names,
)

MODEL = "locations.ChantryBackgroundRating"
TABLE = "locations_chantrybackgroundrating"
COLUMNS = {
    "rating": "rating",
    "linked_location": "linked_location_id",
    "linked_character": "linked_character_id",
}
MAX_RATING = 5
LEGACY_RANGE = models.CheckConstraint(
    name="locations_chantrybackgroundrating_rating_range",
    condition=models.Q(rating__gte=0, rating__lte=10),
)
CHECKS = (
    models.CheckConstraint(
        name="locations_chantrybackgroundrating_rating_0_to_5",
        condition=models.Q(rating__gte=0, rating__lte=MAX_RATING),
    ),
    models.CheckConstraint(
        name="locations_chantrybackgroundrating_one_link",
        condition=models.Q(linked_location__isnull=True) | models.Q(linked_character__isnull=True),
    ),
)

logger = logging.getLogger(__name__)


def _migration_model(connection):
    model = live_model(MODEL)
    if model is None or model._meta.db_table != TABLE:
        return None
    for name, column in COLUMNS.items():
        field = live_field(model, name)
        if field is None or field.column != column:
            return None

    live_checks = {
        check.name: check.condition
        for check in model._meta.constraints
        if isinstance(check, models.CheckConstraint)
    }
    if any(live_checks.get(check.name) != check.condition for check in CHECKS):
        return None
    if TABLE not in table_names(connection):
        return None
    return model


def _repair_rows(schema_editor, columns):
    connection = schema_editor.connection
    if COLUMNS["rating"] in columns:
        schema_editor.execute(
            format_identifier_sql(
                connection,
                "UPDATE {table} SET {rating} = CASE WHEN {rating} < %s THEN %s ELSE %s END "
                "WHERE {rating} < %s OR {rating} > %s",
                table=TABLE,
                rating=COLUMNS["rating"],
            ),
            (0, 0, MAX_RATING, 0, MAX_RATING),
        )
    if {COLUMNS["linked_location"], COLUMNS["linked_character"]} <= columns:
        schema_editor.execute(
            format_identifier_sql(
                connection,
                "UPDATE {table} SET {character} = NULL "
                "WHERE {location} IS NOT NULL AND {character} IS NOT NULL",
                table=TABLE,
                location=COLUMNS["linked_location"],
                character=COLUMNS["linked_character"],
            ),
            params=None,
        )


def repair_chantry_background_ratings(schema_editor):
    """Repair data before a host-generated migration installs the checks."""
    connection = schema_editor.connection
    if _migration_model(connection) is not None:
        _repair_rows(schema_editor, table_columns(connection, TABLE))


def _matches_postgresql_legacy_range(cursor):
    cursor.execute(
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
        "WHERE conrelid = %s::regclass AND conname = %s AND contype = 'c'",
        [TABLE, LEGACY_RANGE.name],
    )
    row = cursor.fetchone()
    if row is None:
        return False
    # Match this simple conjunction across the catalog's formatting choices.
    definition = row[0].replace('"rating"', "rating").replace("(", "").replace(")", "")
    return "".join(definition.split()) == "CHECKrating>=0ANDrating<=10"


def ensure_chantry_background_rating_checks(_apps, schema_editor):
    connection = schema_editor.connection
    model = _migration_model(connection)
    if model is None:
        return
    columns = table_columns(connection, TABLE)
    if not set(COLUMNS.values()) <= columns:
        logger.info("Skipping Chantry rating checks for incomplete table %s", TABLE)
        return

    if connection.vendor == "sqlite":
        outdated = sqlite_check_for_rebuild(
            schema_editor, model, CHECKS, legacy_checks=(LEGACY_RANGE,)
        )
        if outdated is not None:
            _repair_rows(schema_editor, columns)
            schema_editor.add_constraint(model, outdated)
        return

    if connection.vendor != "postgresql":
        return
    known_names = {LEGACY_RANGE.name, *(check.name for check in CHECKS)}
    with connection.cursor() as cursor:
        existing = connection.introspection.get_constraints(cursor, TABLE)
        if any(name in existing and not existing[name]["check"] for name in known_names):
            logger.info("Skipping Chantry rating checks for incompatible constraints on %s", TABLE)
            return
        if LEGACY_RANGE.name in existing and not _matches_postgresql_legacy_range(cursor):
            logger.info(
                "Skipping Chantry rating checks for an unrecognized legacy check on %s", TABLE
            )
            return
    missing = [check for check in CHECKS if check.name not in existing]
    if missing:
        _repair_rows(schema_editor, columns)
        # Clear deferred foreign-key events from the repairs before touching the table DDL.
        schema_editor.execute("SET CONSTRAINTS ALL IMMEDIATE", params=None)
    if LEGACY_RANGE.name in existing:
        schema_editor.remove_constraint(model, LEGACY_RANGE)
    for check in missing:
        schema_editor.add_constraint(model, check)


class Migration(migrations.Migration):
    dependencies = [("tg_schema", "0015_ritual_lore_keys")]
    operations = [
        migrations.RunPython(ensure_chantry_background_rating_checks, migrations.RunPython.noop)
    ]
