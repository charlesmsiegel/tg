from django.shortcuts import render
from django.views import View

from core.mixins import launch_chronicle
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
        user = request.user
        if not user.is_authenticated:
            return render_public_object_list(request, ItemModel)
        if not (user.is_staff or user.is_superuser):
            chronicle = launch_chronicle(request)
            return render_public_object_list(
                request,
                ItemModel,
                {
                    "item_form": ItemCreationForm(user=user),
                    "create_chronicle_id": str(chronicle.pk) if chronicle is not None else None,
                },
            )
        chronicle_key = request.GET.get("chronicle")
        context = staff_item_index_context(
            chronicle_key=chronicle_key,
            line=request.GET.get("line"),
            page=request.GET.get("page"),
        )
        context["form"] = ItemCreationForm(user=user)
        if chronicle_key == context["chronicle_key"] and context["selected_chronicle"] is not None:
            context["create_chronicle_id"] = chronicle_key
        return render(request, "items/index.html", context)
