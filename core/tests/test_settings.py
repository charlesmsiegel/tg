"""Tests for Django settings configuration."""

import importlib
import os
import sys
from importlib.util import resolve_name
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.core.checks import run_checks
from django.core.exceptions import ImproperlyConfigured
from django.template.backends.django import DjangoTemplates
from django.template.loaders.cached import Loader as CachedLoader
from django.test import SimpleTestCase, TestCase, override_settings

import tg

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

    def test_conn_max_age_set_in_production(self):
        """Production keeps database connections for 600 seconds by default."""
        module = load_settings({**PRODUCTION_ENV, "DB_CONN_MAX_AGE": None})
        self.assertEqual(module.DATABASES["default"]["CONN_MAX_AGE"], 600)

    def test_conn_max_age_from_environment(self):
        module = load_settings({**PRODUCTION_ENV, "DB_CONN_MAX_AGE": "30"})
        self.assertEqual(module.DATABASES["default"]["CONN_MAX_AGE"], 30)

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

    def test_request_errors_are_mailed_to_admins_regression(self):
        """500s reach ADMINS: the project LOGGING had dropped Django's mail_admins handler."""
        module = load_settings(PRODUCTION_ENV)
        handler = module.LOGGING["handlers"]["mail_admins"]
        self.assertEqual(handler["class"], "django.utils.log.AdminEmailHandler")
        self.assertEqual(handler["level"], "ERROR")
        self.assertIn("require_debug_false", handler["filters"])
        for name in ("django", "django.request"):
            with self.subTest(logger=name):
                self.assertIn("mail_admins", module.LOGGING["loggers"][name]["handlers"])

    def test_production_logging_does_not_leak_into_development(self):
        load_settings(PRODUCTION_ENV)
        module = load_settings({"DJANGO_ENVIRONMENT": "development"})
        self.assertNotIn("mail_admins", module.LOGGING["handlers"])
