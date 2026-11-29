"""System checks for scene chat configuration."""

from collections.abc import Mapping

from channels import DEFAULT_CHANNEL_LAYER
from django.conf import settings
from django.core import checks


@checks.register(checks.Tags.compatibility)
def check_scene_channel_layer(app_configs, **kwargs):
    layers = getattr(settings, "CHANNEL_LAYERS", None)
    default = layers.get(DEFAULT_CHANNEL_LAYER) if isinstance(layers, Mapping) else None
    if isinstance(default, Mapping) and default.get("BACKEND"):
        return []
    return [
        checks.Error(
            "Scene chat requires a default channel layer backend.",
            hint="Use tg.settings or set CHANNEL_LAYERS['default']['BACKEND'].",
            id="game.E001",
        )
    ]
