from django.shortcuts import render
from django.views import View

from core.views.public_object import PublicObjectDetailView, render_public_object_list
from core.views.registry import RegistryDetailView
from items.forms.core.item_creation import ItemCreationForm
from items.models.core.item import ItemModel
from items.services.index import staff_item_index_context

__all__ = ["GenericItemDetailView", "ItemIndexView", "ItemModel"]


class GenericItemDetailView(RegistryDetailView):
    registry_app = "items"
    model_class = ItemModel
    public_view_class = PublicObjectDetailView


class ItemIndexView(View):
    def get(self, request, *args, **kwargs):
        if not (
            request.user.is_authenticated and (request.user.is_staff or request.user.is_superuser)
        ):
            return render_public_object_list(
                request,
                ItemModel,
                (
                    {"item_form": ItemCreationForm(user=request.user)}
                    if request.user.is_authenticated
                    else None
                ),
            )
        context = staff_item_index_context(
            chronicle_key=request.GET.get("chronicle"),
            line=request.GET.get("line"),
            page=request.GET.get("page"),
        )
        context["form"] = ItemCreationForm(user=request.user)
        return render(request, "items/index.html", context)
