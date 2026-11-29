"""Settings for template screenshot captures on a throwaway SQLite database.

The capture command selects development settings and sets ``TG_SCREENSHOT_DB``.
Hide the debug toolbar and reduce logging so fixtures show application markup.
"""

import os
from copy import deepcopy

from django.apps import AppConfig

from core.local_apps import project_app_configs
from tg.settings import *  # noqa: F403
from tg.settings.base import local_apps_without_migrations

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": os.environ.get("TG_SCREENSHOT_DB", "/tmp/tg-screenshots.sqlite3"),
        "ATOMIC_REQUESTS": True,
    }
}
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
DEBUG_TOOLBAR_CONFIG = {"SHOW_TOOLBAR_CALLBACK": lambda request: False}
ALLOWED_HOSTS = ["127.0.0.1"]
_project_apps = project_app_configs(map(AppConfig.create, INSTALLED_APPS), BASE_DIR)  # noqa: F405
LOGGING = deepcopy(LOGGING)  # noqa: F405
_quiet_loggers = {"tg", "django", "django.db.backends"} | {app.name for app in _project_apps}
for _name in _quiet_loggers & LOGGING["loggers"].keys():
    LOGGING["loggers"][_name]["level"] = "WARNING"
LOGGING["loggers"]["daphne.server"] = {
    "handlers": ["console"],
    "level": "INFO",
    "propagate": False,
}

# Use the same migration policy as the other test databases.
MIGRATION_MODULES = local_apps_without_migrations(BASE_DIR, _project_apps)  # noqa: F405
