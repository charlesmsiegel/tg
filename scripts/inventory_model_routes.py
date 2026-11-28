"""Read-only item/location route inventory: python scripts/inventory_model_routes.py."""

# The standalone command configures Django before importing project views.
# ruff: noqa: E402

import json
import os
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "tg.settings")
    import django

    django.setup()

from django.urls import get_resolver

from core.access_policy import route_name
from core.route_inventory import iter_patterns


def inventory(patterns, prefix="", namespaces=()):
    for leaf in iter_patterns(patterns, prefix=prefix, namespaces=namespaces):
        if leaf.namespaces and leaf.namespaces[0] in {"items", "locations"}:
            yield {
                "name": leaf.name or ":".join((*leaf.namespaces, "")),
                "path": leaf.route,
                "view": route_name(leaf.view),
            }


if __name__ == "__main__":
    print(json.dumps(list(inventory(get_resolver().url_patterns)), indent=2))
