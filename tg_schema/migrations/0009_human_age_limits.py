"""Ensure the named Human age checks match the current model.

On SQLite, rebuild a legacy table once after checking its other declarations
and indexes against the live model. A matching table needs no rebuild.
"""

from django.db import migrations
from django.db.models import CheckConstraint

from tg_schema.schema import live_field, live_model, sqlite_check_for_rebuild, table_names

CHECKS = (
    ("age", "characters_human_reasonable_age"),
    ("apparent_age", "characters_human_reasonable_apparent_age"),
)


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
        outdated = sqlite_check_for_rebuild(schema_editor, model, checks)
        if outdated is not None:
            schema_editor.add_constraint(model, outdated)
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
