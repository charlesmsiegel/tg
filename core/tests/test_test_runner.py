"""Test migration policy for checkout apps and the project's Django runner."""

import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from textwrap import dedent
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.test import SimpleTestCase, override_settings
from django.test.runner import DiscoverRunner

from tg.settings import base
from tg.test_runner import LocalMigrationTestRunner


class LocalMigrationPolicyTests(SimpleTestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.checkout = Path(directory.name) / "checkout"
        self.configs = [
            self.app(self.checkout, "clean", "__init__.py", label="clean_app"),
            self.app(self.checkout, "stale", "__init__.py", "0001_old.py"),
            self.app(self.checkout, "tg_schema", "__init__.py"),
            self.app(self.checkout, "no_migrations"),
            self.app(self.checkout.parent / "external", "external_app", "__init__.py"),
            self.app(self.checkout / ".venv" / "site-packages", "dependency", "__init__.py"),
        ]

    def app(self, root, name, *files, label=None):
        path = root / name
        path.mkdir(parents=True)
        if files:
            migrations = path / "migrations"
            migrations.mkdir()
            for filename in files:
                (migrations / filename).touch()
        return SimpleNamespace(name=name, label=label or name, path=str(path))

    def test_shared_policy_only_disables_empty_local_migrations_packages(self):
        with self.assertLogs("tg.settings.base", level="WARNING") as logs:
            modules = base.local_apps_without_migrations(self.checkout, self.configs)

        self.assertEqual(modules, {"clean_app": None})
        self.assertEqual(len(logs.output), 1)
        self.assertIn("stale", logs.output[0])
        self.assertIn("0001_old.py", logs.output[0])

    def test_runner_merges_policy_without_mutating_configured_migration_paths(self):
        configured = {"stale": "production_migrations.stale", "tg_schema": "tg_schema.migrations"}
        before = configured.copy()
        with (
            override_settings(BASE_DIR=self.checkout, MIGRATION_MODULES=configured),
            patch("tg.test_runner.apps.get_app_configs", return_value=self.configs),
            patch.object(
                DiscoverRunner,
                "setup_databases",
                side_effect=lambda **kw: settings.MIGRATION_MODULES,
            ) as setup_databases,
        ):
            modules = LocalMigrationTestRunner().setup_databases(aliases={"default"})

        self.assertEqual(modules, {**before, "clean_app": None})
        self.assertEqual(configured, before)
        setup_databases.assert_called_once_with(aliases={"default"})


class PytestSettingsImportTests(SimpleTestCase):
    def test_local_migration_policy_waits_for_django_app_loading(self):
        script = dedent(
            """
            import importlib
            import sys
            from pathlib import Path

            import django
            from django.apps import apps
            from django.test.runner import DiscoverRunner
            from django.test.utils import get_runner

            settings = importlib.import_module("tg.settings.test")
            assert "game.apps" not in sys.modules, "Test settings eagerly imported game.apps"

            django.setup()
            assert get_runner(settings) is DiscoverRunner, settings.TEST_RUNNER
            migrations = Path(apps.get_app_config("game").path) / "migrations"
            generated = any(
                path.is_file() and path.name != "__init__.py" for path in migrations.glob("*.py")
            )
            modules = settings.MIGRATION_MODULES
            if migrations.is_dir() and not generated:
                assert "game" in modules and modules["game"] is None, modules
            else:
                assert "game" not in modules, modules
            assert "tg_schema" not in modules, modules
            """
        )
        result = subprocess.run(
            [sys.executable, "-B", "-c", script],
            cwd=settings.BASE_DIR,
            env={
                **os.environ,
                "DJANGO_ENVIRONMENT": "development",
                "DJANGO_SETTINGS_MODULE": "tg.settings.test",
            },
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
