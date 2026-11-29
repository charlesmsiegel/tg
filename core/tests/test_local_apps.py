from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType

from django.apps import AppConfig, apps
from django.test import SimpleTestCase, override_settings

from core.local_apps import project_app_configs
from scripts import screenshot_settings, template_similarity
from tg.settings.base import local_apps_without_migrations


class ProjectAppTests(SimpleTestCase):
    def test_filter_matches_package_path_even_inside_a_project_virtualenv(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            local_package = ModuleType("project.feature")
            local_package.__path__ = [str(root / "project" / "feature")]
            local = AppConfig(local_package.__name__, local_package)
            dependency_package = ModuleType("dependency")
            dependency_package.__path__ = [
                str(root / ".venv" / "lib" / "site-packages" / "dependency")
            ]
            dependency = AppConfig(dependency_package.__name__, dependency_package)

            self.assertEqual(project_app_configs([dependency, local], root), (local,))

    @override_settings(INSTALLED_APPS=["core.tests"])
    def test_template_scan_tracks_installed_apps(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            included = root / "core" / "tests" / "templates" / "page.html"
            uninstalled = root / "core" / "templates" / "uninstalled.html"
            generated = root / "core" / "tests" / "templates" / "docs" / "generated.html"
            for path in (included, uninstalled, generated):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("template", encoding="utf-8")

            self.assertEqual(template_similarity.collect(root), [included])

    def test_screenshot_settings_keep_guarded_migrations(self):
        self.assertNotIn("tg_schema", screenshot_settings.MIGRATION_MODULES)
        self.assertEqual(
            screenshot_settings.MIGRATION_MODULES,
            local_apps_without_migrations(screenshot_settings.BASE_DIR, apps.get_app_configs()),
        )
