"""Print the effective Django URL/view authorization inventory.

Run as a script with Markdown output by default or select --format tsv.
The inventory reads the URL configuration and the declared route policies.
"""

# The standalone command sets up Django before importing project views.
# ruff: noqa: E402

import argparse
import os
import sys
from collections import Counter
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "tg.settings")
    import django

    django.setup()

from django.urls import get_resolver

from core.access_policy import POLICY_LOGIN, PROJECT_PREFIXES, route_policy
from core.route_inventory import walk
from scripts.report_tables import emit_table

HEADERS = (
    "Route",
    "Router branch",
    "View class",
    "Current MRO gate",
    "Login enforced by MRO",
    "Methods",
    "Declared policy",
    "Effective login policy",
)


def policy_columns(row):
    if row.view is None:
        return "invalid target", "unknown"
    policy = route_policy(row.view)
    if policy is None:
        if row.name.startswith(PROJECT_PREFIXES):
            return "undeclared", "unknown"
        return "framework-owned", "framework-owned"
    return policy, POLICY_LOGIN.get(policy, "unknown policy")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--format", choices=("md", "tsv"), default="md")
    args = parser.parse_args(argv)
    rows = list(walk(get_resolver().url_patterns))
    if args.format == "md":
        counts = Counter(row.gate for row in rows)
        print(f"Rows: {len(rows)}; direct routes: {sum(not row.branch for row in rows)}")
        for gate, count in sorted(counts.items()):
            print(f"- {gate}: {count}")
        print()
    emit_table(
        HEADERS,
        (
            (
                row.route,
                row.branch,
                row.name,
                row.gate,
                row.login,
                row.methods,
                *policy_columns(row),
            )
            for row in rows
        ),
        args.format,
    )


if __name__ == "__main__":
    main()
