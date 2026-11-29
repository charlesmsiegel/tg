"""Check import placement and guard the project packages against import cycles.

A function-level import hides a dependency and usually papers over a circular
import. The project breaks cycles structurally instead (string model references,
reverse accessors, ``apps.get_model`` at call time, or a service that imports both
sides). The placement check covers project packages and scripts. Its exact
exceptions defer model-dependent imports until Django has initialized.
See ``docs/development/code-style.md``.
"""

import ast
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.apps import apps
from django.test import SimpleTestCase

ROOT = Path(__file__).resolve().parents[2]
PACKAGES = (
    "accounts",
    "characters",
    "core",
    "game",
    "items",
    "locations",
    "tg",
    "tg_schema",
    "widgets",
)
SKIP_DIRS = {"migrations", "__pycache__"}

# Exact deferred imports, keyed by file, qualified scope, and import statement.
ALLOWED_FUNCTION_IMPORTS = {
    (
        "accounts/apps.py",
        "AccountsConfig.ready",
        "import accounts.signals",
    ): "Account signal receivers import models and need Django's app registry.",
    (
        "game/apps.py",
        "GameConfig.ready",
        "import game.signals",
    ): "Game signal receivers import models and need Django's app registry.",
    (
        "scripts/template_screenshots.py",
        "seed_pages",
        "from core.tests.template_fixtures import fixture_pages, seed",
    ): "Fixture imports load models after Django setup with the screenshot database.",
    (
        "scripts/template_screenshots.py",
        "_create_login_session",
        "from django.contrib.sessions.backends.db import SessionStore",
    ): "The database session model needs the settings and registry initialized by seed_pages.",
}


def project_modules():
    """{dotted module name: path} for every module of the project packages."""
    modules = {}
    for package in PACKAGES:
        for path in (ROOT / package).rglob("*.py"):
            if SKIP_DIRS & set(path.relative_to(ROOT).parts):
                continue
            parts = list(path.relative_to(ROOT).with_suffix("").parts)
            if parts[-1] == "__init__":
                parts.pop()
            modules[".".join(parts)] = path
    return modules


def resolve(name, modules):
    """The project module a dotted name refers to, or None (longest prefix wins)."""
    parts = name.split(".")
    for i in range(len(parts), 0, -1):
        candidate = ".".join(parts[:i])
        if candidate in modules:
            return candidate
    return None


def is_local_app_path(path):
    """Project apps exclude dependencies installed in repository environments."""
    resolved = Path(path).resolve()
    if not resolved.is_relative_to(ROOT):
        return False
    dependency_dirs = {".venv", "venv", "site-packages", "dist-packages"}
    return dependency_dirs.isdisjoint(resolved.relative_to(ROOT).parts)


class ImportPlacementTests(SimpleTestCase):
    def test_every_local_app_is_checked(self):
        """A new app cannot slip out of the guard by not being listed."""
        local_apps = {
            config.name for config in apps.get_app_configs() if is_local_app_path(config.path)
        }
        self.assertEqual(sorted(local_apps - set(PACKAGES)), [])

    def test_imports_sit_at_module_scope(self):
        offenders = []
        remaining = set(ALLOWED_FUNCTION_IMPORTS)

        def visit(node, scope, relative):
            for child in ast.iter_child_nodes(node):
                if isinstance(child, ast.Import | ast.ImportFrom):
                    if not scope:
                        continue
                    statement = ast.unparse(child)
                    site = (relative, ".".join(scope), statement)
                    if site in remaining:
                        remaining.remove(site)
                    else:
                        offenders.append(f"{relative}:{child.lineno} {statement}")
                elif isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                    visit(child, (*scope, child.name), relative)
                else:
                    visit(child, scope, relative)

        paths = set(project_modules().values()) | set((ROOT / "scripts").rglob("*.py"))
        for path in sorted(paths):
            tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
            visit(tree, (), path.relative_to(ROOT).as_posix())
        self.assertEqual(
            offenders, [], "Imports inside functions or classes:\n" + "\n".join(offenders)
        )
        self.assertEqual(sorted(remaining), [], "Unused deferred import exceptions")


class LocalAppClassificationTests(SimpleTestCase):
    def check_coverage(self, path):
        config = SimpleNamespace(name="new_app", path=str(path))
        with patch("core.tests.test_import_graph.apps.get_app_configs", return_value=[config]):
            ImportPlacementTests().test_every_local_app_is_checked()

    def test_new_local_app_still_requires_guard_coverage(self):
        with self.assertRaises(AssertionError):
            self.check_coverage(ROOT / "new_app")

    def test_external_dependencies_do_not_require_guard_coverage(self):
        self.check_coverage(ROOT.parent / "external_dependencies" / "new_app")

    def test_repository_environments_do_not_require_guard_coverage(self):
        for relative in (
            ".venv/lib/python3.10/site-packages/new_app",
            "venv/lib/python3.12/site-packages/new_app",
            ".venv/Lib/new_app",
            "venv/Lib/new_app",
            "vendor/site-packages/new_app",
            "vendor/dist-packages/new_app",
        ):
            with self.subTest(path=relative):
                self.check_coverage(ROOT / relative)


def import_edges(modules):
    """{module: set of project modules it imports at module scope}."""
    edges = {module: set() for module in modules}
    for module, path in modules.items():
        tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
        is_package = path.name == "__init__.py"
        for node in tree.body:
            if isinstance(node, ast.Import):
                targets = [resolve(alias.name, modules) for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    base = module if is_package else module.rsplit(".", 1)[0]
                    base = ".".join(base.split(".")[: len(base.split(".")) - node.level + 1])
                    full = f"{base}.{node.module}" if node.module else base
                else:
                    full = node.module or ""
                targets = [
                    (
                        f"{full}.{alias.name}"
                        if f"{full}.{alias.name}" in modules
                        else resolve(full, modules)
                    )
                    for alias in node.names
                ]
            else:
                continue
            edges[module].update(t for t in targets if t and t != module)

    return edges


def reachable(edges, start):
    """Every module reachable from ``start`` over module-level imports."""
    seen, pending = set(), [start]
    while pending:
        module = pending.pop()
        for target in edges.get(module, ()):
            if target not in seen:
                seen.add(target)
                pending.append(target)
    return seen


class ImportGraphTests(SimpleTestCase):
    def test_module_level_imports_are_acyclic(self):
        modules = project_modules()
        edges = import_edges(modules)

        # Tarjan's strongly connected components, iterative so a deep import chain
        # cannot overflow the stack; any component of two or more modules is a cycle.
        index, low, stack, on_stack, cycles = {}, {}, [], set(), []

        def strong(root):
            work = [(root, iter(sorted(edges[root])))]
            index[root] = low[root] = len(index)
            stack.append(root)
            on_stack.add(root)
            while work:
                node, children = work[-1]
                for child in children:
                    if child not in index:
                        index[child] = low[child] = len(index)
                        stack.append(child)
                        on_stack.add(child)
                        work.append((child, iter(sorted(edges[child]))))
                        break
                    if child in on_stack:
                        low[node] = min(low[node], index[child])
                else:
                    work.pop()
                    if work:
                        parent = work[-1][0]
                        low[parent] = min(low[parent], low[node])
                    if low[node] == index[node]:
                        component = []
                        while True:
                            member = stack.pop()
                            on_stack.discard(member)
                            component.append(member)
                            if member == node:
                                break
                        if len(component) > 1:
                            cycles.append(sorted(component))

        for module in sorted(modules):
            if module not in index:
                strong(module)
        self.assertEqual(
            cycles, [], "Import cycles between modules:\n" + "\n".join(map(str, cycles))
        )

    def test_app_loading_code_imports_no_models(self):
        """Modules Django runs before the app registry is ready stay model-free.

        ``AppConfig`` modules are imported while apps are still loading, and
        ``characters.chargen`` is imported by ``characters.models.core.character``
        at model-definition time, so neither may reach a ``models`` module (nor,
        for chargen, a ``views`` module) through module-level imports.
        """
        modules = project_modules()
        edges = import_edges(modules)
        constraints = {module: ("models",) for module in modules if module.endswith(".apps")}
        for module in modules:
            if module == "characters.chargen" or module.startswith("characters.chargen."):
                if module != "characters.chargen.transitions":
                    constraints[module] = ("models", "views")
        offenders = []
        for module, forbidden in sorted(constraints.items()):
            for target in sorted(reachable(edges, module)):
                if any(segment in forbidden for segment in target.split(".")):
                    offenders.append(f"{module} -> {target}")
        self.assertEqual(
            offenders, [], "App-loading code reaches models or views:\n" + "\n".join(offenders)
        )
