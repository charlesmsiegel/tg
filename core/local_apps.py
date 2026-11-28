"""Identify installed app packages that belong to the project checkout."""

from pathlib import Path


def project_app_configs(configs, root):
    """Return app configs whose package lives at its import path under root."""
    root = Path(root).resolve()
    return tuple(
        config
        for config in configs
        if Path(config.path).resolve() == root.joinpath(*config.name.split("."))
    )
