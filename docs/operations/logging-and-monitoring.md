# Logging and monitoring

This page describes where the application writes logs in each environment, which loggers
the code uses, how error email reaches administrators, what to watch on a
production host, and the management commands that produce health and audit reports. It is
for operators, and for developers adding log calls.

## Logging configuration

[`Development settings`](../../tg/settings/development.py) and
[`production settings`](../../tg/settings/production.py) each build a fresh `LOGGING`
dictionary with a shared builder. The builder creates `logs/` under the repository root
before Django opens the handlers. The process needs permission to create the directory
if it is missing and write the files in it. The checkout retains `logs/.gitignore` to
exclude active files and rotation backups.

### Formatters

| Name | Format |
|------|--------|
| `simple` | `[LEVEL] logger - message` |
| `verbose` | `[LEVEL] time logger module.function:line - message` |
| `detailed` | `[LEVEL] time [process:thread] logger path:line - message` |

### Handlers

| Handler | Development | Production |
|---------|-------------|------------|
| `console` | stderr, `INFO`, `verbose` | stderr, `INFO`, `simple` |
| `console_sql` | stderr, `DEBUG`, `simple`, with `DJANGO_LOG_SQL` enabled and `DEBUG` true | — |
| `file` | `logs/debug.log`, `DEBUG`, `verbose`, 10 MiB with 5 backups | `logs/app.log`, `INFO`, `verbose`, 10 MiB with 10 backups |
| `error_file` | `logs/error.log`, `ERROR`, `detailed`, 10 MiB with 5 backups | `logs/error.log`, `ERROR`, `detailed`, 10 MiB with 10 backups |
| `warning_file` | — | `logs/warning.log`, `WARNING`, `verbose`, 5 MiB with 5 backups |
| `null` | discards | discards |
| `mail_admins` | — | emails `ADMINS` at `ERROR` and above while `DEBUG` is off |

All file handlers use `RotatingFileHandler`.

### Loggers

Every configured logger has `propagate: False`. The builder adds `tg` and each
installed app whose package lives in the project checkout. These are currently
`accounts`, `characters`, `core`, `game`, `items`, `locations`, `tg_schema`, and
`widgets`.

| Logger | Handlers | Level (dev) | Level (prod) |
|--------|----------|-------------|--------------|
| `django` | `console`, `file`, plus `mail_admins` in production | `INFO` | `WARNING` |
| `django.request` | `error_file`, `console`, plus `mail_admins` in production | `ERROR` | `ERROR` |
| `django.security` | `error_file`, `console` | `WARNING` | `WARNING` |
| `django.template` | `console` | `INFO` | `INFO` |
| `django.db.backends` | `null` by default, `console_sql` with `DJANGO_LOG_SQL` enabled in development | `INFO` (`DEBUG` with SQL logging enabled) | `INFO` |
| Project loggers | `console`, `file`, `error_file`, plus `warning_file` and `mail_admins` in production | `DEBUG` | `INFO` |

Consequences worth knowing:

- The `tg_schema` logger records missing live models and fields, and missing tables
  when guarded column additions skip them. Look in the console or the main file
  (`logs/debug.log` in development, `logs/app.log` in production).

- Django logs suspicious requests (for example a disallowed `Host` header) on
  `django.security.<ExceptionName>` at `ERROR`, so they reach `logs/error.log`. `django.request`
  logs 4xx responses at `WARNING`, below its `ERROR` level, so 403s and 404s are not recorded;
  5xx responses are.
- Development sends each project record at `INFO` and above to one verbose console handler.
- To log SQL statements in development, set `DJANGO_LOG_SQL=True`. The `console_sql` handler
  sends statements at `DEBUG` to the console while Django's `DEBUG` setting is true.
- `django.db.backends` also carries errors from `transaction.on_commit(..., robust=True)`
  callbacks (Django logs them on `django.db.backends.base`), and in production that logger
  goes to `null`. Code whose on-commit failures matter logs them itself: a failed scene-chat
  broadcast ([`game/scene_chat.py`](../../game/scene_chat.py)) is logged on
  `game.scene_chat`.
- Daphne's access log is separate and controlled by its `--access-log` option.
  The installed systemd service sends it to the journal.

### Loggers used in the code

Modules log with `logging.getLogger(__name__)`. The app logger handles records from
its modules, for example `game` handles `game.consumers`.

| Module | Level | What is logged |
|--------|-------|----------------|
| [`game/consumers.py`](../../game/consumers.py) | `INFO` | A user connected to or disconnected from a scene socket |
| [`game/consumers.py`](../../game/consumers.py) | `ERROR` (`exception`) | An unexpected error while handling a scene socket message |
| [`game/scene_chat.py`](../../game/scene_chat.py) | `ERROR` (`exception`) | A scene broadcast could not be sent to the channel layer |
| [`accounts/context_processors.py`](../../accounts/context_processors.py) | `WARNING` | The notification count for the nav could not be computed (the page renders with 0) |
| [`core/views/character_template.py`](../../core/views/character_template.py) | `ERROR` | Character template import failed; creating an NPC from a template failed |
| [`core/utils.py`](../../core/utils.py) | `ERROR` | A registered cleanup handler failed while retiring a character |
| [`core/models.py`](../../core/models.py) | `DEBUG` | An `Observer`'s target object could not be validated |
| [`core/management/commands/populate_gamedata.py`](../../core/management/commands/populate_gamedata.py) | `ERROR` | A `populate_db/` script failed |
| [`core/management/commands/import_chronicle.py`](../../core/management/commands/import_chronicle.py) | `ERROR` | A chronicle import rolled back |
| [`core/management/commands/archive_inactive_chronicles.py`](../../core/management/commands/archive_inactive_chronicles.py) | `ERROR` | Exporting a chronicle before archiving failed |

A failed scene broadcast does not fail the post or action that sent it.
`characters/views/mage/mage.py` creates a module logger but does not log.
Unhandled exceptions in views are logged by Django on `django.request` at `ERROR`, which is what
fills `logs/error.log` in normal operation.

Use `logging.getLogger(__name__)` in project modules so records reach the configured
app logger. Use `logger.exception(...)` or `exc_info=True` to include a traceback.

## Admins and error email

`production.py` builds `ADMINS` from `ADMIN_EMAILS` (comma-separated) and sets
`MANAGERS = ADMINS`. Each entry is a plain address, which becomes `("Admin", address)`, or
`Name <address>`, which becomes `("Name", address)`.

In production, Django's `mail_admins` handler (`django.utils.log.AdminEmailHandler`)
sends `ERROR` and higher from `django`, `django.request`, and every project logger to
`ADMINS` while `DEBUG` is off. This covers unhandled request errors and errors logged
by project code, including background operations. Messages include a traceback when
the record includes exception information. Mail is sent from `SERVER_EMAIL` through
`EMAIL_BACKEND`. Delivery requires a configured backend and a nonempty `ADMIN_EMAILS` list.

## What to monitor

The repository has no health-check URL, metrics endpoint or monitoring integration. Watch
these from outside:

| What | Why | How to notice a problem |
|------|-----|-------------------------|
| The ASGI process | Serves all HTTP and WebSocket traffic | HTTP probe of `/` (the public home page, `core:home`) |
| Redis | Cache, sessions and channel layer ([Deployment](deployment.md#redis)) | `redis-cli ping`; users suddenly logged out; scene chat stops updating live. Cache errors are suppressed (`IGNORE_EXCEPTIONS`), so the application logs do not show a Redis outage. |
| WebSockets through the proxy | Live scene chat | Open a scene page: the connection state shows in the page (`data-ws-state`). Handshake failures appear in the proxy and Daphne logs, not in `logs/`. |
| Disk: `db.sqlite3` and its directory | SQLite needs space for the database and its journal | Free space on the volume; write errors in `logs/error.log` |
| Disk: `logs/` | With backups, production rotation uses about 110 MiB each for `app.log` and `error.log` and 30 MiB for `warning.log`. Development uses about 60 MiB each for `debug.log` and `error.log` | Directory size |
| Disk: `media/` | Uploaded images accumulate | Directory size |
| `logs/error.log` | Unhandled exceptions from views (`django.request`) and app errors | New entries |

`RotatingFileHandler` is not safe for several processes writing the same file. If you run
more than one ASGI process, expect occasional lost or misplaced records around a rotation, or
send logs to the console and let your process manager collect them.

## Health and audit commands

These management commands are read-only unless a flag says otherwise. They print to stdout
and can run from cron. The complete option lists are in the
[management commands reference](../reference/management-commands.md).

| Command | Reports | Writes |
|---------|---------|--------|
| `monitor_validation` | Counts of characters with negative XP, invalid status, attributes outside 1–10, abilities outside 0–10, temporary Willpower above permanent; XP spending request totals and approval rate; finished scenes awaiting XP in the last `--period` hours (default 24); character status breakdown. Computes a 0–100 health score (`degraded` below 90). `--json` gives machine-readable output. | Nothing. `--alert` only prints an extra alert block when degraded; it sends nothing. The exit status is 0 either way. |
| `validate_data_integrity` | Negative XP, invalid status, attribute and ability ranges, Willpower constraints, age and apparent age ranges, duplicate `STRelationship` rows; counts of scenes with and awaiting XP | Only with `--fix`, which clamps or nulls out-of-range values (mostly bulk `update()`, bypassing model validation), resets invalid status to `Un`, and deletes duplicate `STRelationship` rows keeping the first |
| `validate_character_data` | Attribute bounds, negative XP balance, more than 20 pending XP spends, required fields for the character's status, status consistency; `--status`, `--chronicle` | Only with `--fix`, which sets negative attributes to 1 |
| `audit_user_permissions` | Chronicles and their storytellers, `STRelationship` rows without a chronicle; with `--check-profiles`, how many profiles set lines, veils and Discord ID | A CSV file only with `--export FILE` |
| `audit_xp_spending` | For submitted and approved characters: the unspent `xp` balance, which already has approved and pending `XPSpendingRequest` costs taken out (negative balance, pending spends older than `--pending-days` (default 30), unusually many spends); unapproved and orphaned weekly and story XP requests. | A CSV file only with `--export FILE` |
| `generate_st_report` | Per chronicle: storytellers, submitted characters, pending images, pending freebies, pending weekly XP requests, open scenes, character status counts. `--st-username` or `--chronicle` narrows it. | A file only with `--output FILE` |
| `generate_chronicle_summary <chronicle_id>` | A summary and statistics for one chronicle, as `text`, `html` or `markdown` | A file only with `--output FILE` |
| `find_duplicate_objects` | Characters, items, locations or effects sharing a name; `--export FILE` writes CSV | **Deletes** with `--auto-merge` or `--delete-empty`; see [Maintenance](maintenance.md#data-maintenance-commands) |
| `archive_inactive_chronicles --list-only` | Chronicles whose newest scene date is older than `--days` (default 90), or that have no dated scene, and that also have no open scene or no submitted or approved character | Nothing with `--list-only`; see [Maintenance](maintenance.md#data-maintenance-commands) for the other flags |

## See also

- [Deployment](deployment.md)
- [Maintenance](maintenance.md)
- [Security](security.md)
- [Management commands reference](../reference/management-commands.md)
- [Settings reference](../reference/settings.md)
