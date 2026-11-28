"""One fail-closed evaluator for declared URL and DictView targets."""

from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse, HttpResponseNotAllowed, JsonResponse

from characters.models.core import CharacterModel
from core.models import CharacterTemplate
from core.permissions import Permission, PermissionManager
from core.route_policy_manifest import VIEW_POLICIES
from core.views.public_object import (
    PublicObjectDetailView,
    can_view_public_card,
    render_public_object_list,
)
from locations.models.core import LocationModel

PROJECT_PREFIXES = (
    "accounts.",
    "characters.",
    "core.",
    "game.",
    "items.",
    "locations.",
    "widgets.",
)

# Inventory labels for declared policies. Mixed policies can admit anonymous
# reads depending on the route, the object, or the dispatched target.
POLICY_LOGIN = {
    "ACCOUNT": "yes",
    "ACTION": "yes",
    "CHARGEN_STEP": "yes",
    "GAME": "mixed",
    "LOGIN": "yes",
    "OBJECT_ACTION": "yes",
    "OBJECT_CREATE": "yes",
    "OBJECT_DETAIL": "mixed",
    "OBJECT_LIST": "mixed",
    "OBJECT_ST_WRITE": "yes",
    "OBJECT_WRITE": "yes",
    "PUBLIC_CARD": "no",
    "PUBLIC_INDEX": "mixed",
    "PUBLIC_READ": "no",
    "ROUTER": "mixed",
    "STAFF_WRITE": "yes",
    "WIDGET": "yes",
}


def route_name(view):
    return f"{view.__module__}.{view.__name__}"


def route_policy(view):
    return view.__dict__.get("access_policy", VIEW_POLICIES.get(route_name(view)))


def _object(model, kwargs):
    pk = kwargs.get("pk")
    if pk is None:
        raise Http404("Object not found")
    try:
        return model.objects.get(pk=pk)
    except (model.DoesNotExist, ValueError, TypeError) as exc:
        raise Http404("Object not found") from exc


def authorize_route(request, view, args=(), kwargs=None, subject=None):
    """Return a safe response or None; raise on denied actions.

    `subject` is the already resolved polymorphic object from a DictView. It
    prevents a mapped step with a child model from checking the wrong row.
    """
    kwargs = kwargs or {}
    policy = route_policy(view)
    if policy is None:
        raise PermissionDenied("View has no declared access policy")

    if policy in {"PUBLIC_READ", "PUBLIC_INDEX", "PUBLIC_CARD", "ROUTER"}:
        return None
    if policy == "ACTION":
        # Method and login gate only; the action class authorizes its object.
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        if not request.user.is_authenticated:
            return HttpResponse("Login required", status=401, content_type="text/plain")
        return None
    if policy == "WIDGET":
        if not request.user.is_authenticated:
            return JsonResponse({"error": "Authentication required"}, status=401)
        return None
    if policy == "OBJECT_LIST":
        if not (
            request.user.is_authenticated and (request.user.is_staff or request.user.is_superuser)
        ) and request.method in {"GET", "HEAD"}:
            return render_public_object_list(request, view.model)
        return None
    if policy in {"LOGIN", "ACCOUNT", "GAME", "OBJECT_CREATE"}:
        if (
            policy == "GAME"
            and route_name(view) in {"game.views.SceneDetailView", "game.views.SceneListView"}
            and request.method in {"GET", "HEAD"}
        ):
            return None
        if not request.user.is_authenticated:
            return HttpResponse("Login required", status=401, content_type="text/plain")
        return None
    if policy == "STAFF_WRITE":
        if not request.user.is_authenticated:
            return HttpResponse("Login required", status=401, content_type="text/plain")
        if not (
            request.user.is_authenticated and (request.user.is_staff or request.user.is_superuser)
        ):
            raise PermissionDenied("Staff permission required")
        return None

    if policy == "CHARGEN_STEP":
        if subject is None:
            model = LocationModel if view.__module__.startswith("locations.") else CharacterModel
            subject = _object(model, kwargs)
        if not PermissionManager.user_has_permission(
            request.user, subject, Permission.EDIT_FULL, request=request
        ) or getattr(subject, "status", None) not in {"Un", "Rev"}:
            raise Http404("Object not found")
        return None

    model = getattr(view, "model", None)
    if model is None:
        raise PermissionDenied("Policy requires a model")
    obj = subject if subject is not None else _object(model, kwargs)
    if policy == "OBJECT_DETAIL":
        if PermissionManager.user_has_permission(
            request.user, obj, Permission.VIEW_FULL, request=request
        ):
            return None
        if request.method not in {"GET", "HEAD"} or not can_view_public_card(request, obj):
            raise Http404("Object not found")

        return PublicObjectDetailView.as_view(model_class=model, resolved_object=obj)(
            request, *args, **kwargs
        )
    if policy in {"OBJECT_WRITE", "OBJECT_ACTION", "OBJECT_ST_WRITE"}:
        if policy == "OBJECT_ST_WRITE" and not PermissionManager.user_has_scoped_editor_role(
            request.user, obj, request=request
        ):
            raise PermissionDenied("A storyteller for this chronicle is required")
        if (
            isinstance(obj, CharacterTemplate)
            and obj.is_official
            and not (
                PermissionManager.user_has_scoped_editor_role(request.user, obj, request=request)
            )
        ):
            raise PermissionDenied("Official templates require a scoped editor")
        if not PermissionManager.user_has_permission(
            request.user, obj, Permission.EDIT_FULL, request=request
        ):
            raise PermissionDenied("Cannot edit this object")
        if request.method in {"POST", "PUT", "PATCH"} and not (
            request.user.is_staff or request.user.is_superuser
        ):
            forbidden = {
                "owner",
                "chronicle",
                "gameline",
                "status",
                "npc",
                "xp",
                "freebies_approved",
                "approved",
                "approved_by",
            }
            submitted = forbidden.intersection(request.POST)
            if policy in {"OBJECT_WRITE", "OBJECT_ST_WRITE"}:
                form_class = getattr(view, "form_class", None)
                form_fields = set(getattr(form_class, "base_fields", {}))
                form_fields.update(getattr(view, "fields", ()) or ())
                submitted |= {
                    field
                    for field in {"npc", "freebies_approved"}
                    if field in form_fields
                    and field not in request.POST
                    and bool(getattr(obj, field, False))
                }
            for field in submitted:
                posted = request.POST.get(field, "")
                if field in {"owner", "chronicle", "approved_by"}:
                    current_id = getattr(obj, f"{field}_id", None)
                    current = "" if current_id is None else str(current_id)
                    unchanged = posted == current
                elif field in {"npc", "freebies_approved"}:
                    unchanged = (posted.lower() in {"1", "true", "on", "yes"}) == bool(
                        getattr(obj, field, False)
                    )
                else:
                    unchanged = posted == str(getattr(obj, field, ""))
                if not unchanged:
                    raise PermissionDenied(
                        "Approval and ownership fields require a dedicated action"
                    )
        return None
    raise PermissionDenied("Unknown access policy")
