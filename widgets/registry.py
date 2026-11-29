"""App-owned registrations for the chained-select AJAX endpoint."""

from django.core.exceptions import ImproperlyConfigured

# Dotted form path to the fields that the AJAX endpoint may serve.
REGISTERED_FORMS = {}


def register_chained_form(form_path, fields):
    """Register a form and its callback fields from the app that owns them."""
    fields = frozenset(fields)
    if REGISTERED_FORMS.setdefault(form_path, fields) != fields:
        raise ImproperlyConfigured(f"Chained AJAX form {form_path} has conflicting registrations")
