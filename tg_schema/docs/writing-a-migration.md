# Writing a tg_schema migration

This page is the short reference for adding a migration to `tg_schema`: the file and
naming conventions, which existing migration to copy for each kind of change, and the
review checklist. It is for developers changing a model. The full walkthrough, with
worked examples for a column, a backfill, a constraint, a new table and their tests, is
[changing the schema](../../docs/guides/changing-the-schema.md); the reasons behind the
rules are in [schema migrations](../../docs/architecture/schema-migrations.md).

## When you need one

| Change | Migration |
|--------|-----------|
| New field (column) on an existing model | Yes: add the column if missing |
| New `Meta.constraints` / `Meta.indexes` entry, or `unique=True` | Yes: clean the data, then create it if no equivalent exists |
| Rows that must be rewritten for the new code to work | Yes: a guarded data fix |
| New model (table) | Yes: create the table if missing |
| Rename of a field, column, model or `db_table` | Yes: rename on existing databases; earlier migrations then skip the old name |
| Methods, properties, `verbose_name`, `help_text`, choice labels | No |

Fresh and test databases build tables from the current models, so the migration exists
only for databases created by an older release.

## File conventions

- Path: `tg_schema/migrations/NNNN_<snake_case_name>.py`, the next number after the
  highest existing one.
- Run `python manage.py showmigrations tg_schema --plan` and use the current leaf's
  filename stem as the dependency. Replace `CURRENT_LEAF` in the example before
  saving the migration.
- One operation: `migrations.RunPython(<forward>, migrations.RunPython.noop)`.
- A module docstring that says what the migration adds and, for data changes, which rows
  it rewrites and the rule it applies.
- Imports: Django modules, `tg_schema.schema` and standard-library utilities.
  The [import guard](../tests/test_schema_helpers.py) discovers installed app
  packages at their checkout paths and rejects imports from them, excluding
  `tg_schema` itself.
- The forward function takes `(_apps, schema_editor)`. Use `_apps` for the unused
  historical registry. Do the work through `schema_editor` or its connection, and
  use `.using(schema_editor.connection.alias)` for querysets.

```python
"""Add Scene.summary to databases created before it existed."""

from django.db import migrations

from tg_schema.schema import add_missing_columns


def add_scene_summary(_apps, schema_editor):
    add_missing_columns(schema_editor, "game.Scene", ("summary",))


class Migration(migrations.Migration):
    dependencies = [("tg_schema", "CURRENT_LEAF")]
    operations = [migrations.RunPython(add_scene_summary, migrations.RunPython.noop)]
```

## What to copy

| Kind of change | Copy | Pattern |
|----------------|------|---------|
| New columns | [`0005`](../migrations/0005_story_chronicle.py), [`0006`](../migrations/0006_sheet_cover_facts.py) | `add_missing_columns(schema_editor, label, names)` |
| New column plus backfill | [`0004`](../migrations/0004_scene_rolls_and_read_marker.py) | Gate on the returned set for a backfill specific to the added-column path. For a required backfill on all hosts, filter to rows still needing it after checking the column exists. |
| Fix rows of existing columns | [`0003`](../migrations/0003_discipline_property_names.py), [`0007`](../migrations/0007_assign_story_chronicles.py) | `live_model`/`live_field`, return if `None`, filter to rows still in the old state |
| Unique index or constraint | [`0008`](../migrations/0008_unique_scene_read_status.py), [`0010`](../migrations/0010_unique_weekly_xp_request.py) | Check the table and columns, clean data according to the migration's rule, then call `ensure_unique_index(schema_editor, table, index, columns)` |
| New table | none yet | Guard with `table_names()`, then `schema_editor.create_model(live_model(label))`; see the guide |

Use `has_unique_index(connection, table, columns)` to check whether the backend
already reports a unique index or constraint on exactly those columns, in any
order. On SQLite, `PRAGMA index_list` supplies the partial-index flag omitted
by Django's constraint metadata. The helper excludes partial indexes because
they protect only a subset of rows. The creation helper performs the same
check and quotes the identifiers through the editor's connection.
Keep the guards and row cleanup in the migration. Its data rules determine which
rows survive, what they retain, and how existing invalid rows are repaired.

`live_model()` and `live_field()` log missing objects under `tg_schema`.
`add_missing_columns()` logs a missing table for a live model. An already-present
column stays quiet.

### Recipes for legacy columns and constraints

- To **rename a column** in an unshipped migration, freeze the two names and inspect the table.
  Require the old column, an absent destination, and a live model still declaring
  the destination before running the quoted rename.
- To **drop a column** in an unshipped migration, guard on the old column's presence and its absence
  from the live model. Resolve dependent schema explicitly before the drop.
  Check that a backend-specific table rebuild retains the needed schema and data.
- To **replace a constraint**, inspect definitions or use distinct names. Skip
  when the new rule is present and the old rule is absent. If both exist, remove
  the old rule. If the new rule is missing, remove an old rule
  that blocks the repair before editing rows. Repair violating data, remove
  any remaining old rule, and install the replacement. Keep the change atomic
  where the backend supports it. [`0009`](../migrations/0009_human_age_limits.py)
  compares the stored and generated named definitions on SQLite. Before
  rebuilding, it checks exact column names, the remaining table schema and
  indexes, and dependent views or triggers. Other backends retain the name-based
  schema-editor fallback and can emit DDL on repeat runs.

See [Changing the schema](../../docs/guides/changing-the-schema.md#rename-or-drop-a-column)
for the verification cases.

## Tests

Add `tg_schema/tests/test_<name without the number>.py` using `TransactionTestCase`, and
load the migration with
`importlib.import_module("tg_schema.migrations.NNNN_<name>")` (the module name starts
with a digit). Tests may import models. Cover, as they apply:

- the column is added when missing (remove it with `schema_editor.remove_field`, run the
  forward function with `None` as `_apps`, restore it with `addCleanup`);
- no SQL is issued when the column exists (`connection.schema_editor(collect_sql=True)`
  and `collected_sql == []`);
- a backfill or data fix changes exactly the intended rows, and a rerun changes nothing;
- a renamed or missing column or model makes the migration skip.

The [SQLite fixture helpers](../tests/legacy_sqlite.py) use `sqlite_master` to
rebuild and restore the legacy table shape with
`rebuild_without_unique_constraint()` and insert fixture rows with
`insert_row(table, **values)`. The tests that rely on this harness run only on
SQLite. Separate tests exercise the index helpers' introspection and identifier
quoting. Verify historical cleanup SQL on any additional backend you deploy to.

The generic tests in [`tests/test_schema_helpers.py`](../tests/test_schema_helpers.py)
pick up the new file automatically. Each migration must have one `RunPython`
operation with a no-op reverse and import no local app models. Its forward
function must skip work when model and table lookups find nothing. The guard
checks zero cursor queries and an empty `schema_editor.collected_sql`.

```bash
python manage.py test tg_schema
```

## Checklist

- [ ] The model change gives new columns `null=True` or a default, and declares
      constraints and indexes in `Meta`.
- [ ] Next number, linear dependency, one `RunPython`, `RunPython.noop` reverse.
- [ ] No imports from local apps; models and fields looked up with `live_model` and
      `live_field`, or raw SQL on constant identifiers quoted with `format_identifier_sql()`.
- [ ] Raw SQL binds row values through the cursor's parameter list.
- [ ] Returns early when anything it needs is gone; never raises for a missing model,
      field, table or column.
- [ ] A second run changes nothing. An ambiguous positional chargen remap must
  run only through Django's recorded migration plan. See
  [Maintenance](../../docs/operations/maintenance.md#releasing-a-schema-change).
- [ ] Docstring explains the change and any data rule.
- [ ] A comment on the model points to the migration when the model relies on it.
- [ ] Tests in `tg_schema/tests/`.

## See also

- [Changing the schema](../../docs/guides/changing-the-schema.md)
- [Schema migrations](../../docs/architecture/schema-migrations.md)
- [Migrations](migrations.md)
- [`tg_schema/schema.py`](../schema.py)
