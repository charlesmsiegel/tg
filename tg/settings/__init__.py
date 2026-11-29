"""Load Django settings for the environment selected by DJANGO_ENVIRONMENT.

The repository's .env file is loaded first, so DJANGO_ENVIRONMENT (like every other
variable) may be set there; a variable already in the process environment wins.
"""

import os
from importlib import import_module
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

ENVIRONMENTS = {"development": ".development", "production": ".production"}

load_dotenv(Path(__file__).resolve().parent.parent.parent / ".env")

environment = os.environ.get("DJANGO_ENVIRONMENT", "development").lower()
_module_name = ENVIRONMENTS.get(environment)
if _module_name is None:
    raise ImproperlyConfigured(
        f"Unknown DJANGO_ENVIRONMENT value: {environment!r}. "
        f"Expected one of {', '.join(ENVIRONMENTS)}."
    )

_selected = import_module(_module_name, __name__)
globals().update({name: value for name, value in vars(_selected).items() if name.isupper()})
