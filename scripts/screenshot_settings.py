"""Settings for template screenshot captures on a throwaway SQLite database.

The capture command selects development settings and sets ``TG_SCREENSHOT_DB``.
Hide the debug toolbar and reduce logging so fixtures show application markup.
"""

import os
from copy import deepcopy
from pathlib import Path

from django.apps import AppConfig

from tg.settings import *  # noqa: F403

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
_project_apps = [
    app
    for app in map(AppConfig.create, INSTALLED_APPS)  # noqa: F405
    if Path(app.path).resolve() == BASE_DIR.joinpath(*app.name.split("."))  # noqa: F405
]
LOGGING = deepcopy(LOGGING)  # noqa: F405
_quiet_loggers = {"tg", "django", "django.db.backends"} | {app.name for app in _project_apps}
for _name in _quiet_loggers & LOGGING["loggers"].keys():
    LOGGING["loggers"][_name]["level"] = "WARNING"
LOGGING["loggers"]["daphne.server"] = {
    "handlers": ["console"],
    "level": "INFO",
    "propagate": False,
}

# Build the fixture schema from current models and still apply the guarded chain.
MIGRATION_MODULES = {app.label: None for app in _project_apps if app.label != "tg_schema"}
