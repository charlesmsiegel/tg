"""Django app configuration for form widgets."""

from django.apps import AppConfig


class WidgetsConfig(AppConfig):
    name = "widgets"
    default_auto_field = "django.db.models.BigAutoField"
    verbose_name = "Form Widgets"
