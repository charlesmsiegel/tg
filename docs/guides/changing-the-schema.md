# Changing the schema

This guide is the procedure for adding or changing a model field, constraint, index or table,
or rewriting stored data, so that the change reaches fresh databases, test databases and
databases that already exist. It is for anyone editing a model in `accounts`, `characters`,
`core`, `game`, `items` or `locations`. The concepts behind it (why local apps have
no committed migrations, how `update.sh` and the test runner build tables) are in
[Schema migrations](../architecture/schema-migrations.md); read that page first if the rules
below look unusual.

## Prerequisites

- You know which model changes and whether existing rows need new values.
- You have read [`tg_schema/schema.py`](../../tg_schema/schema.py) and one existing migration
  of the same kind (table below).

## Decide what the change needs

| Change | Model edit | `tg_schema` migration | Pattern to copy |
|--------|------------|-----------------------|-----------------|
| New field (column) on an existing model | Yes | Yes: add the column | [`0005_story_chronicle.py`](../../tg_schema/migrations/0005_story_chronicle.py), [`0006_sheet_cover_facts.py`](../../tg_schema/migrations/0006_sheet_cover_facts.py) |
| New field whose existing rows need computed values | Yes | Yes: add, then backfill in the same function | [`0004_scene_rolls_and_read_marker.py`](../../tg_schema/migrations/0004_scene_rolls_and_read_marker.py) |
| Data fix on columns that already exist | No | Yes: filtered, idempotent update | [`0003_discipline_property_names.py`](../../tg_schema/migrations/0003_discipline_property_names.py), [`0007_assign_story_chronicles.py`](../../tg_schema/migrations/0007_assign_story_chronicles.py) |
| New unique constraint or index | Yes (`Meta.constraints` / `Meta.indexes`) | Yes: clean the data, then use the introspection guard in `ensure_unique_index()` | [`0008_unique_scene_read_status.py`](../../tg_schema/migrations/0008_unique_scene_read_status.py) |
| New model (new table) | Yes | Yes: create the table when it is missing (no helper exists; see [below](#a-new-table)) | none yet |
| Renamed or removed field, model or table | Yes | Yes, when the physical schema changes | [Rename or drop a column](#rename-or-drop-a-column) |
| Changed constraint definition | Yes | Yes, when legacy constraints need replacing | [Replace a constraint](#replace-a-constraint) |
| Reordered chargen steps of a workflow | No (`characters/chargen/definitions.py`) | Yes: move `creation_status` of unfinished characters | see [Adding a chargen step](adding-a-chargen-step.md) |
| Python only: a method, property, `verbose_name`, `help_text`, choice label | Yes | No | |

Never commit a file from a local app's `migrations/` directory. `.gitignore` ignores
`*/migrations/*` except `tg_schema/migrations/__init__.py` and `tg_schema/migrations/[0-9]*.py`,
so `makemigrations` output stays on your machine.

## Steps

The running example adds a text column called `summary` to `game.Scene` with an
empty-string default. It is illustrative. `Scene` has no such field.

### 1. Change the model

Declare the field on the model. Fresh and test databases get their tables from the models, so
the model is the source of truth for them.

```python
# game/models.py, class Scene
summary = models.TextField(default="", blank=True)  # legacy databases: tg_schema NNNN
```

- Give every new column `null=True` or a default, so rows that existed before the column
  are valid.
- Declare constraints and indexes in `Meta` with a `name`; a raw-SQL migration uses the same
  name (`game.models.UserSceneReadStatus.Meta.constraints` declares
  `unique_user_scene_read_status`, the index name
  [0008](../../tg_schema/migrations/0008_unique_scene_read_status.py) creates).
- When the model relies on the migration, leave a one-line comment pointing at it, as
  [`locations/models/mage/chantry.py`](../../locations/models/mage/chantry.py) (0002) and
  `game.models.UserSceneReadStatus` (0008) do.
- If the field is editable, add it to the explicit field list of the form or view that edits
  it. Character CRUD field lists live in
  [`characters/forms/core/crud_fields.py`](../../characters/forms/core/crud_fields.py) and are
  pinned by a baseline test (see [Adding a character type](adding-a-character-type.md#3-forms)).

### 2. Write the `tg_schema` migration

Check the [migration inventory](../../tg_schema/docs/migrations.md) and
run `python manage.py showmigrations tg_schema --plan` to find the current leaf.
Create `tg_schema/migrations/NNNN_<snake_name>.py` with the next number. Replace
`CURRENT_LEAF` below with the existing leaf migration's filename stem.
Resolve any existing fork in the chain before adding a new migration.

```python
"""Add Scene.summary to databases created before it existed."""

from django.db import migrations

from tg_schema.schema import add_missing_columns


def add_scene_summary(_apps, schema_editor):
    # ``game`` has no migration state on legacy installations: the live model
    # describes the column (see tg_schema.schema).
    add_missing_columns(schema_editor, "game.Scene", ("summary",))


# Reversing this migration leaves the column in place (RunPython.noop).


class Migration(migrations.Migration):
    dependencies = [("tg_schema", "CURRENT_LEAF")]
    operations = [migrations.RunPython(add_scene_summary, migrations.RunPython.noop)]
```

Rules every migration follows (the first three are enforced by
[`tg_schema/tests/test_schema_helpers.py`](../../tg_schema/tests/test_schema_helpers.py)):

1. **Import no app model.** No `from game...`, `from characters...` or any other local app
   (`NoModelImportsTests` parses the file). Look models and fields up when the function runs
   with `live_model("app.Model")` and `live_field(model, "name")`, or name the table in raw
   SQL. A later release that renames the model must be able to skip this migration instead
   of crashing every `migrate`.
2. **Use `_apps` for the unused historical registry.** Local apps have no migration
   state on the databases these migrations serve, so look them up through the live
   registry. The guard test calls every migration as `operation.code(None, editor)`.
3. **Skip, never fail, when something is gone.** Return early when `live_model` or
   `live_field` returns `None`, or the table or a column is missing.
   The [missing-schema guard](../../tg_schema/tests/test_schema_helpers.py) runs
   each migration with failing model lookups and an empty table list. It checks
   for zero cursor queries and an empty `schema_editor.collected_sql`. The live lookup
   helpers log missing models and fields under `tg_schema`. `add_missing_columns()`
   also logs a table missing for a live model. Already-present columns stay quiet.
4. **One `RunPython` operation, `migrations.RunPython.noop` as the reverse**, and a linear
   `dependencies` entry on the previous migration.
5. **Use the migration's connection**: `schema_editor` for DDL,
   `.using(schema_editor.connection.alias)` for querysets, `schema_editor.connection.cursor()`
   for raw SQL.
6. **Explain the change in the module docstring**: what it adds, which rows it rewrites and
   why, and any merge rule it applies.

#### The helpers

| Helper ([`tg_schema/schema.py`](../../tg_schema/schema.py)) | Returns |
|--------|---------|
| `live_model("app.Model")` | The model as the code defines it now, or `None` |
| `live_field(model, "name")` | The field, or `None` (also when `model` is `None`) |
| `table_names(connection)` | Set of table names in the database |
| `table_columns(connection, table)` | Set of column names of `table` |
| `format_identifier_sql(connection, template, **identifiers)` | A fixed SQL statement with its identifier slots quoted by the connection's backend |
| `has_unique_index(connection, table, columns)` | Whether backend introspection finds a unique index or constraint covering exactly the requested columns in any order |
| `ensure_unique_index(schema_editor, table, index, columns)` | Creates a unique index with backend-quoted identifiers if no equivalent constraint or index exists. Returns whether it issued DDL. |
| `add_missing_columns(schema_editor, "app.Model", names)` | Adds each named field whose column the table lacks; skips a missing model, table or field; returns the set of names it added |

#### A backfill

For a backfill specific to the path that adds the column, use the set returned by
`add_missing_columns` to decide whether to run it, as
[0004](../../tg_schema/migrations/0004_scene_rolls_and_read_marker.py) does.

```python
def add_scene_summary(_apps, schema_editor):
    added = add_missing_columns(schema_editor, "game.Scene", ("summary",))
    if "summary" in added:
        Scene = live_model("game.Scene")
        Scene.objects.using(schema_editor.connection.alias).filter(summary="").update(
            summary="Imported scene"
        )
```

A data fix on columns that already exist filters to rows still in the old state, so a second
run changes nothing: [0003](../../tg_schema/migrations/0003_discipline_property_names.py)
updates only `property_name=""`, and
[0007](../../tg_schema/migrations/0007_assign_story_chronicles.py) only stories with
`chronicle__isnull=True`. Both return first when a field they need is gone.

When every host needs a data backfill, first ensure the destination column exists.
Then use a stable predicate that identifies the rows still needing a value. A locally
generated `AddField` can create the destination before `tg_schema` runs.
Test this case alongside an older database that still lacks the column.

#### A constraint or index

Follow [0008](../../tg_schema/migrations/0008_unique_scene_read_status.py):

1. Name the table, the columns it touches and the index as module constants
   (`TABLE`, `COLUMNS`, `INDEX`), so later model changes cannot change what the migration does.
2. Return unless `TABLE in table_names(connection)` and `COLUMNS <= table_columns(connection, TABLE)`.
3. Repair the rows in the migration and document the rule in its docstring. For example,
   0008 deletes orphan rows and merges duplicates into the oldest row. For cleanup SQL,
   quote fixed identifiers with `format_identifier_sql()` and bind row values through
   the parameter list of `execute()` or `executemany()`.
4. Call `ensure_unique_index(schema_editor, table, index, columns)` with the columns that
   need to be unique. It uses `has_unique_index(connection, table, columns)` to check the
   backend's constraint metadata and quotes the identifiers before creating the index.
   On SQLite, the check excludes partial indexes using `PRAGMA index_list`, since
   those indexes cover only a subset of rows. A fresh database already has the
   equivalent constraint from `Meta.constraints`.

On a host that keeps generated migrations, the generated `AddConstraint` runs before your
migration and fails on data your migration would have cleaned. Say so in the pull request, so
the release follows the cleanup step in
[Maintenance](../operations/maintenance.md#releasing-a-schema-change).

#### A new table

`tg_schema/schema.py` has no helper for creating a table. Guard with `table_names()` and create
the table from the live model:

```python
def add_example_table(_apps, schema_editor):
    model = live_model("game.Example")
    if model is None or model._meta.db_table in table_names(schema_editor.connection):
        return
    schema_editor.create_model(model)
```

`schema_editor.create_model` is Django's schema-editor API; it also creates the tables of the
model's automatic many-to-many fields. If you turn this into a helper in `tg_schema/schema.py`,
test it in `tg_schema/tests/test_schema_helpers.py`.

#### Rename or drop a column

These recipes describe changes without a shipped example. Record the old table
and column identifiers as migration constants and first check `table_names()`
and `table_columns()`. Use the migration connection's identifier quoting.

- To **rename** a column, check that the live model still declares the intended destination
  column. Rename only when the old column exists and the destination is absent.
  A backend that supports the operation can use
  `ALTER TABLE <table> RENAME COLUMN <old> TO <new>` with quoted names. A database
  holding both names needs an explicit data reconciliation rule before either
  column can be removed.
- To **drop** a column, check that the obsolete column exists and the live model no longer
  declares it. Remove or replace dependencies owned by the release, such as
  indexes or foreign keys, then drop the column using DDL supported by the
  backend. A backend that rebuilds the table needs the intended retained
  columns, constraints and indexes in its rebuild plan. The missing-column guard
  makes a second run a no-op.

Test on an older database that contains the old column and representative data.
Check the resulting values, indexes and relations. Check a second run and a
database that already has the new schema.

#### Replace a constraint

[`0009_human_age_limits.py`](../../tg_schema/migrations/0009_human_age_limits.py)
looks up the named checks on the live Human model. On SQLite it compares stored
and Django-generated CHECK definitions and skips DDL when they match. An
outdated table can get one rebuild if its physical column names, remaining
definitions and indexes match the live model. A referring view or trigger can
prevent SQLite from renaming the rebuilt table. If the migration detects a dependency or
unfamiliar schema, it logs the skip and leaves the table in place. Other backends
retain the name-based replacement fallback, which can emit DDL on repeat runs.

For a replacement tied to a release, record the old and new definitions in the
migration. Check the table and required columns and inspect
existing constraints. Distinct constraint names make the rules distinguishable.
If the name must stay the same, use backend-specific definition introspection.
With only the new rule present, skip. With both rules present, remove the old
one. With only the old rule present, remove it before the repair if it blocks
the repair. Ensure the data meets the new rule, remove any remaining old rule,
and install the replacement. With neither present, repair violating rows and
add the new rule. Keep the change atomic where the backend supports it. Exercise
these states and verify that a second run is a no-op.

### 3. Test the migration

Add `tg_schema/tests/test_<name without number>.py`. Use `TransactionTestCase` (schema editors
need it) and import the module by name, because it starts with a digit. Model imports are
allowed in tests.

```python
"""This example migration adds Scene.summary exactly once."""

import importlib

from django.db import connection
from django.test import TransactionTestCase

from game.models import Scene

migration = importlib.import_module("tg_schema.migrations.NNNN_scene_summary")


def scene_columns():
    with connection.cursor() as cursor:
        return {
            column.name
            for column in connection.introspection.get_table_description(
                cursor, Scene._meta.db_table
            )
        }


class SceneSummaryMigrationTests(TransactionTestCase):
    def field(self):
        return Scene._meta.get_field("summary")

    def restore_column(self):
        if self.field().column not in scene_columns():
            with connection.schema_editor() as editor:
                editor.add_field(Scene, self.field())

    def test_adds_the_missing_column(self):
        self.addCleanup(self.restore_column)
        with connection.schema_editor() as editor:
            editor.remove_field(Scene, self.field())
        with connection.schema_editor() as editor:
            migration.add_scene_summary(None, editor)
        self.assertIn("summary", scene_columns())

    def test_existing_column_is_left_alone(self):
        with connection.schema_editor(collect_sql=True) as editor:
            migration.add_scene_summary(None, editor)
            self.assertEqual(editor.collected_sql, [])
```

Cover every case that applies:

| Case | Existing example |
|------|------------------|
| Adds the column when missing (on SQLite, drop and re-add one column at a time: removing a field rebuilds the table from the live model) | [`test_scene_visibility.py`](../../tg_schema/tests/test_scene_visibility.py), [`test_story_chronicle.py`](../../tg_schema/tests/test_story_chronicle.py), [`test_sheet_cover_facts.py`](../../tg_schema/tests/test_sheet_cover_facts.py) |
| Issues no SQL when the column exists (`collect_sql=True`, `collected_sql == []`) | same modules |
| Backfills the right rows and leaves the rest | [`test_discipline_property_names.py`](../../tg_schema/tests/test_discipline_property_names.py), [`test_scene_rolls_and_read_marker.py`](../../tg_schema/tests/test_scene_rolls_and_read_marker.py), [`test_assign_story_chronicles.py`](../../tg_schema/tests/test_assign_story_chronicles.py) |
| A second run changes nothing | `test_assign_story_chronicles.py` |
| Cleans data and adds a constraint on a legacy table | [`test_unique_scene_read_status.py`](../../tg_schema/tests/test_unique_scene_read_status.py), [`test_unique_weekly_xp_request.py`](../../tg_schema/tests/test_unique_weekly_xp_request.py) (SQLite fixtures) |
| Skips when a column or model is renamed (patch the module constant or lookup) | `test_unique_scene_read_status.py` |

The [legacy table harness](../../tg_schema/tests/legacy_sqlite.py) reads DDL from
`sqlite_master` to rebuild and restore the table. Use
`rebuild_without_unique_constraint()` to arrange the legacy schema, then
`insert_row(table, **values)` to add rows using bound parameters. Tests that use
this harness are skipped on other vendors. Running the historical migration on
another backend requires verification of its cleanup SQL and schema operations.

A data-only migration can be called with a stand-in editor,
`migration.assign_story_chronicles(None, SimpleNamespace(connection=connection))`, as
`test_assign_story_chronicles.py` does.

Run the app's tests with `python manage.py test tg_schema`.

### 4. Check the rest of the change

- Model, form and view tests for the new field (see [Testing](../development/testing.md)).
- A new character model or item/location model has more to register; follow
  [Adding a character type](adding-a-character-type.md) or
  [Adding an item or location type](adding-an-item-or-location-type.md).
- `setup_db.sh` and `python manage.py reset_db` delete every non-`__init__.py` file in the
  local apps' `*/migrations/` directories but keep the committed `tg_schema/migrations/`.

## Checklist

- [ ] The model declares the field, constraint or index; new columns are nullable or defaulted.
- [ ] No file under a local app's `migrations/` besides `__init__.py` is staged.
- [ ] `tg_schema/migrations/NNNN_<name>.py`: next number, linear dependency, one `RunPython`
  with a `noop` reverse, docstring explains the change.
- [ ] No imports from local apps. Use `_apps` for the unused argument and
      `tg_schema.schema` for lookups.
- [ ] Returns early when its model, field, table or columns are gone.
- [ ] A second run issues no SQL and rewrites no rows. A positional remap that
  cannot distinguish old rows from moved rows runs only through Django's recorded
  migration plan. See [Maintenance](../operations/maintenance.md#releasing-a-schema-change).
- [ ] Backfills touch only rows still in the old state.
- [ ] Raw SQL uses quoted, fixed identifiers, bound row values and an introspection guard.
- [ ] `tg_schema/tests/test_<name>.py` covers add, no-op, backfill and skip as applicable.
- [ ] Model comment points at the migration where the model relies on it.

## See also

- [Schema migrations](../architecture/schema-migrations.md)
- [`tg_schema/schema.py`](../../tg_schema/schema.py)
- [`tg_schema/migrations/`](../../tg_schema/migrations/)
- [Data model](../architecture/data-model.md)
- [Testing](../development/testing.md)
