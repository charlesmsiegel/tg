# Settings modules

This page explains how the project's Django settings are organised: how the settings
module is chosen, what the base, environment and test settings provide, which
environment variables they read, and the behaviours that commonly cause surprises. It is for
developers running the project and operators deploying it. The complete table of
settings and variables is the [settings reference](../../docs/reference/settings.md).

## How the module is chosen

Every entry point sets `DJANGO_SETTINGS_MODULE=tg.settings` if it is not already set
(`manage.py`, `tg/asgi.py`, `tg/wsgi.py`). `tg.settings` is a package whose
[`__init__.py`](../settings/__init__.py) loads the `.env` file, then looks up `DJANGO_ENVIRONMENT` case-insensitively in
`ENVIRONMENTS` and exposes the selected module's uppercase Django settings.

| `DJANGO_ENVIRONMENT` | Result |
|----------------------|--------|
| unset or `development` | Settings from [development.py](../settings/development.py) |
| `production` | Settings from [production.py](../settings/production.py) |
| anything else, including an empty string | `ImproperlyConfigured` at startup |

Both environment modules begin with `from .base import *` and then override or extend
what they need. For pytest, select `tg.settings.test`, which extends development
settings with the same migration policy as `manage.py test` and keeps `tg_schema`
enabled.
[Testing with pytest](../../docs/development/testing.md#pytest).

```bash
export DJANGO_ENVIRONMENT=production   # or a DJANGO_ENVIRONMENT=production line in .env
```

### `.env` files

[`__init__.py`](../settings/__init__.py) calls `python-dotenv`'s `load_dotenv()` on the
`.env` file at the repository root (see [`.env.example`](../../.env.example)) before it
reads anything, so every variable, `DJANGO_ENVIRONMENT` included, may be set there. It
does not override variables that are already set, so the real environment wins over
`.env`.

## `base.py`

Settings shared by both environments. The main groups:

| Group | Settings |
|-------|----------|
| Paths | `BASE_DIR` (the repository root) |
| Apps | `INSTALLED_APPS`: `daphne` first (its `runserver` serves ASGI), Django contrib apps, `channels`, the project apps, `polymorphic`, `django.contrib.humanize` |
| Request pipeline | `MIDDLEWARE` including `core.middleware.authorization.AuthorizationMiddleware` right after `AuthenticationMiddleware` and `core.middleware.auth_error_handler.AuthErrorHandlerMiddleware` last; `ROOT_URLCONF = "tg.urls"`; `WSGI_APPLICATION`, `ASGI_APPLICATION` |
| Templates | `DjangoTemplates` with `APP_DIRS = True` and the context processors `core.context_processors.all_chronicles`, `accounts.context_processors.theme_context`, `accounts.context_processors.notification_count` |
| Database | SQLite at `BASE_DIR / "db.sqlite3"`, test database `db_test.sqlite3`, `ATOMIC_REQUESTS = True` (each request runs in a transaction) |
| Uploads | `DATA_UPLOAD_MAX_MEMORY_SIZE` and `FILE_UPLOAD_MAX_MEMORY_SIZE` 5 MB; `MAX_IMAGE_UPLOAD_SIZE` 5 MB (largest image upload) |
| Static and media | `STATIC_URL = "static/"`, `STATIC_ROOT = collected_static/`, `STATICFILES_DIRS = [source_static/]`, `MEDIA_ROOT = media/`, `MEDIA_URL = "/media/"` |
| Auth | `LOGIN_URL = "login"`, `LOGIN_REDIRECT_URL` and `LOGOUT_REDIRECT_URL` `"core:home"`, four password validators, `PASSWORD_RESET_TIMEOUT` (default 3600 s), `AUTH_THROTTLE_LIMIT` / `AUTH_THROTTLE_CLIENT_LIMIT` / `AUTH_THROTTLE_WINDOW` (10 posts per account, 50 per address, per 300 s to log in, sign up, password reset) |
| E-mail | `EMAIL_BACKEND` (default console), `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USE_TLS`, `EMAIL_USE_SSL`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `EMAIL_TIMEOUT`, `DEFAULT_FROM_EMAIL`, `SERVER_EMAIL`, all from the environment |
| Gamelines | `GAMELINES` maps codes to `name`, `app_name`, `implemented`, and the optional `umbrella` marker. `GAMELINE_CHOICES`, `IMPLEMENTED_GAMELINES`, and `UMBRELLA_GAMELINE` are derived from it. |
| Logging | Shared configuration inputs for the development and production logging builder |
| Tests | `TEST_RUNNER = "tg.test_runner.LocalMigrationTestRunner"` |
| Other | `LANGUAGE_CODE = "en-us"`, `TIME_ZONE = "America/Los_Angeles"`, `USE_TZ = True`, `DEFAULT_AUTO_FIELD = BigAutoField` |

The environment modules supply `SECRET_KEY`, `DEBUG`, `ALLOWED_HOSTS`, `CACHES`
and `CHANNEL_LAYERS`. Django reports `game.E001` when the default channel layer
has no backend configured for scene chat. [Scene chat settings check](../../game/checks.py).

The registry contains eight implemented game lines. It also marks World of Darkness as
the umbrella and registers Orpheus for reference data. `IMPLEMENTED_GAMELINES` lists the
eight specific codes in registry order for view filters; `GAMELINE_CHOICES` includes all
registered codes for model fields. Read gameline data from settings.

```python
from django.conf import settings

name = settings.GAMELINES.get(code, {}).get("name", code)
gameline = models.CharField(
    max_length=3, choices=settings.GAMELINE_CHOICES, default=settings.UMBRELLA_GAMELINE
)
```

## `development.py`

- `SECRET_KEY` from the environment, with an insecure fallback.
- `DEBUG = True`; `ALLOWED_HOSTS` from `DJANGO_ALLOWED_HOSTS` (default
  `localhost,127.0.0.1`).
- `EMAIL_BACKEND` forced to the console backend, whatever the environment says.
- If `debug_toolbar` can be imported: adds it to `INSTALLED_APPS` and its middleware
  first, sets `INTERNAL_IPS`, and shows the toolbar only to signed-in staff or superusers
  (`show_toolbar_callback`).
- Project loggers run at `DEBUG`. They write to rotating `logs/debug.log` and
  `logs/error.log` files and send `INFO` and higher to one verbose console handler.
  Set `DJANGO_LOG_SQL=True` to also send SQL queries to the console.
- `CACHES`: `LocMemCache`, 5-minute default timeout, 1000 entries.
- `CHANNEL_LAYERS`: `channels.layers.InMemoryChannelLayer` for local, single-process use.

## `production.py`

- `SECRET_KEY` from the environment: a missing or empty key fails with
  `ImproperlyConfigured` at startup.
- `DEBUG = False`. A missing or empty `DJANGO_ALLOWED_HOSTS` list raises
  `ImproperlyConfigured`. `env_list()` from `base.py` splits `DJANGO_ALLOWED_HOSTS`,
  `CSRF_TRUSTED_ORIGINS`, and `ADMIN_EMAILS`, trims spaces, and drops empty items.
- `SECURE_SSL_REDIRECT` defaults on. The trusted TLS proxy must discard any
  client-supplied `X-Forwarded-Proto` and set it to the original request scheme on
  every request. Django reads it through `SECURE_PROXY_SSL_HEADER`. HSTS defaults
  to one year with subdomains and preload enabled. Production also sets secure
  session and CSRF cookies, `X_FRAME_OPTIONS = "DENY"`,
  `SECURE_CONTENT_TYPE_NOSNIFF`, and `SECURE_REFERRER_POLICY = "same-origin"`.
  [Reverse proxy requirements](../../docs/operations/deployment.md#reverse-proxy-requirements).
- CSRF: `CSRF_COOKIE_SAMESITE = "Strict"`, `CSRF_TRUSTED_ORIGINS` from the environment.
- Sessions: stored in the cache (`SESSION_ENGINE = "django.contrib.sessions.backends.cache"`),
  `SESSION_COOKIE_AGE` (default two weeks), `SESSION_EXPIRE_AT_BROWSER_CLOSE`.
- Database defaults to the base SQLite configuration. `DB_ENGINE` selects a production
  backend. A non-SQLite backend requires `DB_NAME` and accepts `DB_USER`, `DB_PASSWORD`,
  `DB_HOST`, and `DB_PORT`. PostgreSQL also gets `DB_SSLMODE` (`require` when unset or
  blank) and requires the optional Psycopg driver. Other backends get the common
  connection fields. Production keeps `ATOMIC_REQUESTS = True` and takes `CONN_MAX_AGE` from
  `DB_CONN_MAX_AGE` (default 600). See [Deployment](../../docs/operations/deployment.md#database).
- Static files: `ManifestStaticFilesStorage` (content-hashed names; run `collectstatic`).
- Cache: Redis through `django_redis` at `REDIS_URL` (default
  `redis://127.0.0.1:6379/1`), key prefix `tg`, `IGNORE_EXCEPTIONS = True` so a Redis
  outage does not raise.
- Channel layer: `channels_redis` at `REDIS_URL` (default database 0).
- Logging rotates `logs/app.log`, `logs/error.log`, and `logs/warning.log`.
  Project loggers run at `INFO`. The `mail_admins` handler sends `ERROR` and higher
  from Django's `django` and `django.request` loggers and all project loggers to `ADMINS`.
- `ADMINS` and `MANAGERS` from `ADMIN_EMAILS` (comma-separated). Each entry is
  `address` or `Name <address>`; a plain address becomes `("Admin", address)`.
- Template loaders: not set. With `DEBUG = False` Django wraps the filesystem and
  app-directories loaders in the cached loader itself. (Setting `loaders` beside
  `APP_DIRS = True` raises `ImproperlyConfigured`.)

Each environment builds a fresh `LOGGING` dictionary for `tg` and the local app
packages in `INSTALLED_APPS`. The builder creates `logs/` under `BASE_DIR` before
Django opens the files. The running user needs permission to create it if missing
and write its files. See [Logging and monitoring](../../docs/operations/logging-and-monitoring.md).

## Environment variables

| Variable | Read by | Default |
|----------|---------|---------|
| `DJANGO_ENVIRONMENT` | `__init__.py` (after loading `.env`) | `development` |
| `SECRET_KEY` | development (optional), production (required) | insecure key in development |
| `DJANGO_ALLOWED_HOSTS` | both | `localhost,127.0.0.1` in development; required in production |
| `EMAIL_BACKEND`, `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USE_TLS`, `EMAIL_USE_SSL`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `EMAIL_TIMEOUT`, `DEFAULT_FROM_EMAIL`, `SERVER_EMAIL`, `PASSWORD_RESET_TIMEOUT`, `AUTH_THROTTLE_LIMIT`, `AUTH_THROTTLE_CLIENT_LIMIT`, `AUTH_THROTTLE_WINDOW` | base | see `base.py` |
| `SECURE_SSL_REDIRECT`, `SECURE_HSTS_SECONDS`, `SECURE_HSTS_INCLUDE_SUBDOMAINS`, `SECURE_HSTS_PRELOAD`, `CSRF_TRUSTED_ORIGINS`, `SESSION_COOKIE_AGE`, `SESSION_EXPIRE_AT_BROWSER_CLOSE`, `DB_CONN_MAX_AGE`, `ADMIN_EMAILS`, `REDIS_URL` | production | see `production.py` |
| `DB_ENGINE` | production | `django.db.backends.sqlite3` |
| `DB_NAME` | production for non-SQLite | required |
| `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT` | production for non-SQLite | empty |
| `DB_SSLMODE` | production for PostgreSQL | `require` when unset or blank |
| `DJANGO_LOG_SQL` | development | `False` |

Use `1`, `true`, `yes`, or `on` to enable a boolean setting and `0`, `false`, `no`, or `off`
to disable it.
Boolean parsing ignores case and surrounding whitespace. Defaults apply only to unset
variables. Invalid or empty boolean and integer values raise `ImproperlyConfigured`
at startup. The [settings reference](../../docs/reference/settings.md) lists each default.

## See also

- [Settings reference](../../docs/reference/settings.md)
- [Configuration](../../docs/getting-started/configuration.md)
- [Deployment](../../docs/operations/deployment.md)
- [Logging and monitoring](../../docs/operations/logging-and-monitoring.md)
- [`tg/settings/`](../settings/)
