"""Identify installed app packages that belong to the project checkout.

Django imports this helper while loading settings, before registering apps.
Keep its imports independent of the app registry.
"""

from pathlib import Path


def project_app_configs(configs, root):
    """Return app configs whose package lives at its import path under root."""
    root = Path(root).resolve()
    return tuple(
        config
        for config in configs
        if Path(config.path).resolve() == root.joinpath(*config.name.split("."))
    )
