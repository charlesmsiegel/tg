# tg_schema

`tg_schema` holds the project's committed schema and data migrations. The other
[local apps](../docs/architecture/schema-migrations.md#local-apps-have-no-committed-migrations)
generate migration files per installation. The guarded chain carries changes
across databases whose local histories differ.
[Per-host migration history](../docs/architecture/schema-migrations.md#per-host-migration-history).
The migrations in this app bring such a database up to date: each one checks the live
database and the current models and changes only what is missing. The app has no models.

Read this before you add or change a model field, constraint or table, or need to fix
existing rows. The concepts are explained in
[schema migrations](../docs/architecture/schema-migrations.md) and the step-by-step
recipe is [changing the schema](../docs/guides/changing-the-schema.md); the pages under
[`docs/`](docs/) are the reference for this app's code.

## Main concepts

- **Guarded migration**: every migration is one `RunPython` operation that inspects the
  database first. During tests in a clean checkout, Django creates local app tables
  from current models.
  See the [migration inventory](docs/migrations.md) for per-migration behavior,
  including how [`0009`](docs/migrations.md#0009_human_age_limits) recognizes
  current Human checks on SQLite and preserves unfamiliar schema. Forward
  functions take `(_apps, schema_editor)` because they operate on live schema.
- **Live lookups**: a migration never imports an app model. It asks
  [`schema.py`](schema.py) for the model or field as the code defines it when the
  migration runs (`live_model`, `live_field`), or uses raw SQL on named tables.
  The live lookup helpers log missing models and fields under `tg_schema`.
  `add_missing_columns()` logs missing tables for live models. Already-present
  columns need no work and stay quiet.
- **Raw SQL** quotes trusted schema identifiers with `format_identifier_sql()`.
  Fixed-schema migrations declare those names as constants. Schema operations
  that follow the live model use its table and column metadata. Supply row values
  to the cursor as bound parameters.
- **Skip what is gone**: when a later release renames or removes a model, field, table or
  column, the older migration finds nothing and returns. The later release's own
  migration owns that change. This keeps every old migration runnable forever.
- **Irreversible by design**: the reverse of every migration is
  `migrations.RunPython.noop`. Unapplying one leaves columns, indexes and fixed data in
  place.

## Key modules

| Path | Responsibility |
|------|----------------|
| [`schema.py`](schema.py) | Live model and field lookup, schema introspection, identifier quoting, guarded column and index additions, and SQLite check replacement guards |
| [`migrations/`](migrations/) | One linear chain with one `RunPython` per migration. See the [migration inventory](docs/migrations.md). |
| [`apps.py`](apps.py) | `TGSchemaConfig` (`name = "tg_schema"`) |
| [`tests/`](tests/) | Generic guards for every migration, plus one test module per migration |

### `schema.py` helpers

| Helper | Returns |
|--------|---------|
| `live_model(label)` | `apps.get_model(label)` (the current model class) or `None` if it does not exist |
| `live_field(model, name)` | `model._meta.get_field(name)` or `None` if the field does not exist or `model` is `None` |
| `table_names(connection)` | Set of table names in the database |
| `table_columns(connection, table)` | Set of column names of `table` |
| `format_identifier_sql(connection, template, **identifiers)` | A fixed SQL statement with its identifier slots quoted by the connection's backend |
| `has_unique_index(connection, table, columns)` | Whether backend introspection finds a unique index or constraint covering exactly the requested columns in any order |
| `ensure_unique_index(schema_editor, table, index, columns)` | Creates the named unique index when no equivalent exists, quoting identifiers with the editor's connection. Returns whether it issued DDL. |
| `sqlite_check_for_rebuild(schema_editor, model, checks, legacy_checks=())` | Returns a check to install in one SQLite rebuild when checks need replacement and the legacy definitions, table layout, indexes, and dependencies permit it |
| `add_missing_columns(schema_editor, label, names)` | Runs `schema_editor.add_field(model, field)` for each field in `names` whose column the model's table lacks. Returns the set of names it added; returns an empty set when the model or its table is missing, and skips names that are not fields |

A column added with `add_field` takes the field's default for existing rows, so give new
fields `null=True` or a default.

Migrations check that the table and necessary columns exist and repair any rows
that would violate uniqueness before calling `ensure_unique_index()`. Keep that
repair in the migration that defines the data rule. The index helpers use the
active backend's introspection and quoting. On SQLite, the check also uses the
partial flag from `PRAGMA index_list` to exclude indexes that protect only a
subset of rows. The legacy schema tests rebuild SQLite tables with
[test fixtures](tests/legacy_sqlite.py) and are skipped on other backends.
Verify historical migration SQL on each backend where it will run.

## How it connects to other apps

- It is in `INSTALLED_APPS` ([`tg/settings/base.py`](../tg/settings/base.py)), so
  `python manage.py migrate` runs its migrations.
- It changes tables of `core`, `game`, `characters`, `items` and `locations` (see
  [migrations](docs/migrations.md)). Models that rely on a migration say so in a comment:
  `game.models.UserSceneReadStatus` (0008) and
  `locations.models.mage.chantry.ChantryBackgroundRating` (0002).
- Test database setup, explicit pytest settings and screenshot fixture settings share
  a policy for local apps without migration files. Each path keeps the guarded migration
  chain enabled. [Test runner](../tg/docs/test-runner.md).
- `python manage.py reset_db` (and `setup_db.sh`, which calls it) deletes the generated
  migrations of the local apps but keeps the files in `tg_schema/migrations/`.

## Documentation

| Page | Covers |
|------|--------|
| [migrations.md](docs/migrations.md) | Each migration: what it changes, its guards, its effect on data, its tests |
| [writing-a-migration.md](docs/writing-a-migration.md) | Templates for a new column, a backfill and a raw-SQL constraint, and the checklist |

## See also

- [Schema migrations](../docs/architecture/schema-migrations.md)
- [Changing the schema](../docs/guides/changing-the-schema.md)
- [Data model](../docs/architecture/data-model.md)
- [tg package](../tg/README.md)
