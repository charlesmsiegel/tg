from django.views.generic import CreateView, DetailView

from core.mixins import prepare_created_object
from items.registry import registry

from .resonance import WonderResonanceContextMixin


class _WonderDetailView(WonderResonanceContextMixin, DetailView):
    pass


WonderDetailView = registry.view("items.Wonder", "detail")


class _WonderCreateView(CreateView):
    """WonderForm selects its concrete model only after validation."""

    def form_valid(self, form):
        form.instance = form.save(commit=False)
        prepare_created_object(form, self.request)
        return super().form_valid(form)


WonderCreateView = registry.view("items.Wonder", "create")


WonderListView = registry.view("items.Wonder", "list")
WonderUpdateView = registry.view("items.Wonder", "update")
