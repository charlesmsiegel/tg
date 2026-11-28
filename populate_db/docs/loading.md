# Loading game data

This page explains how the game-data scripts are run: the `populate_gamedata`
management command and its options, how it discovers and orders files, how
transactions and failures behave, what `setup_db.sh` does, and how to debug one
script. It is for developers seeding a database and for agents that run or change the
loader.

## `populate_gamedata`

Source: [`core/management/commands/populate_gamedata.py`](../../core/management/commands/populate_gamedata.py).

```bash
python manage.py populate_gamedata [--gameline GAMELINE] [--only TEXT] [--skip TEXT] [--dry-run] [--verbose]
```

Run it from the repository root. The command looks for the directory
`Path("populate_db")` relative to the current working directory and raises
`CommandError` ("Directory populate_db not found") when it is missing.

| Option | Effect |
|--------|--------|
| `--gameline GAMELINE` | Keep one gameline's files, by code or name, plus every shared file. See [filtering](#filtering). |
| `--only TEXT` | Keep files whose name contains `TEXT` (case-insensitive substring) |
| `--skip TEXT` | Drop files whose name contains `TEXT` (case-insensitive substring) |
| `--dry-run` | Print the files that would load, in order, and stop without touching the database |
| `--verbose` | Print "Loading <file>... ✓" per file and a traceback for each failure |

The options combine: `--gameline` is applied first, then `--only`, then `--skip`.
Django's own `-v/--verbosity` is separate and does not change this command's output.

### Filtering

`--gameline` takes a gameline code or its name from `settings.GAMELINES` (`mta` or
`mage`, `mtr` or `mummy`...); anything else raises `CommandError`. A file belongs to a
gameline when its top folder under `populate_db/` is the gameline's name, or when a word
of its stem (split on `_` and other non-alphanumerics) is the code or name. Files that
belong to no gameline are shared and always kept. In practice:

- `--gameline mage` (or `mta`) keeps everything under `mage/`, including
  `mage/spheres.py`, plus `character_templates/mage_templates.py` and every top-level
  file; it drops `vampire/vampire_clans.py`, `werewolf/tribes.py` and
  `character_templates/vampire_templates.py`.
- `magefactions.py` belongs to Mage through its folder: name words must match whole, so
  a top-level file called `magefactions.py` would be shared.

`--only` and `--skip` compare against the file's stem (its name without directory or
`.py`), lower-cased, and never look at the folder.

`--only` and `--skip` match substrings too: `--only rotes` selects `mage/rotes.py` and
`mage/mage_example_rotes.py`; `--only practices` selects `practices_INC.py`,
`corruptedpractices.py` and `specializedpractices.py`.

Filters do not follow imports. A selected script that imports another script still
runs that script (see [conventions](conventions.md#imports-are-load-order)).

## Discovery and order

The command collects `populate_db/**/*.py` recursively (so `__init__.py` files and the
`character_templates/` package are included; this `docs/` folder holds no `.py` files)
and sorts them with `get_sort_key()`:

1. Files directly in `populate_db/`, by file name.
2. Files in a subfolder named `core` (priority 1).
3. Files in any other subfolder (priority 500), by folder name and then path.
4. Files in a subfolder named `chronicles` (priority 999).

The repository has no `core` or `chronicles` subfolder, so the order is: the
top-level files, then `changeling/`, `character_templates/`, `demon/`, `mage/`,
`mummy/`, `vampire/`, `werewolf/`, `wraith/`. Names sort as Python strings, so digits
come before letters and `aa_` before `ab...`:

```text
00_books.py
01_resonance.py
aa_gamelines.py
abilities.py
advantages.py
...
weapons.py
changeling/cantrips.py
...
wraith/wraith_thorns.py
```

Run `python manage.py populate_gamedata --dry-run` to see the exact list. The file
sort is only half of the order: a script that imports another script runs it at that
point (see [conventions](conventions.md#imports-are-load-order)).

## Execution, transactions and failures

For each file the command uses Python's standard script runner:

```python
with transaction.atomic():
    runpy.run_path(str(file), run_name="__main__")
```

- Each file receives its source filename in `__file__` and in tracebacks.
- Each file runs with a fresh global namespace. Names defined in one file are not
  visible in the next unless the next one imports them.
- Each file runs in its own transaction. If it raises, everything it wrote is rolled
  back, including rows written by other scripts it imported during that run.
- A failure is printed ("✗ <file>: <error>"), logged with its traceback, and counted;
  the command continues with the next file.
- At the end it prints how many files loaded and how many failed, then raises
  `CommandError` (non-zero exit status) when any failed.

Imported scripts are cached in `sys.modules` for the rest of the process. If a script
fails after importing another one, that import's rows are rolled back but the module
stays cached, so later imports in the same run do not recreate them. The imported
file's own turn in the sort order runs it again with `runpy.run_path`, which restores its rows
only if that turn comes later. After fixing a failure, run the command again: every
script is written to be safe to rerun.

## Structured Mummy title catalogue

Mummy titles and dynasties are structured catalogues. `mummy/titles.py` and
`mummy/dynasties.py` load adjacent JSON through `core.seed_data`; other catalogues retain Python
loading behavior. JSON is not discovered or executed by the management command, so the
existing ordering, `--gameline mummy --only titles` / `--only dynasties` filters and script
exports still work.

Run `python manage.py migrate` before loading the converted script on an existing database:
`tg_schema` migrations 0013 (titles) and 0014 (dynasties) add nullable identity columns
and unique constraints.
The first load adopts existing rows by their original unique names, preserving primary
keys and character links. Later loads use permanent keys such as `mummy.title.pharaoh` or
`mummy.dynasty.old_kingdom_1`.

The JSON fields `name`, `rank_level` and `description` are authoritative: reloading replaces
staff edits to those fields. Dynasty fields `name`, `era`, `description` and `favored_hekau`
are likewise authoritative.
Change catalogue content in JSON to make edits persistent.
Never rename a seed key or change its frozen `legacy_lookup` to match a new display name;
key changes require a reviewed data migration. Unseeded staff-created titles and dynasties
have NULL keys.
Removing an entry from JSON does not delete its database row.

The loader validates the complete record contract before writes, then loads each catalogue
inside a transaction even when the wrapper is imported directly. Ambiguous legacy matches,
a legacy row already assigned another key, model validation failures or database errors
roll back the whole catalogue. It never merges, deletes or silently chooses conflicting
rows. Concurrent conflicting loads can fail and require rerunning the catalogue; they are
not automatically retried. The command retains its existing per-script error reporting.

## `setup_db.sh`

[`setup_db.sh`](../../setup_db.sh) rebuilds a local development database from
scratch. It runs, in order:

1. `python manage.py reset_db --yes`
   ([`core/management/commands/reset_db.py`](../../core/management/commands/reset_db.py)),
   which refuses to run unless `DEBUG` is true, deletes `db.sqlite3` in the current
   directory, and deletes every `*.py` file except `__init__.py` in each top-level
   `<dir>/migrations/` folder except `tg_schema/migrations/`;
2. `python manage.py makemigrations` and `python manage.py migrate`;
3. `rm -rf collected_static/` and `collectstatic` (answering yes);
4. `python manage.py populate_gamedata`.

Step 1 deletes only the local apps' generated, git-ignored migrations; it keeps
`tg_schema`'s committed numbered migrations. Schema history and why local apps have no
committed migrations are covered in
[schema migrations](../../docs/architecture/schema-migrations.md).

## Debugging one script

From the repository root, preview the filter and then run the selected script with
tracebacks enabled.

```bash
python manage.py populate_gamedata --only vampire_clans --dry-run
python manage.py populate_gamedata --only vampire_clans --verbose
```

`--only` matches a case-insensitive substring of the filename stem. Use the name
without its directory or `.py` suffix. The dry run lists every match, and imports
inside a selected script can still load other catalogues. Each selected script runs
in its own database transaction. If it fails, its writes roll back and `--verbose`
shows the traceback with the script's filename and line number.

To inspect records from a successful run, open `python manage.py shell` and query the
model.

## See also

- [populate_db overview](../README.md)
- [Conventions](conventions.md)
- [Adding data](adding-data.md)
- [Seed data](../../docs/getting-started/seed-data.md)
- [Management commands](../../docs/reference/management-commands.md)
