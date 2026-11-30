from functools import cached_property, partial
from http import HTTPStatus

from django.db import transaction

from core.mixins import launch_chronicle
from core.model_registry import RegistryViewMixin
from game.security import filter_readable_characters, filter_readable_locations
from items.forms.core.placement import ItemPlacementForm
from items.models.core.item import ItemModel


class ItemRegistryViewMixin(RegistryViewMixin):
    @cached_property
    def item_placement_form(self):
        submitted = self.request.method == "POST"
        return ItemPlacementForm(
            self.request.POST if submitted else None,
            user=self.request.user,
            launch=launch_chronicle(self.request, required=submitted),
            prefix="placement",
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        if issubclass(self.model, ItemModel):
            if self.registry_action == "create":
                context["item_placement_form"] = self.item_placement_form
                context["additional_fields_template"] = "items/core/item/placement_fields.html"
            elif self.registry_action == "detail":
                context["item_holders"] = filter_readable_characters(
                    self.request.user, self.object.owned_by.all()
                )
                context["item_locations"] = filter_readable_locations(
                    self.request.user, self.object.located_at.all()
                )
        return context

    def form_valid(self, form):
        if self.registry_action != "create" or not issubclass(self.model, ItemModel):
            return super().form_valid(form)

        placement = self.item_placement_form
        if not placement.is_valid():
            return self.form_invalid(form)

        with transaction.atomic():
            if form.instance is None:
                form.instance = form.save(commit=False)
            form.instance.chronicle = placement.cleaned_data["chronicle"]
            response = super().form_valid(form)
            if response.status_code == HTTPStatus.FOUND:
                holders = placement.cleaned_data["owned_by"]
                locations = placement.cleaned_data["located_at"]
                if holders:
                    self.object.owned_by.add(*holders)
                if locations:
                    self.object.located_at.add(*locations)
            return response

    def _send_success_message(self, message):
        send = super()._send_success_message
        if self.registry_action == "create" and issubclass(self.model, ItemModel):
            transaction.on_commit(partial(send, message))
        else:
            send(message)
