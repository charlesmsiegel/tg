"""Link legacy Vampire Discipline reference rows to character trait fields."""

from django.db import migrations
from django.utils.text import slugify

from tg_schema.schema import live_field, live_model, table_columns, table_names

DISCIPLINE_FIELDS = (
    "celerity",
    "fortitude",
    "potence",
    "auspex",
    "dominate",
    "dementation",
    "presence",
    "animalism",
    "protean",
    "obfuscate",
    "chimerstry",
    "necromancy",
    "obtenebration",
    "quietus",
    "serpentis",
    "thaumaturgy",
    "vicissitude",
    "daimoinon",
    "melpominee",
    "mytherceria",
    "obeah",
    "temporis",
    "thanatosis",
    "valeren",
    "visceratika",
)


def backfill_discipline_property_names(_apps, schema_editor):
    # Looked up when it runs, so a later rename can't break it (see tg_schema.schema).
    discipline = live_model("characters.Discipline")
    name_field = live_field(discipline, "name")
    property_field = live_field(discipline, "property_name")
    if name_field is None or property_field is None:
        return

    connection = schema_editor.connection
    required_columns = {}
    for field in (
        discipline._meta.pk,
        name_field,
        property_field,
        property_field.model._meta.pk,
    ):
        required_columns.setdefault(field.model._meta.db_table, set()).add(field.column)
    tables = table_names(connection)
    if any(
        table not in tables or not columns <= table_columns(connection, table)
        for table, columns in required_columns.items()
    ):
        return

    blanks = discipline._base_manager.using(connection.alias).filter(property_name="")
    properties = property_field.model._base_manager.using(connection.alias)
    for pk, name in blanks.values_list("pk", "name"):
        field_name = slugify(name).replace("-", "_")
        if field_name in DISCIPLINE_FIELDS:
            # Keep the blank guard in the UPDATE against the property field's own table.
            properties.filter(pk=pk, property_name="").update(property_name=field_name)


class Migration(migrations.Migration):
    dependencies = [("tg_schema", "0002_chantry_rating_linked_object")]
    operations = [
        migrations.RunPython(backfill_discipline_property_names, migrations.RunPython.noop)
    ]
