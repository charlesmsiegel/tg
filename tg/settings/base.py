"""
Django base settings for tg project.

This file contains settings common to all environments.
Environment-specific settings are in development.py and production.py.
"""

import logging
import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

from core.local_apps import project_app_configs

# tg/settings/__init__.py loads the .env file before it chooses the settings module.

logger = logging.getLogger(__name__)


def env_list(name, default=""):
    """A comma-separated environment variable as a list, spaces and empty items dropped."""
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]


def env_bool(name: str, default: bool) -> bool:
    """Read a case-insensitive boolean from the environment."""
    value = os.environ.get(name)
    if value is None:
        return default
    value = value.strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise ImproperlyConfigured(f"{name} must be one of 1/0, true/false, yes/no, or on/off.")


def env_int(name: str, default: int) -> int:
    """Read an integer from the environment and identify invalid settings by name."""
    value = os.environ.get(name)
    if value is None:
        return default
    try:
        return int(value)
    except ValueError:
        raise ImproperlyConfigured(f"{name} must be an integer.") from None


def local_apps_without_migrations(base_dir, app_configs):
    """Let test databases sync project apps with empty migration packages."""
    migration_modules = {}
    for app in project_app_configs(app_configs, base_dir):
        migrations = Path(app.path) / "migrations"
        if app.label == "tg_schema" or not migrations.is_dir():
            continue
        generated = sorted(
            path.name
            for path in migrations.glob("*.py")
            if path.name != "__init__.py" and path.is_file()
        )
        if generated:
            logger.warning(
                "Using existing local migrations for %s (%s).",
                app.label,
                ", ".join(generated),
            )
        else:
            migration_modules[app.label] = None
    return migration_modules


# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent.parent

# Application definition

INSTALLED_APPS = [
    "daphne",  # Must be before django.contrib.staticfiles for ASGI
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "channels",
    "accounts",
    "characters",
    "game",
    "tg_schema",
    "items",
    "locations",
    "polymorphic",
    "core",
    "widgets",  # Reusable form widgets
    "django.contrib.humanize",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "core.middleware.authorization.AuthorizationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "core.middleware.auth_error_handler.AuthErrorHandlerMiddleware",
]

ROOT_URLCONF = "tg.urls"
TEST_RUNNER = "tg.test_runner.LocalMigrationTestRunner"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "core.context_processors.all_chronicles",
                "accounts.context_processors.theme_context",
                "accounts.context_processors.notification_count",
            ],
        },
    },
]

WSGI_APPLICATION = "tg.wsgi.application"
ASGI_APPLICATION = "tg.asgi.application"


# Database
# https://docs.djangoproject.com/en/5.0/ref/settings/#databases

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
        "TEST": {"NAME": BASE_DIR / "db_test.sqlite3"},
        "ATOMIC_REQUESTS": True,  # Wrap each request in a transaction
    }
}

# Upload Size Limits
# ==================
# Limit upload sizes to prevent denial-of-service attacks
DATA_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024  # 5 MB
FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024  # 5 MB
# Largest image a user may upload (core.validators.validate_image_upload_size).
MAX_IMAGE_UPLOAD_SIZE = 5 * 1024 * 1024  # 5 MB


# Password validation
# https://docs.djangoproject.com/en/5.0/ref/settings/#auth-password-validators

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]


# Internationalization
# https://docs.djangoproject.com/en/5.0/topics/i18n/

LANGUAGE_CODE = "en-us"

TIME_ZONE = "America/Los_Angeles"

USE_I18N = True

USE_TZ = True


# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/5.0/howto/static-files/

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "collected_static"
STATICFILES_DIRS = [BASE_DIR / "source_static"]

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "core:home"
LOGOUT_REDIRECT_URL = "core:home"

# Throttle for POSTs to log in, sign up and password reset (accounts.throttle): at most
# AUTH_THROTTLE_LIMIT per client address (and username or email) per window of
# AUTH_THROTTLE_WINDOW seconds; further posts get 429 until the window ends.
AUTH_THROTTLE_LIMIT = env_int("AUTH_THROTTLE_LIMIT", 10)
# Log in and password reset also cap all posts from one address, whatever account they
# name, so rotating usernames or emails does not get past the limit.
AUTH_THROTTLE_CLIENT_LIMIT = env_int("AUTH_THROTTLE_CLIENT_LIMIT", 50)
AUTH_THROTTLE_WINDOW = env_int("AUTH_THROTTLE_WINDOW", 300)

# Email Configuration
# ====================
# Production email settings (configure via environment variables)
EMAIL_BACKEND = os.environ.get("EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend")
EMAIL_HOST = os.environ.get("EMAIL_HOST", "localhost")
EMAIL_PORT = env_int("EMAIL_PORT", 25)
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", False)
EMAIL_USE_SSL = env_bool("EMAIL_USE_SSL", False)
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
EMAIL_TIMEOUT = env_int("EMAIL_TIMEOUT", 30)

# Default sender for password resets and other system emails
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "noreply@tellurian-games.com")
SERVER_EMAIL = os.environ.get("SERVER_EMAIL", DEFAULT_FROM_EMAIL)

# Password reset token expiration (in seconds, default 1 hour = 3600)
# Reduced from 3 days for improved security - password reset links should be used promptly
PASSWORD_RESET_TIMEOUT = env_int("PASSWORD_RESET_TIMEOUT", 3600)

# Default primary key field type
# https://docs.djangoproject.com/en/5.0/ref/settings/#default-auto-field

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

MEDIA_ROOT = os.path.join(BASE_DIR, "media")
MEDIA_URL = "/media/"

# Gameline Configuration
# ====================
# All registered game lines, including the umbrella and reference-only lines.
GAMELINES = {
    "wod": {
        "name": "World of Darkness",
        "app_name": "wod",
        "implemented": True,
        "umbrella": True,
    },
    "vtm": {
        "name": "Vampire: the Masquerade",
        "app_name": "vampire",
        "implemented": True,
    },
    "wta": {
        "name": "Werewolf: the Apocalypse",
        "app_name": "werewolf",
        "implemented": True,
    },
    "mta": {
        "name": "Mage: the Ascension",
        "app_name": "mage",
        "implemented": True,
    },
    "wto": {
        "name": "Wraith: the Oblivion",
        "app_name": "wraith",
        "implemented": True,
    },
    "ctd": {
        "name": "Changeling: the Dreaming",
        "app_name": "changeling",
        "implemented": True,
    },
    "dtf": {
        "name": "Demon: the Fallen",
        "app_name": "demon",
        "implemented": True,
    },
    "mtr": {
        "name": "Mummy: the Resurrection",
        "app_name": "mummy",
        "implemented": True,
    },
    "htr": {
        "name": "Hunter: the Reckoning",
        "app_name": "hunter",
        "implemented": True,
    },
    "orp": {
        "name": "Orpheus",
        "app_name": "orpheus",
        "implemented": False,
    },
}

# Model choices include every registered code.
GAMELINE_CHOICES = [(code, line["name"]) for code, line in GAMELINES.items()]
UMBRELLA_GAMELINE = next(code for code, line in GAMELINES.items() if line.get("umbrella"))
IMPLEMENTED_GAMELINES = [
    code for code, line in GAMELINES.items() if line["implemented"] and code != UMBRELLA_GAMELINE
]

# Logging Configuration
# ======================
# Comprehensive logging setup with per-app loggers and multiple handlers
# Environment-specific overrides are in development.py and production.py

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            "format": "[{levelname}] {asctime} {name} {module}.{funcName}:{lineno} - {message}",
            "style": "{",
            "datefmt": "%Y-%m-%d %H:%M:%S",
        },
        "simple": {
            "format": "[{levelname}] {name} - {message}",
            "style": "{",
        },
        "detailed": {
            "format": "[{levelname}] {asctime} [{process:d}:{thread:d}] {name} {pathname}:{lineno} - {message}",
            "style": "{",
            "datefmt": "%Y-%m-%d %H:%M:%S",
        },
    },
    "filters": {
        "require_debug_false": {
            "()": "django.utils.log.RequireDebugFalse",
        },
        "require_debug_true": {
            "()": "django.utils.log.RequireDebugTrue",
        },
    },
    "handlers": {
        # Console handler for all output (INFO and above)
        "console": {
            "level": "INFO",
            "class": "logging.StreamHandler",
            "formatter": "simple",
        },
        # Debug console handler (only in DEBUG mode)
        "console_debug": {
            "level": "INFO",
            "class": "logging.StreamHandler",
            "formatter": "verbose",
            "filters": ["require_debug_true"],
        },
        # General file handler for all logs
        "file": {
            "level": "DEBUG",
            "class": "logging.FileHandler",
            "filename": BASE_DIR / "logs" / "debug.log",
            "formatter": "verbose",
        },
        # Error file handler for ERROR and above
        "error_file": {
            "level": "ERROR",
            "class": "logging.FileHandler",
            "filename": BASE_DIR / "logs" / "error.log",
            "formatter": "detailed",
        },
        # Warning file handler for WARNING and above
        "warning_file": {
            "level": "WARNING",
            "class": "logging.FileHandler",
            "filename": BASE_DIR / "logs" / "warning.log",
            "formatter": "verbose",
        },
        # Null handler to suppress logs when needed
        "null": {
            "class": "logging.NullHandler",
        },
    },
    "loggers": {
        # Django core logger
        "django": {
            "handlers": ["console", "file"],
            "level": "INFO",
            "propagate": False,
        },
        # Django request logger (useful for debugging request/response issues)
        "django.request": {
            "handlers": ["error_file", "console"],
            "level": "ERROR",
            "propagate": False,
        },
        # Django database logger: SQL statements are logged at DEBUG, and only while DEBUG is
        # on. development.py prints them when DJANGO_LOG_SQL=True.
        "django.db.backends": {
            "handlers": ["null"],
            "level": "INFO",
            "propagate": False,
        },
        # Django security logger
        "django.security": {
            "handlers": ["error_file", "console"],
            "level": "WARNING",
            "propagate": False,
        },
        # Django template logger
        "django.template": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },
        # Root project logger
        "tg": {
            "handlers": ["console", "file", "error_file"],
            "level": "DEBUG",
            "propagate": False,
        },
        # Per-app loggers
        "accounts": {
            "handlers": ["console", "file", "error_file"],
            "level": "DEBUG",
            "propagate": False,
        },
        "characters": {
            "handlers": ["console", "file", "error_file"],
            "level": "DEBUG",
            "propagate": False,
        },
        "game": {
            "handlers": ["console", "file", "error_file"],
            "level": "DEBUG",
            "propagate": False,
        },
        "items": {
            "handlers": ["console", "file", "error_file"],
            "level": "DEBUG",
            "propagate": False,
        },
        "locations": {
            "handlers": ["console", "file", "error_file"],
            "level": "DEBUG",
            "propagate": False,
        },
        "core": {
            "handlers": ["console", "file", "error_file"],
            "level": "DEBUG",
            "propagate": False,
        },
        "tg_schema": {
            "handlers": ["console", "file", "error_file"],
            "level": "INFO",
            "propagate": False,
        },
    },
}
