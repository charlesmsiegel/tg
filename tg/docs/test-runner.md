# Test runner

This page describes `tg.test_runner.LocalMigrationTestRunner`
([`tg/test_runner.py`](../test_runner.py)), the project's `TEST_RUNNER`: why it exists,
what it does to the test database and what that means when you run tests. It is for
anyone running or debugging the test suite. How to write and organise tests is in
[testing](../../docs/development/testing.md).

## Why a custom runner

The project apps generate their migration history per installation. A clean checkout
contains their `migrations` packages with only `__init__.py`, so Django's normal migration
loader has no operations to create those tables. The runner builds them directly from
current models. [Per-host migration history](../../docs/architecture/schema-migrations.md#per-host-migration-history).

## What it does

`LocalMigrationTestRunner` subclasses Django's `DiscoverRunner`. During
`setup_databases()` it combines existing settings with the overrides returned by
`local_apps_without_migrations(base_dir, app_configs)` in `tg.settings.base`.
The helper selects installed app packages in this checkout with a migrations directory
containing no Python migrations beyond `__init__.py`. The resulting overrides set
`MIGRATION_MODULES[label]` to `None` for those apps, so Django builds their tables from
models, constraints and indexes. The committed `tg_schema` migrations stay enabled.
Apps with generated files keep those migrations and produce a warning.

```bash
python manage.py test                 # whole suite
python manage.py test core tg_schema  # selected apps
```

The test database is SQLite, named by `DATABASES["default"]["TEST"]["NAME"]`
(`db_test.sqlite3` under `BASE_DIR`).

## Things to know

- A local app with stale generated files can produce a different test schema from a
  clean checkout. The warning identifies the app whose history Django will apply.
- The runner sets the overrides in the test process before database setup. Ordinary
  development and production processes use each installation's migration history.
- Django already treats apps without a migrations directory as unmigrated.

The same policy is used by the explicit pytest settings
(`pytest --ds=tg.settings.test`) and the screenshot fixture database. When
`manage.py test` explicitly selects `tg.settings.test`, Django's standard runner
uses the migration mapping supplied by those settings.
[Testing with pytest](../../docs/development/testing.md#pytest) ·
[Screenshots](../../docs/getting-started/local-development.md#template-screenshots).

## See also

- [Testing](../../docs/development/testing.md)
- [Schema migrations](../../docs/architecture/schema-migrations.md)
- [tg_schema app](../../tg_schema/README.md)
- [Core tests](../../core/docs/testing.md)
- [`tg/test_runner.py`](../test_runner.py)
