"""Generate a reviewable starting manifest from the current URL inventory.

Print a candidate by default. Use --diff to review it against the current
manifest or --output PATH to write it to a chosen file. Existing reviewed
policies are carried forward and registry-managed views are left to their
registries. Review the suggestions for any newly routed views.
"""

# Django must initialize before model imports in this standalone script.
# ruff: noqa: E402

import argparse
import difflib
import importlib
import os
import sys
from collections import defaultdict
from pathlib import Path
from shutil import copymode
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "core" / "route_policy_manifest.py"

if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "tg.settings")
    import django

    django.setup()

from django.urls import get_resolver
from django.views.generic import CreateView, DeleteView, DetailView, ListView, UpdateView

from characters.models.core import CharacterModel
from core.access_policy import PROJECT_PREFIXES
from core.actions import ObjectActionView
from core.registries import get_registry
from core.route_policy_manifest import POLICIES, VIEW_POLICIES
from core.services.approval import ApprovalService
from core.views.generic import DictView
from scripts.inventory_authorization_routes import walk

PLAYER_MODELS = tuple(
    CharacterModel if kind == "character" else model
    for kind, model in ApprovalService.OBJECT_MODEL_MAP.items()
)


def classify(name, view, step_names):
    if name.startswith("widgets."):
        return "WIDGET"
    if isinstance(view, type) and issubclass(view, ObjectActionView):
        return "ACTION"
    if name.startswith("accounts."):
        return "ACCOUNT"
    if name.startswith("game."):
        return "GAME"
    if not isinstance(view, type):
        return "LOGIN"
    if issubclass(view, DictView):
        return "ROUTER"
    if name in step_names:
        return "CHARGEN_STEP"
    model = getattr(view, "model", None)
    player_object = isinstance(model, type) and issubclass(model, PLAYER_MODELS)
    if player_object:
        if issubclass(view, CreateView):
            return "OBJECT_CREATE"
        if issubclass(view, UpdateView | DeleteView):
            return "OBJECT_WRITE"
        if issubclass(view, DetailView):
            return "OBJECT_DETAIL"
        if issubclass(view, ListView):
            return "OBJECT_LIST"
        return "OBJECT_ACTION"
    if isinstance(model, type):
        if issubclass(view, CreateView | UpdateView | DeleteView):
            return "STAFF_WRITE"
        if issubclass(view, DetailView | ListView):
            return "PUBLIC_READ"
    if "IndexView" in name:
        return "PUBLIC_INDEX"
    return "LOGIN"


def build_policies():
    rows = list(walk(get_resolver().url_patterns))
    registered = {
        action.view_path
        for app in ("items", "locations")
        for entry in get_registry(app)
        for action in entry.actions.values()
    }
    names = {row[2] for row in rows if row[2].startswith(PROJECT_PREFIXES)} - registered
    step_names = {
        row[2]
        for row in rows
        if row[1]
        and row[1].rsplit("/", 1)[-1].isdigit()
        and row[0].startswith(("characters/", "locations/"))
    }
    policies = {name: VIEW_POLICIES[name] for name in names & VIEW_POLICIES.keys()}
    for name in sorted(names - policies.keys()):
        module, class_name = name.rsplit(".", 1)
        view = getattr(importlib.import_module(module), class_name)
        policies[name] = classify(name, view, step_names)
    return policies


def render_manifest(policies, reviewed_source):
    # Preserve the reviewed line order so adding a candidate gives a focused diff.
    reviewed_names = dict.fromkeys(
        name for line in reviewed_source.splitlines() if (name := line.strip()) in policies
    )
    ordered_names = [*reviewed_names, *sorted(policies.keys() - reviewed_names)]
    groups = defaultdict(list, {policy: [] for policy in POLICIES})
    for name in ordered_names:
        groups[policies[name]].append(name)
    lines = [
        '"""Explicit, reviewed route policies. Missing entries deny in production."""',
        "",
        "POLICIES = {",
    ]
    for policy, members in sorted(groups.items()):
        lines.extend([f'    "{policy}": frozenset(', '        """'])
        lines.extend(members)
        lines.extend(['    """.split()', "    ),"])
    lines.extend(
        [
            "}",
            "",
            "VIEW_POLICIES = {name: policy for policy, names in POLICIES.items() for name in names}",
            "",
        ]
    )
    return "\n".join(lines)


def write_candidate(output, source):
    file = NamedTemporaryFile("w", encoding="utf-8", newline="\n", dir=output.parent, delete=False)
    staged = Path(file.name)
    try:
        with file:
            file.write(source)
        if output.exists():
            copymode(output, staged)
        staged.replace(output)
    finally:
        if staged.exists():
            # A failed replacement can leave a read-only staging file on Windows.
            if sys.platform == "win32":
                staged.chmod(0o600)
            staged.unlink()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--output", metavar="PATH", type=Path, help="write to this path")
    mode.add_argument("--diff", action="store_true", help="show a unified diff of the candidate")
    args = parser.parse_args(argv)
    reviewed_source = MANIFEST.read_text(encoding="utf-8")
    source = render_manifest(build_policies(), reviewed_source)
    if args.diff:
        diff = difflib.unified_diff(
            reviewed_source.splitlines(keepends=True),
            source.splitlines(keepends=True),
            fromfile="a/core/route_policy_manifest.py",
            tofile="b/core/route_policy_manifest.py",
        )
        sys.stdout.writelines(diff)
    elif args.output is not None:
        write_candidate(args.output, source)
    else:
        sys.stdout.write(source)


if __name__ == "__main__":
    main()
