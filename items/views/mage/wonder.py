from django.core.exceptions import ValidationError
from django.views.generic import CreateView, DetailView, UpdateView

from core.mixins import MessageMixin
from items.registry import registry

from .resonance import WonderResonanceContextMixin


class _WonderDetailView(WonderResonanceContextMixin, DetailView):
    pass


WonderDetailView = registry.view("items.Wonder", "detail")


class _WonderFormValidationMixin(MessageMixin):
    def form_valid(self, form):
        try:
            return super().form_valid(form)
        except ValidationError as exc:
            form.add_error(None, exc.messages)
            return self.form_invalid(form)


class _WonderCreateView(_WonderFormValidationMixin, CreateView):
    """WonderForm selects its concrete model only after validation."""

    def form_valid(self, form):
        form.instance = form.save(commit=False)
        return super().form_valid(form)


WonderCreateView = registry.view("items.Wonder", "create")


class _WonderUpdateView(_WonderFormValidationMixin, UpdateView):
    pass


WonderListView = registry.view("items.Wonder", "list")
WonderUpdateView = registry.view("items.Wonder", "update")
