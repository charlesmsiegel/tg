from django.apps import AppConfig

# The settings checks can register before Django loads the app's models.
import game.checks  # noqa: F401


class GameConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "game"

    def ready(self):
        # Receivers import models, so Django's app registry must be ready first.
        import game.signals

        game.signals.connect_journal_receivers(self.apps)
