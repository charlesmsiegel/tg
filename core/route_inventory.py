"""Traverse Django's URL leaves and the view targets their routers can dispatch to.

Named leaves describe mounted URLs. Audit rows retain each branch and the
actual view object so each consumer can use routing evidence without resolving
a dotted name or inferring policy from a URL string.
"""

from collections.abc import Callable
from dataclasses import dataclass

from django.urls import URLPattern, URLResolver
from django.views import View

ROUTER_TARGET_ATTRS = ("view_mapping", "default_redirect", "public_view_class")
FALLBACK_BRANCHES = {"default_redirect": "<default>", "public_view_class": "<public>"}


@dataclass(frozen=True)
class NamedRoute:
    route: str
    namespaces: tuple[str, ...]
    pattern: URLPattern

    @property
    def name(self):
        if self.pattern.name:
            return ":".join((*self.namespaces, self.pattern.name))
        return None

    @property
    def view(self):
        callback = self.pattern.callback
        return getattr(callback, "view_class", None) or callback


@dataclass(frozen=True)
class RouterBranch:
    branch: str
    view: type | None
    error: str = ""
    chargen_step: bool = False


@dataclass(frozen=True)
class RoutedTarget:
    route: str
    branch: str
    name: str
    view: Callable | None
    gate: str
    login: str
    methods: str
    chargen_step: bool = False


def iter_patterns(patterns, prefix="", namespaces=()):
    """Yield each mounted leaf, including its enclosing namespace names."""
    for pattern in patterns:
        route = prefix + str(pattern.pattern)
        if isinstance(pattern, URLResolver):
            scope = (*namespaces, pattern.namespace) if pattern.namespace else namespaces
            yield from iter_patterns(pattern.url_patterns, route, scope)
        elif isinstance(pattern, URLPattern):
            yield NamedRoute(route, namespaces, pattern)


def is_chargen_step(router, attribute):
    return attribute == "view_mapping" and router.chargen_router


def descendants(view_class, trail=(), *, initkwargs=None, prefix=""):
    """Yield nested router branches while keeping malformed mappings visible."""
    # Named URL enumeration can be imported before the Django app registry is ready.
    from core.views.generic import DictView

    if not isinstance(view_class, type) or not issubclass(view_class, DictView):
        return
    # A mounted router can dispatch to the same class with its default kwargs.
    configuration = (view_class, bool(initkwargs))
    if configuration in trail:
        return
    try:
        router = view_class(**(initkwargs or {}))
    except Exception as exc:  # The audit records broken router definitions as rows.
        yield RouterBranch(f"{prefix}<router error>", None, str(exc))
        return

    for attr in ROUTER_TARGET_ATTRS:
        from_mapping = attr == "view_mapping"
        branch = "<mapping error>" if from_mapping else FALLBACK_BRANCHES[attr]
        try:
            value = getattr(router, attr)
            candidates = tuple(value.items()) if from_mapping else ((branch, value),)
        except Exception as exc:  # Continue auditing the other router attributes.
            yield RouterBranch(f"{prefix}{branch}", None, str(exc))
            continue
        for key, target in candidates:
            child_branch = f"{prefix}{key}"
            if target is None and not from_mapping:
                continue
            if attr == "default_redirect" and isinstance(target, str):
                continue
            if not isinstance(target, type) or not issubclass(target, View):
                yield RouterBranch(child_branch, None, repr(target))
                continue
            yield RouterBranch(child_branch, target, chargen_step=is_chargen_step(router, attr))
            yield from descendants(target, (*trail, configuration), prefix=f"{child_branch}/")


def _class_gate(view, initkwargs):
    from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin

    from core.mixins import (
        CharacterOwnerOrSTMixin,
        OwnerRequiredMixin,
        PermissionRequiredMixin,
        StorytellerRequiredMixin,
    )

    mro = view.__mro__
    if PermissionRequiredMixin in mro:
        permission = initkwargs.get(
            "required_permission", getattr(view, "required_permission", None)
        )
        return (f"Permission.{permission.name}" if permission else "permission unset"), "yes"
    if StorytellerRequiredMixin in mro:
        return "scoped StorytellerRequiredMixin", "yes"
    if CharacterOwnerOrSTMixin in mro:
        return "CharacterOwnerOrSTMixin", "yes"
    if OwnerRequiredMixin in mro:
        return "OwnerRequiredMixin", "yes"
    if LoginRequiredMixin in mro:
        return "LoginRequiredMixin", "yes"
    if UserPassesTestMixin in mro:
        return "UserPassesTestMixin", "unknown"
    return "none", "no"


def _describe(route, branch, view, *, error="", chargen_step=False, initkwargs=None):
    from core.access_policy import route_name

    if view is None:
        return RoutedTarget(route, branch, error, None, "mapping error", "no", "unknown")
    name = route_name(view)
    if not isinstance(view, type):
        return RoutedTarget(route, branch, name, view, "function/unknown", "unknown", "ANY*")
    initkwargs = initkwargs or {}
    gate, login = _class_gate(view, initkwargs)
    allowed = initkwargs.get("http_method_names", view.http_method_names)
    methods = [method.upper() for method in allowed if hasattr(view, method)]
    if "GET" in methods and "head" in allowed and "HEAD" not in methods:
        methods.append("HEAD")
    return RoutedTarget(route, branch, name, view, gate, login, ",".join(methods), chargen_step)


def walk(patterns):
    """Yield typed rows for each URL callback and reachable router target."""
    for leaf in iter_patterns(patterns):
        view = leaf.view
        kwargs = getattr(leaf.pattern.callback, "view_initkwargs", None)
        yield _describe(leaf.route, "", view, initkwargs=kwargs)
        for branch in descendants(view, initkwargs=kwargs):
            yield _describe(
                leaf.route,
                branch.branch,
                branch.view,
                error=branch.error,
                chargen_step=branch.chargen_step,
            )


def project_targets(rows):
    """Require an unambiguous, complete audit before using it to review policies."""
    from core.access_policy import PROJECT_PREFIXES

    targets = {}
    for row in rows:
        if row.view is None:
            raise ValueError(f"Invalid router target at {row.route} [{row.branch}]: {row.name}")
        if row.name.startswith(PROJECT_PREFIXES):
            existing = targets.setdefault(row.name, row.view)
            if existing is not row.view:
                raise ValueError(f"Policy name {row.name} identifies distinct routed views")
    return targets
