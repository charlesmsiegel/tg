"""Report dead-code candidates: URL names, views, templates, template tags, symbols.

Run: python scripts/find_dead_code.py [--section NAME]... [--format md|tsv] > dead-code.md
Sections: urls, views, templates, tags, symbols (default: all); --section repeats.
The script writes no files and needs no database: the default database is
pointed at in-memory SQLite before django.setup(). It does import every
project module and call get_*url() / get_template_names() on unsaved model
instances and bare views, so any side effects in those methods would run.
Importing this module has the same database side effect; run it as a script.
The pure AST/string heuristics live in scripts/dead_code_heuristics.py, which
has no import side effects and is unit-tested directly.
Failed runtime probes produce counted warnings on stderr. Otherwise negative
URL and template rows are unverified if a relevant probe could not run.
An incomplete project import aborts the report with a nonzero exit status.
Every row is a candidate for review, not a verdict: reflection, string-built
names and third-party conventions can hide real uses. The symbols section is
an explicit name-occurrence heuristic.
"""

# Django must initialize before model imports in this standalone script.
# ruff: noqa: E402

import argparse
import ast
import importlib
import inspect
import os
import re
import sys
from collections import Counter, defaultdict
from functools import cache
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "tg.settings")

import django
from django.conf import settings

# Never touch a real database: the scan needs none. Point the default database
# at in-memory SQLite before django.setup() runs any app code, and fail loudly
# rather than misconfigure a non-SQLite connection if the settings change.
if not settings.DATABASES["default"]["ENGINE"].endswith("sqlite3"):
    sys.exit("find_dead_code.py expects the default database to use SQLite")
settings.DATABASES["default"]["NAME"] = ":memory:"

django.setup()

from django.apps import AppConfig, apps
from django.db import models
from django.db.migrations import Migration
from django.template import Library
from django.template.backends.django import get_installed_libraries
from django.urls import NoReverseMatch, Resolver404, get_resolver, resolve, reverse
from django.views import View
from django.views.generic.base import TemplateResponseMixin

from characters.forms.core.character_creation import CharacterCreationForm
from characters.forms.core.group_creation import GROUP_TYPES
from characters.models.core.human import Human, full_character_route_name
from core.create_redirects import APP_NAMES, character_type_route_name
from core.local_apps import project_app_configs
from core.route_inventory import descendants, iter_patterns, walk
from core.views.generic import DictView
from core.views.object_type_redirect import ACTIONS, KINDS
from scripts.dead_code_heuristics import (
    ProbeWarnings,
    call_name,
    classify_dead_route,
    find_computed,
    named_pattern_exists,
    object_type_seed,
    pattern_regex,
)
from scripts.report_tables import emit_table

LOCAL_CONFIGS = project_app_configs(apps.get_app_configs(), ROOT)
LOCAL_APPS = tuple(sorted({c.name.split(".")[0] for c in LOCAL_CONFIGS}))
PROJECT_PKGS = (*LOCAL_APPS, "tg")
SKIP_DIRS = {
    "node_modules",
    "__pycache__",
    "docs",
    "logs",
    "collected_static",
    "staticfiles",
    "venv",
    "scripts",
}  # scripts/ holds tooling like this file, not app code
TEXT_EXTS = {".py", ".html", ".js", ".txt", ".xml"}
ERROR_TEMPLATES = {"400.html", "403.html", "403_csrf.html", "404.html", "500.html"}
QUOTED = re.compile(r"""(['"])([^'"\s{}%]{1,200})\1""")
IDENT = re.compile(r"[A-Za-z_]\w*")
LOAD_RE = re.compile(r"\{%\s*load\s+(.+?)\s*%\}")
INCLUDE_RE = re.compile(r"\{%\s*(include|extends)\s+(.+?)\s*%\}")
URL_TAG_RE = re.compile(r"\{%\s*url\s+(\S+)")
DECORATOR_SKIP = re.compile(r"register|receiver|shared_task|\.task\b")
NOT_URL_GETTERS = {"get_success_url", "get_gameline_for_url"}
# Only the inherited base implementations have the fixed full-sheet route recipe.
FULL_SHEET_ACTIONS = {
    Human.get_full_creation_url.__func__: "create",
    Human.get_full_update_url: "update",
}
# The object-type redirect view accepts the same actions for every supported kind.
INDEX_ACTIONS = {category: ACTIONS for category, _ in KINDS.values()}
# The character picker excludes CharacterCreationForm.EXCLUDED_TYPES, some of
# which the group picker still offers through GROUP_TYPES.
CHAR_NOT_OFFERED = set(CharacterCreationForm.EXCLUDED_TYPES).difference(GROUP_TYPES)
OBJECT_TYPE_STATUS = "dynamic: object-type index (resolve_object_type_url)"
TAG_HEADERS = ("Library", "Kind", "Name", "Defined at", "Template files using")
TAG_HEADERS += ("Python refs (non-test)", "Python refs (tests)", "Status")


def is_test_path(rel):
    parts = rel.split("/")
    name = parts[-1]
    return (
        "tests" in parts
        or name.startswith("test_")
        or name in {"tests.py", "conftest.py"}
        or name.endswith("_tests.py")
    )


def module_top(obj):
    return (getattr(obj, "__module__", "") or "").split(".")[0]


class Src:
    """One scanned text file plus (for Python) its AST-derived index."""

    def __init__(self, rel, text):
        self.rel, self.text = rel, text
        self.test = is_test_path(rel)
        self.migration = "/migrations/" in f"/{rel}"
        self.top = rel.split("/")[0]
        self.literals, self.code_idents, self.str_idents = set(), set(), set()
        self.computed, self.defs, self.object_types = [], [], []
        self.template_text = text  # for .py: only non-docstring string constants
        if rel.endswith(".py"):
            self.template_text = ""
            self._index_python()
        else:
            self.literals = {m.group(2) for m in QUOTED.finditer(text)}
            self.str_idents = set(IDENT.findall(text))

    def _index_python(self):
        try:
            tree = ast.parse(self.text)
        except SyntaxError as exc:
            print(f"warning: cannot parse {self.rel}: {exc}", file=sys.stderr)
            return
        skip = set()  # docstrings, __all__ entries and path(name=...) declarations
        for node in ast.walk(tree):
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
                skip.add(id(node.value))
            elif isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "__all__" for t in node.targets
            ):
                skip.update(id(n) for n in ast.walk(node.value))
            elif isinstance(node, ast.Call) and call_name(node) in {"path", "re_path"}:
                skip.update(id(k.value) for k in node.keywords if k.arg == "name")
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and (seed := object_type_seed(node)):
                self.object_types.append((*seed, node.lineno))
            if isinstance(node, ast.Name):
                self.code_idents.add(node.id)
            elif isinstance(node, ast.Attribute):
                self.code_idents.add(node.attr)
            elif (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and id(node) not in skip
            ):
                self.literals.add(node.value)
                if "{%" in node.value or "{{" in node.value:
                    self.template_text += node.value + "\n"
                self.literals.update(m.group(2) for m in QUOTED.finditer(node.value))
                self.str_idents.update(IDENT.findall(node.value))
        find_computed(tree, self.computed, None)
        for node in tree.body:
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                decorators = " ".join(ast.unparse(d) for d in node.decorator_list)
                kind = "class" if isinstance(node, ast.ClassDef) else "function"
                self.defs.append((node.name, kind, node.lineno, decorators))


def load_sources():
    sources = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
        for filename in sorted(filenames):
            path = Path(dirpath, filename)
            if path.suffix in TEXT_EXTS:
                rel = path.relative_to(ROOT).as_posix()
                sources.append(Src(rel, path.read_text(encoding="utf-8", errors="replace")))
    return sources


SOURCES = []


def scanned():
    """Non-test, non-migration sources: what counts as live application code."""
    return [s for s in SOURCES if not s.test and not s.migration]


def literal_files(test):
    index = defaultdict(set)
    for src in SOURCES:
        if src.test == test and not src.migration:
            for literal in src.literals:
                index[literal].add(src.rel)
    return index


def computed_items(kind):
    """(file:line, expression, regex, anchored) for string-built names of this kind."""
    wildcard = r"[\w:-]*" if kind == "url" else r".*"
    items = [
        (f"{s.rel}:{line}", expr, pattern_regex(parts, wildcard), bool(parts[0]))
        for s in scanned()
        for k, line, parts, expr in s.computed
        if k == kind
    ]
    for src in scanned():  # template-side expressions
        if src.rel.endswith(".py"):
            continue
        regex = URL_TAG_RE if kind == "url" else INCLUDE_RE
        for match in regex.finditer(src.text):
            expr = (
                match.group(1 if kind == "url" else 2).split(" with ")[0].split(" only")[0].strip()
            )
            if re.fullmatch(r"""(['"])[^'"]*\1""", expr):
                continue
            prefix = re.match(r"""(['"])([^'"]*)\1""", expr)
            parts = [prefix.group(2), None] if prefix else [None]
            line = src.text.count("\n", 0, match.start()) + 1
            items.append((f"{src.rel}:{line}", expr, pattern_regex(parts, wildcard), bool(prefix)))
    return items


def summarize(total, counts, extra=""):
    return total + "; " + ", ".join(f"{k}: {v}" for k, v in sorted(counts.items())) + extra


def review_table(title, computed, used_for):
    rows = {
        (where, expr, "yes" if anchored else "no (too broad)")
        for where, expr, _, anchored in computed
    }
    return title, ("Location", "Expression", used_for), rows


def audit_view(view):
    return view if isinstance(view, type) else inspect.unwrap(view)


def qualname(obj):
    return f"{obj.__module__}.{obj.__qualname__}"


@cache
def routed_views():
    return {
        audit_view(row.view) for row in walk(get_resolver().url_patterns) if row.view is not None
    }


def url_name_of(getter, subject, warnings):
    """Resolve what a URL getter returns back to its URL name (None if it cannot run)."""
    try:
        return resolve(urlsplit(getter()).path).view_name
    except Exception as exc:
        warnings.record("url_getter", subject, exc)
        return None


def absolute_url_name(model, warnings):
    subject = f"{qualname(model)}.get_absolute_url"
    try:
        if not hasattr(model, "get_absolute_url"):
            return None
        getter = model(pk=1).get_absolute_url
    except Exception as exc:
        warnings.record("model_instance", subject, exc)
        return None
    return url_name_of(getter, subject, warnings)


def model_url_names(warnings, resolver):
    """Evaluate every model get_*_url() method on unsaved instances (or the class)."""
    names = set()
    for model in apps.get_models():
        if module_top(model) not in LOCAL_APPS:
            continue
        instance = None
        for attr in dir(model):
            if not re.fullmatch(r"get_\w*url", attr) or attr in NOT_URL_GETTERS:
                continue
            subject = f"{qualname(model)}.{attr}"
            try:
                bound = getattr(model, attr)
                if not inspect.ismethod(bound) and instance is None:
                    instance = model(pk=1)
                target = bound if inspect.ismethod(bound) else getattr(instance, attr)
                action = FULL_SHEET_ACTIONS.get(getattr(target, "__func__", None))
                if action and not named_pattern_exists(
                    resolver, full_character_route_name(target.__self__, action)
                ):
                    continue  # The exact full-sheet name is absent from this URLconf.
            except Exception as exc:
                warnings.record("model_instance", subject, exc)
                continue
            names.add(url_name_of(target, subject, warnings))
    return names - {None}


def object_type_routes():
    """Route names resolve_object_type_url() builds for statically seeded ObjectType rows.

    Rows: (route name, category, gameline, type, action, seeded at, requested, problem).
    """
    seeds = {}  # prefer the populate_db seed over app-code get_or_create calls
    for src in sorted(scanned(), key=lambda s: s.top != "populate_db"):
        for name, category, gameline, line in src.object_types:
            seeds.setdefault((name, category, gameline), f"{src.rel}:{line}")
    url_names = {leaf.name for leaf in iter_patterns(get_resolver().url_patterns) if leaf.name}
    per_name = Counter((category, name) for name, category, _ in seeds)
    rows = []
    for (name, category, gameline), where in sorted(seeds.items()):
        config = settings.GAMELINES.get(gameline)
        namespace = "" if gameline == "wod" else f"{(config or {}).get('app_name', '?')}:"
        for action in sorted(ACTIONS):
            route_name = f"{APP_NAMES.get(category, '?')}:{namespace}{action}:{name}"
            problem = ""
            if category not in APP_NAMES or config is None:
                problem = "unsupported category/gameline"
            else:
                if category == "char":
                    route_name = character_type_route_name(name, gameline, action)
                try:
                    reverse(route_name)
                except NoReverseMatch:
                    exists = route_name in url_names
                    problem = "route needs URL arguments" if exists else "no such URL name"
            if per_name[(category, name)] > 1:
                problem += "; name seeded in several gamelines (404 unless gameline is posted)"
            requested = action in INDEX_ACTIONS.get(category, ()) and not (
                category == "char" and name in CHAR_NOT_OFFERED
            )
            requested = "yes" if requested else "no"
            rows.append((route_name, category, gameline, name, action, where, requested, problem))
    return rows


def section_urls(warnings):
    nontest, test = literal_files(False), literal_files(True)
    resolver = get_resolver()
    leaves = list(iter_patterns(resolver.url_patterns))
    referenced = set(nontest) | model_url_names(warnings, resolver)
    for literal in nontest:
        if literal.startswith("/") and "//" not in literal:
            try:
                referenced.add(resolve(urlsplit(literal).path).view_name)
            except Resolver404:
                continue  # a successfully checked path with no matching route
            except Exception as exc:
                warnings.record("literal_path", literal, exc)
    computed = computed_items("url")
    type_routes = object_type_routes()
    via_index = {r[0] for r in type_routes if r[6] == "yes" and not r[7].startswith(("no ", "uns"))}
    rows, counts = [], Counter()
    seen = set()
    routes = defaultdict(set)  # a dead name may share its path with a live one
    for leaf in leaves:
        if leaf.name in referenced:
            routes[leaf.route].add(leaf.name)

    @cache
    def alias_target(model):
        return absolute_url_name(model, warnings)

    for leaf in leaves:
        name, route = leaf.name, leaf.route
        view = audit_view(leaf.view)
        if not name or name in seen or module_top(view) not in LOCAL_APPS:
            continue
        seen.add(name)
        if name in referenced:
            counts["referenced"] += 1
            continue
        kind = "-"
        if name in via_index:
            status = OBJECT_TYPE_STATUS
        elif any(anchored and rx.match(name) for _, _, rx, anchored in computed):
            status = "dynamic (manual review)" + ("; tests reference it" if name in test else "")
        elif routes[route]:
            status = "path also reversed as " + ", ".join(sorted(routes[route]))
        else:
            status = "tests only" if name in test else "dead"
            kind = classify_dead_route(
                view, name, route, alias_target=alias_target, router_bases=(DictView,)
            )
        rows.append((name, route, qualname(view), status, kind))

    negative = {"dead", "tests only"}
    if any(
        warnings.count(category) for category in ("url_getter", "model_instance", "literal_path")
    ):
        # An unresolved getter can link to any route. Keep positive evidence and
        # qualify negative findings only after the last alias probe has run.
        rows = [
            (
                (
                    name,
                    route,
                    view,
                    "unverified: incomplete URL evidence",
                    kind if kind.startswith("(a)") else "-",
                )
                if status in negative
                else (name, route, view, status, kind)
            )
            for name, route, view, status, kind in rows
        ]
    dead_kinds = Counter(
        f"{status} {kind[:3]}" for _, _, _, status, kind in rows if status in negative
    )
    counts.update(status.split(" as ")[0].split(";")[0] for _, _, _, status, _ in rows)
    review = review_table("Computed URL names - manual review", computed, "Marks names dynamic")
    broken = [r for r in type_routes if r[7] and r[6] == "yes"]
    unrequested = [r[:6] + r[7:] for r in type_routes if r[7] and r[6] == "no"]
    extra = f"; {len(review[2])} computed"
    if dead_kinds:
        extra += "; dead/tests-only by kind: " + ", ".join(
            f"{k}: {v}" for k, v in sorted(dead_kinds.items())
        )
    extra += f"; seeded object-type routes failing: {len(broken)} requested by an index view"
    extra += f" (live 404s), {len(unrequested)} never requested"
    headers = ("URL name", "Route", "View", "Status", "Dead-route kind")
    broken_headers = ("Computed route name", "Category", "Gameline", "Type", "Action")
    broken_headers += ("Seeded at", "Problem")
    return summarize(f"{len(seen)} project URL names", counts, extra), [
        ("Unreferenced URL names", headers, rows),
        (
            "Seeded object types: index-requested route fails (live 404)",
            broken_headers,
            [r[:6] + r[7:] for r in broken],
        ),
        ("Seeded object types: unresolvable but never requested", broken_headers, unrequested),
        review,
    ]


def project_views():
    stack, found = [View], set()
    while stack:
        for sub in stack.pop().__subclasses__():
            if sub not in found:
                found.add(sub)
                stack.append(sub)
    views = {}
    for cls in found:
        if module_top(cls) in LOCAL_APPS and not is_test_path(
            cls.__module__.replace(".", "/") + ".py"
        ):
            try:
                path, line = inspect.getsourcefile(cls), inspect.getsourcelines(cls)[1]
            except (OSError, TypeError):  # built with type(): no source of its own
                continue
            views[cls] = f"{Path(path).resolve().relative_to(ROOT).as_posix()}:{line}"
    return views


def import_project_modules(warnings):
    for src in scanned():
        if src.rel.endswith(".py") and src.top in LOCAL_APPS:
            module = src.rel[:-3].replace("/", ".").removesuffix(".__init__")
            try:
                importlib.import_module(module)
            except Exception as exc:
                warnings.record("project_import", module, exc)
    if warnings.count("project_import"):
        raise SystemExit(1)


def code_ident_files(test=False, include_strings=False):
    index = defaultdict(set)
    for src in SOURCES:
        if src.test == test:
            for name in src.code_idents | (src.str_idents if include_strings else set()):
                index[name].add(src.rel)
    return index


@cache
def unrouted_views():
    """(rows, counts) for project view classes that no URL or router reaches."""
    views, routed = project_views(), routed_views()
    idents = code_ident_files()
    orphan_routers = {}  # targets reachable only through an unrouted DictView
    for cls in views:
        if cls not in routed:
            for branch in descendants(cls):
                if branch.view is not None:
                    orphan_routers.setdefault(branch.view, cls.__name__)
    rows, counts = [], defaultdict(int)
    for cls, where in views.items():
        if cls in routed:
            counts["routed"] += 1
            continue
        if any(cls in r.__mro__[1:] for r in routed if isinstance(r, type)):
            counts["base of routed"] += 1
            continue
        others = sorted(idents.get(cls.__name__, set()) - {where.split(":")[0]})
        if any(cls in v.__mro__[1:] for v in views):
            status = "base of unrouted views only"
        elif cls in orphan_routers:
            status = f"dead: only mapped by unrouted {orphan_routers[cls]}"
        elif others:
            status = f"referenced in code (review): {', '.join(others[:2])}"
        else:
            status = "dead"
        counts[status.split(":")[0]] += 1
        rows.append((cls, where, status))
    return rows, counts


def section_views():
    rows, counts = unrouted_views()
    table = [(qualname(cls), where, status) for cls, where, status in rows]
    summary = summarize(f"{sum(counts.values())} project view classes", counts)
    return summary, [("Unrouted view classes", ("View", "Defined at", "Status"), table)]


def view_template_names(view, warnings):
    if not (isinstance(view, type) and issubclass(view, TemplateResponseMixin)):
        return []
    try:
        instance = view()
        instance.request, instance.args, instance.kwargs, instance.object = None, (), {}, None
        model = getattr(view, "model", None)
        is_model = isinstance(model, type) and issubclass(model, models.Model)
        instance.object_list = model._default_manager.none() if is_model else []
        return list(instance.get_template_names())
    except Exception as exc:
        warnings.record("template_lookup", qualname(view), exc)
        return []


def template_dirs(local):
    configs = (
        LOCAL_CONFIGS if local else [c for c in apps.get_app_configs() if c not in LOCAL_CONFIGS]
    )
    dirs = [Path(c.path, "templates") for c in configs]
    if local:
        dirs += [Path(d) for engine in settings.TEMPLATES for d in engine.get("DIRS", [])]
    else:
        dirs.append(Path(django.__file__).parent / "forms" / "templates")
    return [d for d in dirs if d.is_dir()]


def template_names(local):
    names = {}
    for base in template_dirs(local):
        for path in sorted(base.rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                names.setdefault(
                    path.relative_to(base).as_posix(),
                    (
                        path.resolve().relative_to(ROOT).as_posix()
                        if path.resolve().is_relative_to(ROOT)
                        else str(path)
                    ),
                )
    return names


def section_templates(warnings):
    templates, framework = template_names(True), set(template_names(False)) | ERROR_TEMPLATES
    nontest, test = literal_files(False), literal_files(True)
    failed_before = warnings.count("template_lookup")
    runtime = {name for view in routed_views() for name in view_template_names(view, warnings)}
    incomplete = warnings.count("template_lookup") > failed_before
    computed = computed_items("template")
    dead_view_templates = {}  # template -> first unrouted view by name (stable output)
    for cls, where, status in sorted(unrouted_views()[0], key=lambda row: row[0].__name__):
        if status.startswith("dead"):
            for name in view_template_names(cls, warnings):
                dead_view_templates.setdefault(name, (cls.__name__, where.split(":")[0]))
    status_of, users_of = {}, {}
    for name, rel in templates.items():
        users = nontest.get(name, set()) - {rel}
        if name in runtime or name in framework:
            continue
        users_of[name] = users
        if users:
            continue
        if any(anchored and rx.match(name) for _, _, rx, anchored in computed):
            status_of[name] = "possibly dynamic"
        else:
            status_of[name] = "tests only" if name in test else "dead"
    changed = True
    while changed:  # propagate through templates/views that are themselves dead
        changed = False
        dead_files = {templates[n] for n, st in status_of.items() if st != "possibly dynamic"}
        for name, users in users_of.items():
            if name in status_of or not users:
                continue
            view_name, view_file = dead_view_templates.get(name, (None, None))
            if users <= dead_files:
                status_of[name] = "only referenced by dead templates"
            elif view_name and users <= dead_files | {view_file}:
                status_of[name] = f"only used by unrouted {view_name}"
            else:
                continue
            changed = True
    if incomplete:
        # A request-dependent routed view can select any template, including one
        # shared with another app or reached by an include from a candidate.
        status_of = {
            name: (
                status
                if status == "possibly dynamic"
                else "unverified: incomplete template evidence"
            )
            for name, status in status_of.items()
        }
    rows = [(name, templates[name], status) for name, status in status_of.items()]
    counts = Counter(
        re.sub(r"unrouted \w+", "unrouted view", status) for status in status_of.values()
    )
    counts["referenced"] = len(templates) - len(rows)
    review = review_table(
        "Computed template names - manual review", computed, "Marks possibly dynamic"
    )
    summary = summarize(
        f"{len(templates)} project templates", counts, f"; {len(review[2])} computed"
    )
    return summary, [("Unreferenced templates", ("Template", "File", "Status"), rows), review]


def loads_by_file(test):
    loads = defaultdict(set)
    for src in SOURCES:
        if src.test != test or src.migration or not src.rel.endswith((".html", ".txt", ".py")):
            continue
        for match in LOAD_RE.finditer(src.template_text):
            tokens = match.group(1).split()
            loads[src.rel].update(tokens[-1:] if "from" in tokens else tokens)
    return loads


def section_tags():
    builtins = {
        b for engine in settings.TEMPLATES for b in engine.get("OPTIONS", {}).get("builtins", [])
    }
    loads, test_loads = loads_by_file(False), loads_by_file(True)
    texts = {s.rel: s.template_text for s in SOURCES}
    lib_rows, tag_rows = [], []
    for lib, module_path in sorted(get_installed_libraries().items()):
        if module_path.split(".")[0] not in LOCAL_APPS:
            continue
        module = importlib.import_module(module_path)
        # Django itself loads a library through its module-level ``register``.
        register = getattr(module, "register", None)
        if not isinstance(register, Library):
            lib_rows.append((lib, module_path, 0, 0, "no `register` Library (review)"))
            continue
        users = (
            sorted(f for f, libs in loads.items() if lib in libs)
            if module_path not in builtins
            else list(texts)
        )
        test_users = sorted(f for f, libs in test_loads.items() if lib in libs)
        status = "loaded" if users else ("tests only" if test_users else "never loaded")
        lib_rows.append((lib, module_path, len(users), len(test_users), status))
        for kind, registry in (("tag", register.tags), ("filter", register.filters)):
            for name, func in sorted(registry.items()):
                func = inspect.unwrap(func)
                where = f"{module_path.replace('.', '/')}.py:{func.__code__.co_firstlineno}"
                usage = re.compile(
                    (r"\{%-?\s*" if kind == "tag" else r"\|\s*") + re.escape(name) + r"\b"
                )
                used = sum(1 for f in users if usage.search(texts.get(f, "")))
                py = [
                    s
                    for s in SOURCES
                    if s.rel.endswith(".py")
                    and module_path in s.text
                    and func.__name__ in s.code_idents
                    and s.rel != module_path.replace(".", "/") + ".py"
                ]
                py_nontest, py_test = sum(not s.test for s in py), sum(s.test for s in py)
                tag_status = (
                    "used" if used else ("unused (library never loaded)" if not users else "unused")
                )
                tag_rows.append((lib, kind, name, where, used, py_nontest, py_test, tag_status))
    unused_libs = sum(r[-1] != "loaded" for r in lib_rows)
    unused_tags = [r for r in tag_rows if r[-1] != "used"]
    summary = (
        f"{len(lib_rows)} project tag libraries, {unused_libs} not loaded by non-test code; "
        f"{len(tag_rows)} tags/filters, {len(unused_tags)} unused in templates"
    )
    lib_headers = ("Library", "Module", "Loaded in (files)", "Loaded in tests", "Status")
    return summary, [
        ("Tag libraries", lib_headers, lib_rows),
        ("Unused tags and filters", TAG_HEADERS, unused_tags),
    ]


def symbol_kind(module_name, name, kind):
    obj = getattr(sys.modules.get(module_name), name, None)
    if not isinstance(obj, type):
        return kind
    if issubclass(obj, View | AppConfig | Migration) or name == "Command":
        return None  # views: see the views section; framework-discovered classes
    return "model" if issubclass(obj, models.Model) else "class"


def section_symbols():
    # Migrations and populate_db count as references, never as definitions.
    refs = code_ident_files(include_strings=True)
    test_refs = code_ident_files(test=True, include_strings=True)
    rows = []
    for src in scanned():
        if not src.rel.endswith(".py") or src.top not in PROJECT_PKGS:
            continue
        module = src.rel[:-3].replace("/", ".").removesuffix(".__init__")
        for name, kind, line, decorators in src.defs:
            if name.startswith("__") or DECORATOR_SKIP.search(decorators):
                continue
            kind = symbol_kind(module, name, kind)
            if kind is None or refs.get(name):
                continue
            status = "only referenced from tests" if test_refs.get(name) else "unreferenced"
            rows.append((status, f"{module}.{name}", kind, f"{src.rel}:{line}"))
    headers = ("Symbol", "Kind", "Defined at")
    summary = summarize(
        "HEURISTIC (name occurrence only; same-named attributes elsewhere hide dead code)",
        Counter(row[0] for row in rows),
    )
    return summary, [
        (
            "Unreferenced symbols (heuristic)",
            headers,
            [r[1:] for r in rows if r[0] == "unreferenced"],
        ),
        (
            "Only referenced from tests (heuristic)",
            headers,
            [r[1:] for r in rows if r[0] != "unreferenced"],
        ),
    ]


SECTIONS = {
    "urls": section_urls,
    "views": section_views,
    "templates": section_templates,
    "tags": section_tags,
    "symbols": section_symbols,
}


def emit(section, summary, tables, fmt):
    print(f"## {section}\n\n**Summary:** {summary}\n" if fmt == "md" else f"# {section}\t{summary}")
    for title, headers, rows in tables:
        rows = sorted(rows, key=lambda r: tuple(str(v) for v in r))
        if fmt == "tsv":
            emit_table(
                ("section", "table", *headers), ((section, title, *row) for row in rows), fmt
            )
            continue
        print(f"### {title} ({len(rows)})\n")
        emit_table(headers, rows, fmt)
        print()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sections = sorted(SECTIONS)
    parser.add_argument("--section", choices=sections, action="append", help="repeatable")
    parser.add_argument("--format", choices=("md", "tsv"), default="md")
    args = parser.parse_args(argv)
    SOURCES[:] = load_sources()
    warnings = ProbeWarnings()
    try:
        import_project_modules(warnings)  # unrouted views/symbols must be loaded to be found
        if args.format == "md":
            print(
                "# Dead code report\n\nCandidates only; see each section's summary and statuses.\n"
            )
        for section in args.section or SECTIONS:
            report = SECTIONS[section]
            summary, tables = report(warnings) if section in {"urls", "templates"} else report()
            emit(section, summary, tables, args.format)
    finally:
        for line in warnings.lines():
            print(line, file=sys.stderr)


if __name__ == "__main__":
    main()
