"""Test database setup for local apps without migration files."""

from django.apps import apps
from django.conf import settings
from django.test.runner import DiscoverRunner

from tg.settings.base import local_apps_without_migrations


class LocalMigrationTestRunner(DiscoverRunner):
    """Apply the project's migration policy when creating Django test databases."""

    def setup_databases(self, **kwargs):
        migration_modules = dict(getattr(settings, "MIGRATION_MODULES", {}))
        migration_modules.update(
            local_apps_without_migrations(settings.BASE_DIR, apps.get_app_configs())
        )
        settings.MIGRATION_MODULES = migration_modules
        return super().setup_databases(**kwargs)
