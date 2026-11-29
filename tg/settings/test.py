"""Development settings with the test database migration policy for pytest."""

from django.apps import apps
from django.utils.functional import SimpleLazyObject

from .base import local_apps_without_migrations
from .development import *  # noqa: F401, F403

# Resolve app configs lazily so importing settings leaves the registry untouched.
MIGRATION_MODULES = SimpleLazyObject(
    lambda: local_apps_without_migrations(BASE_DIR, apps.get_app_configs())  # noqa: F405
)

# Django's test command can use the mapping directly with these settings.
TEST_RUNNER = "django.test.runner.DiscoverRunner"
