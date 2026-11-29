"""Development settings with the test database migration policy for pytest."""

from django.apps import AppConfig

from .base import local_apps_without_migrations
from .development import *  # noqa: F401, F403

MIGRATION_MODULES = local_apps_without_migrations(
    BASE_DIR, map(AppConfig.create, INSTALLED_APPS)  # noqa: F405
)
