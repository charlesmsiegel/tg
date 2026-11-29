# tg_schema migrations

This page describes each migration in [`tg_schema/migrations/`](../migrations/): the
change it makes, its schema guards, what it does to
existing data, and the tests that cover it. It is for anyone upgrading an older database
or reading a migration before changing the models it touches. The general rules are in
[schema migrations](../../docs/architecture/schema-migrations.md).

## Common properties

All migrations share these properties:

- one `migrations.RunPython(forward, migrations.RunPython.noop)` operation, in a single
  linear chain (`0001` has `initial = True`; each later one depends on the previous);
- the forward function takes `(_apps, schema_editor)` and uses the helpers in
  [`schema.py`](../schema.py) or raw SQL. `_apps` is the unused historical registry;
- it imports nothing from the local apps;
- it checks required model or database objects before issuing its repair;
- the reverse is a no-op: unapplying leaves the schema and data as they are.

Fresh and test databases get the current fields and constraints from the models.
Most guards skip work already reflected in that schema. On SQLite,
[`0009`](#0009_human_age_limits) also skips DDL when the named Human check
definitions already match.

Two generic tests in
[`tests/test_schema_helpers.py`](../tests/test_schema_helpers.py) cover every migration:
`test_migrations_import_no_app_models` parses each file for imports from the local apps,
and `test_guarded_migrations_emit_no_sql_when_models_and_tables_are_missing`
calls each forward function with `None` for `_apps`. It makes live model lookups
raise `LookupError` and table introspection return no tables, then checks for
zero cursor queries and an empty `schema_editor.collected_sql`.

The live lookup helpers log missing models and fields under `tg_schema`.
`add_missing_columns()` also logs missing physical tables for live models and
stays quiet when a column already exists.

## Summary

| Migration | Tables | Kind |
|-----------|--------|------|
| `0001_scene_visibility` | `game.Scene` | Column |
| `0002_chantry_rating_linked_object` | `locations.ChantryBackgroundRating` | Columns |
| `0003_discipline_property_names` | `characters.Discipline` | Data |
| `0004_scene_rolls_and_read_marker` | `game.Post`, `game.UserSceneReadStatus` | Columns and data |
| `0005_story_chronicle` | `game.Story` | Column |
| `0006_sheet_cover_facts` | `characters.Werewolf` | Column |
| `0007_assign_story_chronicles` | `game.Story` | Data |
| `0008_unique_scene_read_status` | `game_userscenereadstatus` | Data and unique index (raw SQL) |
| `0009_human_age_limits` | `characters.Human` | Check constraints |
| `0010_unique_weekly_xp_request` | `game_weeklyxprequest` | Data and unique index (raw SQL) |
| `0011_retire_custom_visibility` | All 53 concrete roots storing `PermissionMixin.visibility` | Data (raw SQL) |
| `0012_protect_player_reality_zones` | `locations.RealityZone` and its linked locations | Column and data |
| `0013_mummy_title_seed_key` | `characters.MummyTitle` | Column and unique index |
| `0014_dynasty_seed_key` | `characters.Dynasty` | Column and unique index |
| `0015_ritual_lore_keys` | `characters.Ritual` and `characters.Lore` | Data |
| `0016_chantry_background_rating_checks` | `locations.ChantryBackgroundRating` | Data and check constraints |
| `0017_profile_text_not_null` | `accounts.Profile` | Data and column nullability |

## 0001_scene_visibility

[`0001_scene_visibility.py`](../migrations/0001_scene_visibility.py)

- **Change**: adds the `visibility` column of `game.Scene` with
  `add_missing_columns(schema_editor, "game.Scene", ("visibility",))`.
- **Guards**: skipped when the model, its table or the field is missing, or the column
  exists.
- **Data**: existing scenes get the field's default, `Scene.Visibility.CHRONICLE`.
- **Tests**: [`test_scene_visibility.py`](../tests/test_scene_visibility.py)
  checks the chronicle default for legacy rows and covers skips when the column
  already exists or the model is missing.

## 0002_chantry_rating_linked_object

[`0002_chantry_rating_linked_object.py`](../migrations/0002_chantry_rating_linked_object.py)

- **Change**: adds `linked_location` and `linked_character` (nullable foreign keys) to
  `locations.ChantryBackgroundRating`.
- **Guards**: as `add_missing_columns`; each column is added only if missing.
- **Data**: existing ratings get `NULL` in both.
- **Tests**: [`test_chantry_rating_linked_object.py`](../tests/test_chantry_rating_linked_object.py)
  (adds each missing column; leaves existing columns alone).

## 0003_discipline_property_names

[`0003_discipline_property_names.py`](../migrations/0003_discipline_property_names.py)

- **Change**: fills empty `characters.Discipline.property_name` when the discipline
  name normalizes to a field in the frozen `DISCIPLINE_FIELDS` list. As in
  `Discipline.save()`, Django's `slugify()` normalizes the name and any resulting
  hyphens become underscores. The resulting key links the reference row to a
  Vampire trait field.
- **Guards**: skips a missing live model or field. It preserves every nonempty
  `property_name` and leaves unrecognized names empty, so a rerun changes no rows.
- **Data**: updates reference data only.
- **Tests**: [`test_discipline_property_names.py`](../tests/test_discipline_property_names.py)
  covers normalization and preservation of existing values, and checks the frozen
  allowlist against `VAMPIRE_DISCIPLINES.fields`.

## 0004_scene_rolls_and_read_marker

[`0004_scene_rolls_and_read_marker.py`](../migrations/0004_scene_rolls_and_read_marker.py)

- **Change**: adds `game.Post.roll` (nullable JSON, the outcome of a dice command for the
  scene's roll strip) and `game.UserSceneReadStatus.last_read_post` (nullable foreign key
  to `Post`, the unread divider's position).
- **Guards**: each column only if missing. The backfill runs only when
  `add_missing_columns` reports that it added `last_read_post`, that is only in the run
  that creates the column, when the models match the data being written.
- **Data**: existing posts keep `roll = NULL` and show their message text. For read
  statuses with no marker: a status marked read gets the scene's latest post (highest
  `pk`); an unread one gets the user's own latest post in the scene (through
  `character__owner`), or stays `NULL` if they never posted there.
- **Tests**: [`test_scene_rolls_and_read_marker.py`](../tests/test_scene_rolls_and_read_marker.py)
  (adds each missing column; leaves existing columns alone; backfills the new marker).

## 0005_story_chronicle

[`0005_story_chronicle.py`](../migrations/0005_story_chronicle.py)

- **Change**: adds the nullable `chronicle` foreign key to `game.Story`.
- **Guards**: as `add_missing_columns`.
- **Data**: existing stories are left without a chronicle; `0007` assigns them.
- **Tests**: [`test_story_chronicle.py`](../tests/test_story_chronicle.py) (adds the
  column and keeps stories; leaves an existing column alone).

## 0006_sheet_cover_facts

[`0006_sheet_cover_facts.py`](../migrations/0006_sheet_cover_facts.py)

- **Change**: `add_werewolf_deed_name()` reads `DEED_NAME_FIELDS` to add
  `characters.Werewolf.deed_name`, defined in `characters/models/werewolf/garou.py`.
- **Guards**: as `add_missing_columns`.
- **Data**: existing Garou get the field's default, an empty string.
- **Tests**: [`test_sheet_cover_facts.py`](../tests/test_sheet_cover_facts.py).

## 0007_assign_story_chronicles

[`0007_assign_story_chronicles.py`](../migrations/0007_assign_story_chronicles.py)

- **Change**: gives each story without a chronicle the chronicle its characters play in.
  A story's only link to play is its `StoryXPRequest` rows. In one grouped query it takes,
  per story without a chronicle, the lowest and highest chronicle of the request
  characters that have one; when they are equal, it sets the story's `chronicle_id`.
- **Guards**: returns if `Story.chronicle`, `StoryXPRequest.story` or
  `StoryXPRequest.character` is gone. The update is filtered on `chronicle__isnull=True`,
  so assigned stories are never changed and a rerun does nothing.
- **Data**: stories whose characters span several chronicles, or have no placed
  characters, stay unassigned for staff to place by hand. Characters without a chronicle
  are ignored.
- **Tests**: [`test_assign_story_chronicles.py`](../tests/test_assign_story_chronicles.py)
  (shared chronicle; characters without a chronicle; several chronicles; no placed
  characters; assigned stories and reruns; one query for the spans and one update per
  story).

## 0008_unique_scene_read_status

[`0008_unique_scene_read_status.py`](../migrations/0008_unique_scene_read_status.py)

- **Change**: makes `(user, scene)` unique in `game_userscenereadstatus`. Raw SQL: the
  table (`TABLE`), the columns (`COLUMNS`: `id`, `user_id`, `scene_id`, `read`,
  `last_read_post_id`) and the index (`INDEX = "unique_user_scene_read_status"`) are
  module constants, quoted through the connection, so later model changes cannot
  alter what it does.
- **Guards**: returns if the table is missing or lacks any of the columns (a later rename
  owns it). `ensure_unique_index()` creates the index if backend introspection finds no
  equivalent unique constraint or index on `(user_id, scene_id)`. A fresh database has
  one from the model's `Meta`.
- **Data**, in order:
  1. deletes rows whose `user_id` or `scene_id` is `NULL` (the model now cascades on
     delete, so such rows can no longer arise);
  2. for each `(user_id, scene_id)` with more than one row, keeps the oldest (lowest
     `id`), sets its `read` to true only if every copy was read and its
     `last_read_post_id` to the highest marker among the copies, and deletes the others;
  3. creates the unique index.
- **Tests**: [`test_unique_scene_read_status.py`](../tests/test_unique_scene_read_status.py)
  rebuilds the table without the constraint (as older databases have it) and checks the
  merge, the deletion of orphaned rows, that an existing constraint is left alone, that a
  renamed marker column skips the migration, and the cascade.

## 0009_human_age_limits

[`0009_human_age_limits.py`](../migrations/0009_human_age_limits.py) applies the
live `Human` model's named `CheckConstraint` objects for `age` and
`apparent_age`. Both checks currently allow NULL or an integer from 0 to 65,535.
`ensure_age_checks()` skips unavailable model, table, field and constraint
metadata.

On SQLite, it compares the stored named CHECK definitions with those generated
by Django, ignoring cosmetic differences such as whitespace and keyword case.
It retains every definition under a given name in the comparison, so a narrower
duplicate also counts as outdated. A current table needs zero DDL.

When an age definition is missing or outdated, one schema-editor rebuild can
apply the current checks. The physical column names must match the live model
exactly, and the remaining table definitions and indexes must match as well.
A view or trigger that refers to the table can make SQLite reject the rename
used in the rebuild. If a dependency or unfamiliar schema is detected, the
migration logs the skip and preserves the table and its unmanaged objects.

On other backends, the migration retains the name-based fallback that removes
and adds checks because generic introspection lacks their definitions. That
path can emit DDL on repeat runs. The checked-in settings use SQLite.
[`test_human_age_limits.py`](../tests/test_human_age_limits.py) covers the
SQLite no-op and legacy rebuild paths.

## 0010_unique_weekly_xp_request

[`0010_unique_weekly_xp_request.py`](../migrations/0010_unique_weekly_xp_request.py)
keeps one request per non-null character and week. It prefers an approved request,
then the oldest by ID. It preserves XP already awarded, keeps rows with missing
characters or weeks, and adds the unique index if an equivalent constraint is
absent. The migration checks the frozen table and column names before editing, and it
calls `ensure_unique_index()` after its own duplicate cleanup.
See [`test_unique_weekly_xp_request.py`](../tests/test_unique_weekly_xp_request.py).

## 0011_retire_custom_visibility

[`0011_retire_custom_visibility.py`](../migrations/0011_retire_custom_visibility.py)

- **Change**: retires the unsupported `CUS` (Custom) visibility choice by replacing
  only those values with `PRI`. The abstract `PermissionMixin` and `core.models.Model`
  create no table of their own; the migration freezes all 53 concrete owning tables,
  including character reference data, `CharacterModel`, `Group`, `CharacterTemplate`,
  `ItemModel` and `LocationModel`. Descendant tables inherit the root's column and
  are not updated separately.
- **Guards**: looks up each live model and field without importing app models, and
  skips a missing or renamed model, field, table or column, or a field that is no
  longer stored locally. SQL runs on the migration's connection with quoted table
  and column names. A rerun leaves data unchanged; reversal is a no-op.
- **Data**: `PUB`, `PRI`, `CHR` and other stored values are unchanged. Existing owner,
  storyteller and observer grants are unchanged. `PRI` preserves the restriction on
  detail-card admission to full viewers; list discovery permissions are unchanged.
- **Tests**: [`test_retire_custom_visibility.py`](../tests/test_retire_custom_visibility.py)
  checks all owning tables, unchanged values, idempotence, missing and renamed schema,
  field ownership, unrelated visibility columns, the supplied non-default connection
  and the no-op reverse.

## 0012_protect_player_reality_zones

[`0012_protect_player_reality_zones.py`](../migrations/0012_protect_player_reality_zones.py)
adds `RealityZone.is_player_zone` when missing and marks zones linked to a place.
The flag stays set after the last link is removed. Independent staff references
remain public. The migration skips absent schema and updates only unclassified
linked zones. See
[`test_protect_player_reality_zones.py`](../tests/test_protect_player_reality_zones.py).

## 0013_mummy_title_seed_key

[`0013_mummy_title_seed_key.py`](../migrations/0013_mummy_title_seed_key.py) adds the
nullable `MummyTitle.seed_key` column and its unique index if they are missing.
Existing titles retain their content and primary keys. Population adopts unkeyed
rows separately. See [`test_mummy_title_seed_key.py`](../tests/test_mummy_title_seed_key.py).

## 0014_dynasty_seed_key

[`0014_dynasty_seed_key.py`](../migrations/0014_dynasty_seed_key.py) adds the nullable,
non-editable `Dynasty.seed_key` column and the frozen `unique_dynasty_seed_key` unique index
when missing. Existing primary keys and content remain unchanged; the population command
adopts legacy rows by original name. Missing models, fields and tables are skipped;
reruns and reversal leave the schema intact. Tests in
[`test_dynasty_seed_key.py`](../tests/test_dynasty_seed_key.py) cover legacy schema,
existing columns, uniqueness, multiple NULL keys and later removal of model constraints.

## 0015_ritual_lore_keys

[`0015_ritual_lore_keys.py`](../migrations/0015_ritual_lore_keys.py) converts
`Ritual.secondary_lore_requirements` entries from database-local `lore_id` values to
stable `Lore.property_name` keys. New-format entries are unchanged. Unresolvable
IDs are retained and logged for repair, never silently removed. Model, field,
table and column guards make it safe after later renames; reversal retains keys.
Tests in [`test_ritual_lore_keys.py`](../tests/test_ritual_lore_keys.py) cover mixed
formats, reruns, dangling IDs and missing schema.

This data conversion cannot recover requirements the old DPG loader never saved.
Reload the ritual catalogue after migration as described in
[seed data](../../docs/getting-started/seed-data.md#repairing-existing-demon-ritual-data).

## 0016_chantry_background_rating_checks

[`0016_chantry_background_rating_checks.py`](../migrations/0016_chantry_background_rating_checks.py)
enforces an inclusive rating range of 0–5 and at most one linked object on
`locations.ChantryBackgroundRating`. On recognized legacy schemas, ratings below 0
become 0 and ratings above 5 become 5. When a row has both links, the repair keeps
`linked_location` and clears `linked_character`. It preserves the rating row
and both linked objects.

SQLite applies the new checks in one guarded table rebuild. PostgreSQL replaces
the old check by name after verifying its definition. When `0016` applies the
checks directly, both paths preserve a custom predicate under the legacy name.
Reversing the migration keeps the repairs and new checks. See
[`test_chantry_background_rating_checks.py`](../tests/test_chantry_background_rating_checks.py)
for the SQLite migration tests and mocked PostgreSQL statement-order tests.

### Clean legacy data before host-generated migrations

An affected host can have a generated `locations` migration that adds the checks
before `tg_schema.0016` runs. Existing out-of-range ratings or rows with both links
can make that migration fail. For an affected pre-0016 database, back it up, stop
writers, and pull the release before running this data-only repair. Run the command
from the deployed virtual environment with the settings for the database you intend
to upgrade.

The repair can clamp an existing `rating` column on schemas that predate
[migration 0002](#0002_chantry_rating_linked_object). It repairs dual links when
both linked-object columns exist.

```bash
python manage.py shell <<'PY'
from importlib import import_module

from django.db import connection

repair_chantry_background_ratings = import_module(
    "tg_schema.migrations.0016_chantry_background_rating_checks"
).repair_chantry_background_ratings
with connection.schema_editor() as editor:
    repair_chantry_background_ratings(editor)
PY
```

Then run `python manage.py makemigrations` and `python manage.py migrate` as usual.

## 0017_profile_text_not_null

[`0017_profile_text_not_null.py`](../migrations/0017_profile_text_not_null.py)
converts existing `NULL` values in `accounts.Profile.lines` and `veils` to empty
strings and requires both columns to be `NOT NULL`. Existing text is preserved.

On SQLite, the migration checks the table layout and related schema objects
before rebuilding the table once. It preserves the existing primary-key
sequence. On PostgreSQL, it locks the table and backfills `NULL` values before
enforcing `NOT NULL` in the same transaction.

The migration skips missing models, tables, or target columns, relocated or
incompatible fields, and unsupported backends. It also skips when both columns
are already `NOT NULL`, including on fresh databases and hosts whose generated
`accounts` migrations apply the change first. A generated SQLite migration uses
Django's ordinary table rebuild, while the compatibility checks and sequence
restoration apply when 0017 rebuilds the table. See
[`test_profile_text_not_null.py`](../tests/test_profile_text_not_null.py).

## See also

- [Writing a migration](writing-a-migration.md)
- [Schema migrations](../../docs/architecture/schema-migrations.md)
- [Changing the schema](../../docs/guides/changing-the-schema.md)
- [game app](../../game/README.md)
- [`tg_schema/schema.py`](../schema.py)
