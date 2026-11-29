"""Tests for Django settings configuration."""

import importlib
import json
import os
import subprocess
import sys
from copy import deepcopy
from importlib.util import resolve_name
from pathlib import Path
from tempfile import TemporaryDirectory
from textwrap import dedent
from unittest.mock import patch

from django.apps import AppConfig
from django.conf import settings
from django.core.checks import run_checks
from django.core.exceptions import ImproperlyConfigured
from django.template.backends.django import DjangoTemplates
from django.template.loaders.cached import Loader as CachedLoader
from django.test import SimpleTestCase, TestCase, override_settings

import tg
from core.local_apps import project_app_configs

PRODUCTION_ENV = {
    "DJANGO_ENVIRONMENT": "production",
    "SECRET_KEY": "test-secret-key-" + "x" * 40,
    "DJANGO_ALLOWED_HOSTS": "example.com",
}


def load_settings(env, dotenv=None, *, module_name="tg.settings"):
    """Import the settings module afresh under ``env`` and return it.

    ``env`` patches the process environment; a ``None`` value removes the
    variable. ``dotenv`` stands in for the ``.env`` file (so a developer's own
    file cannot change the result) and is recorded in ``load_settings.dotenv_paths``.
    The live settings modules are put back afterwards, so nothing leaks into the
    running test process.
    """
    saved_package = importlib.import_module("tg.settings")
    settings_modules = (
        "tg.settings",
        "tg.settings.base",
        *(resolve_name(path, "tg.settings") for path in saved_package.ENVIRONMENTS.values()),
    )
    saved = {name: sys.modules.pop(name) for name in settings_modules if name in sys.modules}
    load_settings.dotenv_paths = []

    def fake_load_dotenv(dotenv_path=None, **kwargs):
        load_settings.dotenv_paths.append(dotenv_path)
        for key, value in (dotenv or {}).items():
            os.environ.setdefault(key, value)
        return bool(dotenv)

    try:
        test_env = {key: value for key, value in env.items() if value is not None}
        with (
            patch.dict(os.environ, test_env, clear=True),
            patch("dotenv.load_dotenv", fake_load_dotenv),
        ):
            return importlib.import_module(module_name)
    finally:
        for name in settings_modules:
            sys.modules.pop(name, None)
        sys.modules.update(saved)
        tg.settings = saved_package


def project_logger_names(module):
    apps = project_app_configs(
        (AppConfig.create(entry) for entry in module.INSTALLED_APPS), module.BASE_DIR
    )
    return ("tg", *(app.name for app in apps))


class GamelineRegistryTests(SimpleTestCase):
    def test_registry_marks_supported_lines_and_one_umbrella(self):
        registry = settings.GAMELINES
        for code, entry in registry.items():
            with self.subTest(code=code):
                self.assertTrue({"name", "app_name", "implemented"} <= entry.keys())
                self.assertIsInstance(entry["implemented"], bool)
                self.assertIsInstance(entry.get("umbrella", False), bool)
                self.assertNotIn("short", entry)

        umbrellas = [code for code, entry in registry.items() if entry.get("umbrella")]
        self.assertEqual(umbrellas, ["wod"])
        self.assertEqual(settings.UMBRELLA_GAMELINE, umbrellas[0])
        self.assertFalse(registry["orp"]["implemented"])
        self.assertEqual(len(settings.IMPLEMENTED_GAMELINES), 8)
        self.assertEqual(
            settings.IMPLEMENTED_GAMELINES,
            [
                code
                for code, entry in registry.items()
                if entry["implemented"] and code not in umbrellas
            ],
        )
        self.assertEqual(
            settings.GAMELINE_CHOICES, [(code, entry["name"]) for code, entry in registry.items()]
        )


class SettingsSecurityTest(TestCase):
    """Tests for security-related settings."""

    def test_atomic_requests_enabled(self):
        """Test that ATOMIC_REQUESTS is enabled for database transactions."""
        self.assertTrue(
            settings.DATABASES["default"].get("ATOMIC_REQUESTS", False),
            "ATOMIC_REQUESTS should be enabled to wrap each request in a transaction",
        )

    def test_upload_size_limits_set(self):
        """Test that upload size limits are configured."""
        # DATA_UPLOAD_MAX_MEMORY_SIZE should be 5MB
        self.assertEqual(
            settings.DATA_UPLOAD_MAX_MEMORY_SIZE,
            5 * 1024 * 1024,
            "DATA_UPLOAD_MAX_MEMORY_SIZE should be 5 MB",
        )
        # FILE_UPLOAD_MAX_MEMORY_SIZE should be 5MB
        self.assertEqual(
            settings.FILE_UPLOAD_MAX_MEMORY_SIZE,
            5 * 1024 * 1024,
            "FILE_UPLOAD_MAX_MEMORY_SIZE should be 5 MB",
        )

    def test_password_reset_timeout_is_one_hour(self):
        """Password reset tokens expire in 1 hour unless the environment says otherwise."""
        module = load_settings({"PASSWORD_RESET_TIMEOUT": None})
        self.assertEqual(module.PASSWORD_RESET_TIMEOUT, 3600)

    def test_no_deprecated_xss_filter_setting(self):
        """Test that deprecated SECURE_BROWSER_XSS_FILTER is not set."""
        # This setting was deprecated in Django 4.0
        self.assertFalse(
            hasattr(settings, "SECURE_BROWSER_XSS_FILTER") and settings.SECURE_BROWSER_XSS_FILTER,
            "SECURE_BROWSER_XSS_FILTER should not be enabled (deprecated in Django 4.0)",
        )


class ChannelLayerSettingsTests(SimpleTestCase):
    def test_environment_modules_set_the_default_channel_layer(self):
        for module_name, env, backend in (
            (
                "tg.settings.development",
                {"DJANGO_ENVIRONMENT": "development"},
                "channels.layers.InMemoryChannelLayer",
            ),
            ("tg.settings.production", PRODUCTION_ENV, "channels_redis.core.RedisChannelLayer"),
        ):
            with self.subTest(module=module_name):
                module = load_settings(env, module_name=module_name)
                self.assertEqual(module.CHANNEL_LAYERS["default"]["BACKEND"], backend)

    def test_base_settings_leave_the_channel_layer_to_the_environment(self):
        base = load_settings({"DJANGO_ENVIRONMENT": "development"}, module_name="tg.settings.base")
        self.assertFalse(hasattr(base, "CHANNEL_LAYERS"))

    def test_check_rejects_missing_default_channel_layer(self):
        for layers in (
            {},
            {"worker": {"BACKEND": "channels.layers.InMemoryChannelLayer"}},
            {"default": {}},
        ):
            with self.subTest(layers=layers), override_settings(CHANNEL_LAYERS=layers):
                self.assertIn("game.E001", {message.id for message in run_checks()})


class SettingsEnvironmentTest(SimpleTestCase):
    """DJANGO_ENVIRONMENT chooses the settings module, from the environment or .env."""

    def test_unset_environment_loads_development(self):
        module = load_settings({"DJANGO_ENVIRONMENT": None})
        self.assertTrue(module.DEBUG)

    def test_environment_is_case_insensitive(self):
        module = load_settings({**PRODUCTION_ENV, "DJANGO_ENVIRONMENT": "Production"})
        self.assertFalse(module.DEBUG)

    def test_chooser_exports_the_selected_modules_settings(self):
        for environment, path in tg.settings.ENVIRONMENTS.items():
            with self.subTest(environment=environment):
                chooser = load_settings({**PRODUCTION_ENV, "DJANGO_ENVIRONMENT": environment})
                selected = getattr(chooser, path.rsplit(".", 1)[-1])
                expected_settings = {
                    key: value for key, value in vars(selected).items() if key.isupper()
                }
                self.assertTrue(expected_settings)
                self.assertEqual(
                    {key: getattr(chooser, key) for key in expected_settings},
                    expected_settings,
                )

    def test_empty_environment_raises(self):
        with self.assertRaisesRegex(ImproperlyConfigured, "Unknown DJANGO_ENVIRONMENT"):
            load_settings({"DJANGO_ENVIRONMENT": ""})

    def test_unknown_environment_raises(self):
        for value in ("not-an-environment", "base", "test"):
            with self.subTest(DJANGO_ENVIRONMENT=value):
                with self.assertRaisesRegex(
                    ImproperlyConfigured, "Unknown DJANGO_ENVIRONMENT"
                ) as cm:
                    load_settings({"DJANGO_ENVIRONMENT": value})
                self.assertIn(repr(value), str(cm.exception))
                for environment in tg.settings.ENVIRONMENTS:
                    self.assertIn(environment, str(cm.exception))

    def test_environment_set_only_in_dotenv_is_honoured(self):
        """A DJANGO_ENVIRONMENT line in .env selects production (it used to be ignored)."""
        module = load_settings(
            dict.fromkeys(PRODUCTION_ENV),
            dotenv=PRODUCTION_ENV,
        )
        self.assertFalse(module.DEBUG)
        self.assertEqual(module.SECRET_KEY, PRODUCTION_ENV["SECRET_KEY"])

    def test_process_environment_wins_over_dotenv(self):
        module = load_settings({"DJANGO_ENVIRONMENT": "development"}, dotenv=PRODUCTION_ENV)
        self.assertTrue(module.DEBUG)

    def test_development_allowed_hosts_are_trimmed(self):
        module = load_settings(
            {"DJANGO_ENVIRONMENT": "development", "DJANGO_ALLOWED_HOSTS": "localhost, tg.test"}
        )
        self.assertEqual(module.ALLOWED_HOSTS, ["localhost", "tg.test"])
        module = load_settings({"DJANGO_ENVIRONMENT": None, "DJANGO_ALLOWED_HOSTS": None})
        self.assertEqual(module.ALLOWED_HOSTS, ["localhost", "127.0.0.1"])

    def test_development_prints_sql_only_when_asked_regression(self):
        """DJANGO_LOG_SQL=True sends SQL (logged at DEBUG) to a DEBUG-level console handler."""
        module = load_settings({"DJANGO_ENVIRONMENT": "development", "DJANGO_LOG_SQL": None})
        self.assertEqual(module.LOGGING["loggers"]["django.db.backends"]["handlers"], ["null"])

        module = load_settings({"DJANGO_ENVIRONMENT": "development", "DJANGO_LOG_SQL": "on"})
        sql_logger = module.LOGGING["loggers"]["django.db.backends"]
        self.assertEqual(sql_logger["level"], "DEBUG")
        for name in sql_logger["handlers"]:
            with self.subTest(handler=name):
                self.assertEqual(module.LOGGING["handlers"][name]["level"], "DEBUG")

    def test_dotenv_is_read_from_the_repository_root(self):
        load_settings({"DJANGO_ENVIRONMENT": None})
        self.assertEqual(load_settings.dotenv_paths, [Path(settings.BASE_DIR) / ".env"])


class EnvironmentValueTests(SimpleTestCase):
    def test_boolean_spellings(self):
        base = load_settings({}, module_name="tg.settings.base")
        spellings = {
            True: ("true", "1", "yes", "on", " TrUe "),
            False: ("False", "0", "no", "off", " FaLsE "),
        }
        for expected, values in spellings.items():
            for value in values:
                with self.subTest(value=value), patch.dict(os.environ, TG_TEST_FLAG=value):
                    self.assertIs(base.env_bool("TG_TEST_FLAG", not expected), expected)

    def test_boolean_default_is_used_only_when_unset(self):
        base = load_settings({}, module_name="tg.settings.base")
        with patch.dict(os.environ, clear=True):
            for default in (True, False):
                with self.subTest(default=default):
                    self.assertIs(base.env_bool("TG_TEST_FLAG", default), default)

    def test_invalid_boolean_values_name_the_variable(self):
        base = load_settings({}, module_name="tg.settings.base")
        for value in ("tru", "", " "):
            with self.subTest(value=value), patch.dict(os.environ, TG_TEST_FLAG=value):
                with self.assertRaisesRegex(ImproperlyConfigured, "TG_TEST_FLAG"):
                    base.env_bool("TG_TEST_FLAG", True)

    def test_common_email_boolean_settings(self):
        for name in ("EMAIL_USE_TLS", "EMAIL_USE_SSL"):
            with self.subTest(name=name):
                self.assertIs(getattr(load_settings({}), name), False)
                self.assertIs(getattr(load_settings({name: "1"}), name), True)

    def test_invalid_integer_settings_fail_at_import(self):
        for name in (
            "AUTH_THROTTLE_LIMIT",
            "AUTH_THROTTLE_CLIENT_LIMIT",
            "AUTH_THROTTLE_WINDOW",
            "EMAIL_PORT",
            "EMAIL_TIMEOUT",
            "PASSWORD_RESET_TIMEOUT",
            "SECURE_HSTS_SECONDS",
            "SESSION_COOKIE_AGE",
            "DB_CONN_MAX_AGE",
        ):
            with self.subTest(name=name):
                with self.assertRaisesRegex(ImproperlyConfigured, name):
                    load_settings({**PRODUCTION_ENV, name: "not-an-integer"})


class ProductionSettingsTest(SimpleTestCase):
    """Tests for production-specific settings."""

    def test_ssl_redirect_uses_boolean_spellings(self):
        for value, expected in ((None, True), ("false", False), ("yes", True)):
            with self.subTest(SECURE_SSL_REDIRECT=value):
                module = load_settings({**PRODUCTION_ENV, "SECURE_SSL_REDIRECT": value})
                self.assertIs(module.SECURE_SSL_REDIRECT, expected)

    def test_hsts_and_session_settings_use_boolean_spellings(self):
        for name, default in (
            ("SECURE_HSTS_INCLUDE_SUBDOMAINS", True),
            ("SECURE_HSTS_PRELOAD", True),
            ("SESSION_EXPIRE_AT_BROWSER_CLOSE", False),
        ):
            for value, expected in ((None, default), ("0", False), ("1", True)):
                with self.subTest(name=name, value=value):
                    module = load_settings({**PRODUCTION_ENV, name: value})
                    self.assertIs(getattr(module, name), expected)

    def test_invalid_ssl_redirect_fails_at_import(self):
        with self.assertRaisesRegex(ImproperlyConfigured, "SECURE_SSL_REDIRECT"):
            load_settings({**PRODUCTION_ENV, "SECURE_SSL_REDIRECT": "tru"})

    def test_postgresql_database_is_configured_from_environment(self):
        module = load_settings(
            {
                **PRODUCTION_ENV,
                "DB_ENGINE": "django.db.backends.postgresql",
                "DB_NAME": "tg_test",
                "DB_USER": "tg_app",
                "DB_PASSWORD": "test-only-password",
                "DB_HOST": "db.example.test",
                "DB_PORT": "15432",
                "DB_SSLMODE": "verify-full",
                "DB_CONN_MAX_AGE": "41",
            },
            module_name="tg.settings.production",
        )
        default = module.DATABASES["default"]
        self.assertEqual(default["ENGINE"], "django.db.backends.postgresql")
        self.assertEqual(default["NAME"], "tg_test")
        self.assertEqual(default["USER"], "tg_app")
        self.assertEqual(default["PASSWORD"], "test-only-password")
        self.assertEqual(default["HOST"], "db.example.test")
        self.assertEqual(default["PORT"], "15432")
        self.assertEqual(default["OPTIONS"]["sslmode"], "verify-full")
        self.assertEqual(default["CONN_MAX_AGE"], 41)
        self.assertIs(default["ATOMIC_REQUESTS"], True)
        self.assertIsNone(default.get("TEST", {}).get("NAME"))

    def test_server_database_options_are_optional_and_backend_specific(self):
        cases = (
            ("postgresql", None, "require"),
            ("postgresql", " ", "require"),
            ("postgresql_psycopg2", None, "require"),
            ("mysql", "verify-full", None),
        )
        for backend, sslmode, expected_sslmode in cases:
            with self.subTest(backend=backend, sslmode=sslmode):
                module = load_settings(
                    {
                        **PRODUCTION_ENV,
                        "DB_ENGINE": f"django.db.backends.{backend}",
                        "DB_NAME": "tg_test",
                        "DB_SSLMODE": sslmode,
                    }
                )
                default = module.DATABASES["default"]
                self.assertEqual(default["ENGINE"], f"django.db.backends.{backend}")
                for field in ("USER", "PASSWORD", "HOST", "PORT"):
                    self.assertEqual(default[field], "")
                self.assertEqual(default.get("OPTIONS", {}).get("sslmode"), expected_sslmode)

    def test_empty_database_engine_raises(self):
        for value in ("", " "):
            with self.subTest(DB_ENGINE=value):
                with self.assertRaisesRegex(ImproperlyConfigured, "DB_ENGINE"):
                    load_settings({**PRODUCTION_ENV, "DB_ENGINE": value})

    def test_server_database_requires_a_name(self):
        for value in (None, "", " "):
            with self.subTest(DB_NAME=value):
                with self.assertRaisesRegex(ImproperlyConfigured, "DB_NAME"):
                    load_settings(
                        {
                            **PRODUCTION_ENV,
                            "DB_ENGINE": "django.db.backends.postgresql",
                            "DB_NAME": value,
                        }
                    )

    def test_sqlite_database_remains_the_default(self):
        module = load_settings(PRODUCTION_ENV, module_name="tg.settings.production")
        self.assertEqual(
            module.DATABASES["default"],
            {
                "ENGINE": "django.db.backends.sqlite3",
                "NAME": module.BASE_DIR / "db.sqlite3",
                "TEST": {"NAME": module.BASE_DIR / "db_test.sqlite3"},
                "ATOMIC_REQUESTS": True,
                "CONN_MAX_AGE": 600,
            },
        )

    def test_conn_max_age_from_environment(self):
        module = load_settings({**PRODUCTION_ENV, "DB_CONN_MAX_AGE": "30"})
        self.assertEqual(module.DATABASES["default"]["CONN_MAX_AGE"], 30)

    def test_production_sqlite_config_is_independent_of_base(self):
        chooser = load_settings({**PRODUCTION_ENV, "DB_CONN_MAX_AGE": "41"})
        production = chooser.DATABASES["default"]
        base = chooser.base.DATABASES["default"]
        self.assertNotIn("CONN_MAX_AGE", base)
        self.assertIsNot(production, base)
        self.assertEqual(production["TEST"], base["TEST"])
        self.assertIsNot(production["TEST"], base["TEST"])

    def test_development_keeps_sqlite_after_production_database_selection(self):
        module = load_settings(
            {
                **PRODUCTION_ENV,
                "DB_ENGINE": "django.db.backends.postgresql",
                "DB_NAME": "tg_test",
                "DB_CONN_MAX_AGE": "41",
            },
            module_name="tg.settings.development",
        )
        self.assertEqual(
            module.DATABASES["default"],
            {
                "ENGINE": "django.db.backends.sqlite3",
                "NAME": module.BASE_DIR / "db.sqlite3",
                "TEST": {"NAME": module.BASE_DIR / "db_test.sqlite3"},
                "ATOMIC_REQUESTS": True,
            },
        )

    def test_missing_secret_key_is_improperly_configured(self):
        for value in (None, ""):
            with self.subTest(SECRET_KEY=value):
                with self.assertRaisesRegex(ImproperlyConfigured, "SECRET_KEY"):
                    load_settings({**PRODUCTION_ENV, "SECRET_KEY": value})

    def test_allowed_hosts_are_trimmed(self):
        module = load_settings(
            {
                **PRODUCTION_ENV,
                "DJANGO_ALLOWED_HOSTS": "example.com, www.example.com ,",
                "CSRF_TRUSTED_ORIGINS": "https://example.com, https://www.example.com",
            }
        )
        self.assertEqual(module.ALLOWED_HOSTS, ["example.com", "www.example.com"])
        self.assertEqual(
            module.CSRF_TRUSTED_ORIGINS, ["https://example.com", "https://www.example.com"]
        )

    def test_missing_allowed_hosts_raises(self):
        for value in (None, "", " , "):
            with self.subTest(DJANGO_ALLOWED_HOSTS=value):
                with self.assertRaisesRegex(ImproperlyConfigured, "DJANGO_ALLOWED_HOSTS"):
                    load_settings({**PRODUCTION_ENV, "DJANGO_ALLOWED_HOSTS": value})

    def test_template_engine_builds_with_cached_loader_regression(self):
        """Production templates load (a "loaders" option beside APP_DIRS raised)."""
        module = load_settings(PRODUCTION_ENV)
        config = module.TEMPLATES[0]
        backend = DjangoTemplates(
            {
                "NAME": "production",
                "DIRS": config["DIRS"],
                "APP_DIRS": config["APP_DIRS"],
                "OPTIONS": {**config["OPTIONS"], "debug": module.DEBUG},
            }
        )
        loader = backend.engine.template_loaders[0]
        self.assertIsInstance(loader, CachedLoader)
        self.assertIn(
            "django.template.loaders.app_directories.Loader",
            [f"{type(inner).__module__}.{type(inner).__name__}" for inner in loader.loaders],
        )
        self.assertTrue(backend.get_template("core/tl_base.html"))

    def test_admin_emails_accept_names_regression(self):
        """``Name <address>`` entries used to crash the import with TypeError."""
        module = load_settings(
            {**PRODUCTION_ENV, "ADMIN_EMAILS": "Jane Doe <jane@example.com>, ops@example.com,"}
        )
        expected = [("Jane Doe", "jane@example.com"), ("Admin", "ops@example.com")]
        self.assertEqual(module.ADMINS, expected)
        self.assertEqual(module.MANAGERS, expected)

    def test_no_admin_emails(self):
        module = load_settings({**PRODUCTION_ENV, "ADMIN_EMAILS": None})
        self.assertEqual(module.ADMINS, [])


class LoggingSettingsTests(SimpleTestCase):
    def test_every_local_installed_app_has_a_logger_in_both_environments(self):
        for environment, env in (("development", {}), ("production", PRODUCTION_ENV)):
            with self.subTest(environment=environment):
                module = load_settings(env, module_name=f"tg.settings.{environment}")
                self.assertLessEqual(
                    set(project_logger_names(module)), module.LOGGING["loggers"].keys()
                )

    def test_production_errors_have_an_admin_mail_route(self):
        module = load_settings(PRODUCTION_ENV)
        handler = module.LOGGING["handlers"]["mail_admins"]
        self.assertEqual(handler["class"], "django.utils.log.AdminEmailHandler")
        self.assertEqual(handler["level"], "ERROR")
        self.assertIn("require_debug_false", handler["filters"])
        for name in ("django", "django.request", *project_logger_names(module)):
            with self.subTest(logger=name):
                self.assertIn(
                    "mail_admins", module.LOGGING["loggers"].get(name, {}).get("handlers", ())
                )

    def test_production_project_errors_send_one_admin_email_each(self):
        module = load_settings({**PRODUCTION_ENV, "ADMIN_EMAILS": "admin@example.test"})
        script = dedent(
            """
            import json
            import logging
            import sys

            import django
            from django.conf import settings
            from django.core import mail
            from django.test import override_settings

            config, logger_names, admins = json.load(sys.stdin)
            settings.configure(
                SECRET_KEY="settings-test-key",
                DEBUG=False,
                EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
                ADMINS=admins,
                LOGGING=config,
            )
            django.setup()
            for name in logger_names:
                logger = logging.getLogger(name + ".logging_test")
                logger.warning("Warning for %s", name)
                logger.error("Test error for %s", name)
                with override_settings(DEBUG=True):
                    logger.error("Debug-only error for %s", name)
            outbox = getattr(mail, "outbox", [])
            print(json.dumps([(email.subject, email.to) for email in outbox]))
            """
        )
        config = deepcopy(module.LOGGING)
        logger_names = (*project_logger_names(module), "django", "django.request")
        with TemporaryDirectory() as directory:
            for handler in config["handlers"].values():
                if "filename" in handler:
                    handler["filename"] = str(Path(directory) / Path(handler["filename"]).name)
            result = subprocess.run(
                [sys.executable, "-B", "-c", script],
                cwd=module.BASE_DIR,
                input=json.dumps((config, logger_names, module.ADMINS)),
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertCountEqual(
            json.loads(result.stdout),
            [
                [f"[Django] ERROR: Test error for {name}", ["admin@example.test"]]
                for name in logger_names
            ],
        )

    def test_logging_configs_do_not_share_mutable_state(self):
        base = load_settings({}, module_name="tg.settings.base")
        with TemporaryDirectory() as directory:
            log_dir = Path(directory) / "logs"
            development = base.build_logging(base.INSTALLED_APPS, log_dir=log_dir)
            original = deepcopy(development)

            production = base.build_logging(base.INSTALLED_APPS, production=True, log_dir=log_dir)
            self.assertIn("mail_admins", production["handlers"])
            self.assertNotIn("mail_admins", development["handlers"])
            self.assertEqual(development, original)

            development["loggers"]["game"]["handlers"].clear()
            self.assertEqual(
                development["loggers"]["accounts"],
                original["loggers"]["accounts"],
            )
            self.assertEqual(base.build_logging(base.INSTALLED_APPS, log_dir=log_dir), original)

    def test_logging_builder_creates_the_log_directory(self):
        base = load_settings({}, module_name="tg.settings.base")
        with TemporaryDirectory() as directory:
            log_dir = Path(directory) / "logs"
            self.assertFalse(log_dir.exists())

            config = base.build_logging(base.INSTALLED_APPS, log_dir=log_dir)

            self.assertTrue(log_dir.is_dir())
            self.assertEqual(Path(config["handlers"]["file"]["filename"]).parent, log_dir)

    def test_logging_builder_includes_explicit_local_app_configs(self):
        base = load_settings({}, module_name="tg.settings.base")
        entry = "game.apps.GameConfig"
        app = AppConfig.create(entry)
        with TemporaryDirectory() as directory:
            config = base.build_logging(
                [entry, "django.contrib.auth"], production=True, log_dir=Path(directory)
            )

        self.assertIn("mail_admins", config["loggers"][app.name]["handlers"])
        self.assertNotIn("django.contrib.auth", config["loggers"])

    def test_development_file_handler_rotates(self):
        module = load_settings({}, module_name="tg.settings.development")
        handler = module.LOGGING["handlers"]["file"]
        self.assertEqual(handler["class"], "logging.handlers.RotatingFileHandler")
        self.assertGreater(handler["maxBytes"], 0)
        self.assertGreater(handler["backupCount"], 0)
