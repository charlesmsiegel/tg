from django.views.generic import DetailView

from items.registry import registry

from .resonance import WonderResonanceContextMixin


class _CharmDetailView(WonderResonanceContextMixin, DetailView):
    pass


CharmDetailView = registry.view("items.Charm", "detail")


CharmListView = registry.view("items.Charm", "list")
CharmCreateView = registry.view("items.Charm", "create")
CharmUpdateView = registry.view("items.Charm", "update")
