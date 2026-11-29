from django.apps import AppConfig

from widgets.registry import register_chained_form


class CharactersConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "characters"

    def ready(self):
        register_chained_form(
            "characters.forms.mage.mage.MageCreationForm",
            {"faction", "subfaction"},
        )
