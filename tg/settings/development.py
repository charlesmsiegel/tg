"""
Django development settings for tg project.

These settings are suitable for local development only.
DO NOT use these settings in production.
"""

import os

from .base import *  # noqa: F403, F401
from .base import build_logging, env_bool, env_list

# SECURITY WARNING: keep the secret key used in production secret!
# For development, we can use a default key if not provided
SECRET_KEY = os.environ.get(
    "SECRET_KEY", "django-insecure-dev-key-change-this-in-production-8x7@k#f9$m2n!q5w"
)

# SECURITY WARNING: don't run with debug turned on in production!
DEBUG = True

ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1")
# Note: IPv6 localhost [::1] removed - it breaks Django Channels origin validation

# Development-specific email backend (prints to console)
EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"

# Additional development settings
# ================================

# Enable Django Debug Toolbar if installed
try:
    import debug_toolbar  # noqa: F401

    INSTALLED_APPS = [*INSTALLED_APPS, "debug_toolbar"]  # noqa: F405
    MIDDLEWARE = ["debug_toolbar.middleware.DebugToolbarMiddleware"] + MIDDLEWARE  # noqa: F405
    INTERNAL_IPS = ["127.0.0.1", "::1"]

    def show_toolbar_callback(request):
        """Only show debug toolbar to authenticated staff/superusers."""
        if not hasattr(request, "user"):
            return False
        return request.user.is_authenticated and (
            request.user.is_staff or request.user.is_superuser
        )

    DEBUG_TOOLBAR_CONFIG = {
        "SHOW_TOOLBAR_CALLBACK": "tg.settings.development.show_toolbar_callback",
        "IS_RUNNING_TESTS": False,
    }
except ImportError:
    pass

LOGGING = build_logging(INSTALLED_APPS, log_sql=env_bool("DJANGO_LOG_SQL", False))  # noqa: F405

# Cache Configuration for Development
# ====================================
# Use local memory cache for development (no Redis required)
# This provides caching functionality without external dependencies
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "unique-snowflake",
        "TIMEOUT": 300,  # Default timeout: 5 minutes
        "OPTIONS": {
            "MAX_ENTRIES": 1000,
        },
    }
}

CHANNEL_LAYERS = {
    "default": {
        "BACKEND": "channels.layers.InMemoryChannelLayer",
    }
}
