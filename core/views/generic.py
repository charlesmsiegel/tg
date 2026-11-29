from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.utils.decorators import method_decorator
from django.views import View
from django.views.generic import DetailView, ListView

from core import access_policy
from core.cache import CACHE_TIMEOUT_LONG, cache_page_per_visitor
from core.permissions import Permission, PermissionManager
from core.views.public_object import can_view_public_card
from widgets.widgets.formset_manager import formset_manager_script_tag


@method_decorator(cache_page_per_visitor(CACHE_TIMEOUT_LONG), name="dispatch")
class CachedDetailView(DetailView):
    """DetailView with 15-minute caching for reference data.

    Use this for read-only detail views of reference models (Clan, Tribe,
    Sphere, etc.) that don't change during normal gameplay.

    Example:
        class SphereDetailView(CachedDetailView):
            model = Sphere
            template_name = "characters/mage/sphere/detail.html"
    """

    pass


@method_decorator(cache_page_per_visitor(CACHE_TIMEOUT_LONG), name="dispatch")
class CachedListView(ListView):
    """ListView with 15-minute caching for reference data.

    Use this for read-only list views of reference models (Clan, Tribe,
    Sphere, etc.) that don't change during normal gameplay.

    Example:
        class SphereListView(CachedListView):
            model = Sphere
            ordering = ["name"]
            template_name = "characters/mage/sphere/list.html"
    """

    pass


class DictView(View):
    view_mapping = {}
    model_class = None
    key_property = None
    default_redirect = None
    public_view_class = None
    protected_object = False
    chargen_router = False
    resolved_object = None

    def get_object(self, pk):
        if self.resolved_object is not None:
            return self.resolved_object
        return get_object_or_404(self.model_class, pk=pk)

    def handle_request(self, request, *args, **kwargs):
        obj = self.get_object(kwargs["pk"])
        is_read = request.method in {"GET", "HEAD"}
        can_view_full = (
            PermissionManager.user_has_permission(
                request.user, obj, Permission.VIEW_FULL, request=request
            )
            if (self.protected_object or self.chargen_router)
            else False
        )

        if self.protected_object and not can_view_full:
            if (
                is_read
                and self.public_view_class is not None
                and can_view_public_card(request, obj)
            ):
                denial = access_policy.authorize_route(
                    request, self.public_view_class, args, kwargs, subject=obj
                )
                if denial is not None:
                    return denial
                return self.public_view_class.as_view(
                    model_class=self.model_class, resolved_object=obj
                )(request, *args, **kwargs)

            raise Http404("Object not found")

        if self.chargen_router and self.is_valid_key(obj, getattr(obj, self.key_property)):
            can_edit = PermissionManager.user_has_permission(
                request.user, obj, Permission.EDIT_FULL, request=request
            )
            if not can_edit:
                if is_read and can_view_full:
                    return self.get_default_redirect(request, *args, subject=obj, **kwargs)

                raise Http404("Object not found")

        key = getattr(obj, self.key_property)

        if self.is_valid_key(obj, key):
            target = self.view_mapping[key]
            denial = access_policy.authorize_route(request, target, args, kwargs, subject=obj)
            if denial is not None:
                return denial
            return target.as_view()(request, *args, **kwargs)

        return self.get_default_redirect(request, *args, subject=obj, **kwargs)

    def get(self, request, *args, **kwargs):
        return self.handle_request(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        return self.handle_request(request, *args, **kwargs)

    def is_valid_key(self, obj, key):
        return key in self.view_mapping

    def get_default_redirect(self, request, *args, subject=None, **kwargs):
        if isinstance(self.default_redirect, str):
            return redirect(self.default_redirect)
        elif callable(self.default_redirect):
            denial = access_policy.authorize_route(
                request, self.default_redirect, args, kwargs, subject=subject
            )
            if denial is not None:
                return denial
            return self.default_redirect.as_view()(request, *args, **kwargs)
        raise ValueError("default_redirect must be a URL name or a view callable")


class MultipleFormsetsMixin:
    """
    Mixin for views that need to handle multiple formsets.

    Uses FormsetManager for dynamic add/remove functionality with data attributes.

    ID Conventions (aligned with FormsetManager):
    - Container: {prefix}_formset
    - Empty form: empty_{prefix}_form
    - Add button: data-formset-add="{prefix}"
    """

    formsets = {}
    _bound_formsets = None  # Cache for bound formsets during POST

    def get_formset_context(self, formset_class, formset_prefix, bound_formset=None):
        """Generate context for a given formset using FormsetManager conventions."""
        if bound_formset is not None:
            formset = bound_formset
        else:
            kwargs = self.get_formset_kwargs(formset_prefix)
            formset = formset_class(**kwargs)  # Initialize formset

            if len(formset.forms) == 0:
                kwargs["initial"] = [{}]
                formset = formset_class(**kwargs)  # Ensure at least one form exists

        empty_form = formset.empty_form  # Generate the "empty" form for cloning

        context = {
            "formset": formset,
            "formset_prefix": formset_prefix,
            # FormsetManager-aligned IDs
            "container_id": f"{formset_prefix}_formset",
            "empty_form_id": f"empty_{formset_prefix}_form",
            "empty_form": empty_form,  # Pass empty form to context
            # Legacy IDs for backwards compatibility
            "add_button_id": f"add_{formset_prefix}_form",
            "remove_button_class": f"remove_{formset_prefix}_form",
        }

        # Compatibility output for standalone formset consumers. Full pages
        # combine formset media in the shared base template.

        js_code = formset_manager_script_tag()

        return context, js_code

    def get_formset_kwargs(self, prefix):
        """
        Get kwargs for creating a formset. Override this method to pass custom
        kwargs like 'instance' for inline formsets.
        """
        kwargs = {"prefix": prefix}
        # If view has self.object (e.g., UpdateView), pass it as instance for inline formsets
        if hasattr(self, "object") and self.object is not None:
            kwargs["instance"] = self.object
        return kwargs

    def get_bound_formsets(self):
        """Create formsets bound to POST data. Caches result for reuse."""
        if self._bound_formsets is not None:
            return self._bound_formsets

        self._bound_formsets = {}
        for prefix, formset_class in self.formsets.items():
            kwargs = self.get_formset_kwargs(prefix)
            formset = formset_class(self.request.POST, **kwargs)
            if len(formset.forms) == 0:
                formset = formset_class(self.request.POST, initial=[{}], **kwargs)
            self._bound_formsets[prefix] = formset

        return self._bound_formsets

    def get_formsets(self):
        """Create and return all formsets defined in the view."""
        formsets_context = {}
        formsets_js = {}

        # Check if we have bound formsets (from POST) to preserve
        bound_formsets = getattr(self, "_bound_formsets", None)

        for prefix, formset_class in self.formsets.items():
            bound_formset = bound_formsets.get(prefix) if bound_formsets else None
            context, js_code = self.get_formset_context(formset_class, prefix, bound_formset)
            formsets_context[f"{prefix}_context"] = context
            formsets_js[f"{prefix}_js"] = js_code

        return formsets_context, formsets_js

    def get_context_data(self, **kwargs):
        """Add formsets and their context to the view context."""
        context = super().get_context_data(**kwargs)
        formsets_context, formsets_js = self.get_formsets()

        context.update(formsets_context)
        context.update(formsets_js)

        return context

    def form_valid(self, form):
        """Override to handle formsets saving logic."""
        # Get bound formsets from POST data
        bound_formsets = self.get_bound_formsets()

        for _prefix, formset in bound_formsets.items():
            if not formset.is_valid():
                return self.form_invalid(form)  # Handle invalid formsets
            formset.save()  # Save valid formsets

        return super().form_valid(form)

    def form_invalid(self, form):
        """Ensure bound formsets are preserved in context when form is invalid."""
        # Make sure bound formsets are available for get_context_data
        if self.request.method == "POST" and self._bound_formsets is None:
            self.get_bound_formsets()
        return super().form_invalid(form)

    def get_form_data(self, formset_prefix, blankable=None):
        """
        Return a list of dictionaries containing the input data for all forms in the formset
        identified by the given prefix. The method works with POST data.
        """
        if blankable is None:
            blankable = []
        formset_class = self.formsets.get(formset_prefix)

        if not formset_class:
            return []  # Return an empty list if the formset prefix does not exist

        # Initialize the formset with POST data
        formset = formset_class(self.request.POST, prefix=formset_prefix)

        # Collect data from each form in the formset
        forms_data = []
        for i, form in enumerate(formset.forms):
            sample = {}
            for key in form.fields.keys():
                if f"{formset_prefix}-{i}-{key}" in form.data:
                    sample[key] = form.data[f"{formset_prefix}-{i}-{key}"]
            if sample:
                forms_data.append(sample)
        forms_data = [
            x for x in forms_data if "" not in {v for k, v in x.items() if k not in blankable}
        ]
        return forms_data
