"""
Django production settings for tg project.

These settings include all necessary security configurations for production deployment.
All sensitive values MUST be provided via environment variables.
"""

import os
from copy import deepcopy
from email.utils import parseaddr

from django.core.exceptions import ImproperlyConfigured

from .base import *  # noqa: F403, F401
from .base import build_logging, env_bool, env_int, env_list

# SECURITY WARNING: SECRET_KEY must be set in environment variables for production
# This will raise an ImproperlyConfigured error if SECRET_KEY is not set
SECRET_KEY = os.environ.get("SECRET_KEY", "")
if not SECRET_KEY:
    raise ImproperlyConfigured("SECRET_KEY must be set in production environment")

# SECURITY WARNING: DEBUG must be False in production
DEBUG = False

# ALLOWED_HOSTS must be configured via environment variable
# Example: DJANGO_ALLOWED_HOSTS=example.com,www.example.com,api.example.com
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS")
if not ALLOWED_HOSTS:
    raise ImproperlyConfigured("DJANGO_ALLOWED_HOSTS must be set in production environment")

# Security Settings
# =================

# HTTPS/SSL Configuration
# Force HTTPS for all requests
SECURE_SSL_REDIRECT = env_bool("SECURE_SSL_REDIRECT", True)

# Use secure cookies
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True

# HTTP Strict Transport Security (HSTS)
# Tells browsers to only access the site via HTTPS for the specified time period
SECURE_HSTS_SECONDS = env_int("SECURE_HSTS_SECONDS", 31536000)  # 1 year
SECURE_HSTS_INCLUDE_SUBDOMAINS = env_bool("SECURE_HSTS_INCLUDE_SUBDOMAINS", True)
SECURE_HSTS_PRELOAD = env_bool("SECURE_HSTS_PRELOAD", True)

# Content Security
# Prevent browsers from guessing content types
SECURE_CONTENT_TYPE_NOSNIFF = True

# Note: SECURE_BROWSER_XSS_FILTER was removed as it's deprecated in Django 4.0+
# Modern browsers no longer respect the X-XSS-Protection header

# Prevent site from being framed (clickjacking protection)
X_FRAME_OPTIONS = "DENY"

# The TLS-terminating proxy must discard any client-supplied X-Forwarded-Proto
# and set the original request scheme on every request to Django.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# CSRF Protection
# ===============

# Require CSRF token for unsafe HTTP methods
CSRF_COOKIE_SAMESITE = "Strict"

# Trusted origins for CSRF (for cross-origin requests)
# Set this to your actual domain(s)
CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS")

# Session Security
# ================

# Session cookies
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_AGE = env_int("SESSION_COOKIE_AGE", 1209600)  # 2 weeks default

# Close session when browser closes
SESSION_EXPIRE_AT_BROWSER_CLOSE = env_bool("SESSION_EXPIRE_AT_BROWSER_CLOSE", False)

# Additional Security Headers
# ===========================

# Referrer Policy - control how much referrer information is sent
SECURE_REFERRER_POLICY = "same-origin"

# Production can select a server database. Other environments keep the SQLite default.
_sqlite = DATABASES["default"]  # noqa: F405
_database_engine = os.environ.get("DB_ENGINE", _sqlite["ENGINE"]).strip()
if not _database_engine:
    raise ImproperlyConfigured("DB_ENGINE must name a Django database backend.")

if _database_engine == _sqlite["ENGINE"]:
    _database = deepcopy(_sqlite)
else:
    _database_name = os.environ.get("DB_NAME", "")
    if not _database_name.strip():
        raise ImproperlyConfigured("DB_NAME must be set for a non-SQLite DB_ENGINE.")
    _database = {
        "ENGINE": _database_engine,
        "NAME": _database_name,
        "USER": os.environ.get("DB_USER", ""),
        "PASSWORD": os.environ.get("DB_PASSWORD", ""),
        "HOST": os.environ.get("DB_HOST", ""),
        "PORT": os.environ.get("DB_PORT", ""),
        "ATOMIC_REQUESTS": _sqlite["ATOMIC_REQUESTS"],
    }
    if _database_engine in (
        "django.db.backends.postgresql",
        "django.db.backends.postgresql_psycopg2",
    ):
        _sslmode = os.environ.get("DB_SSLMODE", "").strip() or "require"
        _database["OPTIONS"] = {"sslmode": _sslmode}

_database["CONN_MAX_AGE"] = env_int("DB_CONN_MAX_AGE", 600)
DATABASES = {"default": _database}

# Static and Media Files for Production
# ======================================

# collectstatic publishes content-hashed URLs for cache-safe releases.
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.ManifestStaticFilesStorage",
    },
}

# Admin Email Notifications
# =========================
# Configure ADMINS to receive error notifications via email
# ADMIN_EMAILS is comma-separated; each entry is "email@example.com" or
# "Name <email@example.com>".
ADMINS = [
    (name or "Admin", address)
    for name, address in map(parseaddr, env_list("ADMIN_EMAILS"))
    if address
]

MANAGERS = ADMINS

LOGGING = build_logging(INSTALLED_APPS, production=True)  # noqa: F405

# Cache Configuration
# ===================
# Use Redis for production caching (requires django-redis)
CACHES = {
    "default": {
        "BACKEND": "django_redis.cache.RedisCache",
        "LOCATION": os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/1"),
        "OPTIONS": {
            "CLIENT_CLASS": "django_redis.client.DefaultClient",
            "CONNECTION_POOL_KWARGS": {
                "max_connections": 50,
                "retry_on_timeout": True,
            },
            "SOCKET_CONNECT_TIMEOUT": 5,
            "SOCKET_TIMEOUT": 5,
            "COMPRESSOR": "django_redis.compressors.zlib.ZlibCompressor",
            "IGNORE_EXCEPTIONS": True,  # Don't crash if Redis is down
        },
        "KEY_PREFIX": "tg",
        "TIMEOUT": 300,  # Default timeout: 5 minutes
    }
}

# Session backend using Redis
SESSION_ENGINE = "django.contrib.sessions.backends.cache"
SESSION_CACHE_ALIAS = "default"

# Channel Layers Configuration for Production
# ============================================
# Use Redis for WebSocket channel layers
CHANNEL_LAYERS = {
    "default": {
        "BACKEND": "channels_redis.core.RedisChannelLayer",
        "CONFIG": {
            "hosts": [os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0")],
            "capacity": 1500,
            "expiry": 10,
        },
    },
}

# Template caching needs no setting: with DEBUG = False and no "loaders" option, Django
# wraps the filesystem and app-directories loaders in the cached loader. (Setting
# "loaders" while base.py has APP_DIRS = True is an ImproperlyConfigured error.)
