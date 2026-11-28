"""Read-only item/location route inventory: python scripts/inventory_model_routes.py."""

import json
import os
import sys
from pathlib import Path

import django
from django.urls import get_resolver

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "tg.settings")

from core.route_inventory import iter_patterns  # noqa: E402


def inventory(patterns, prefix="", namespaces=()):
    from core.access_policy import route_name

    for leaf in iter_patterns(patterns, prefix=prefix, namespaces=namespaces):
        if leaf.namespaces and leaf.namespaces[0] in {"items", "locations"}:
            yield {
                "name": leaf.name or ":".join((*leaf.namespaces, "")),
                "path": leaf.route,
                "view": route_name(leaf.view),
            }


if __name__ == "__main__":
    django.setup()
    print(json.dumps(list(inventory(get_resolver().url_patterns)), indent=2))
