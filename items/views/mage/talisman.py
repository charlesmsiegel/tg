from django.views.generic import DetailView

from items.registry import registry

from .resonance import WonderResonanceContextMixin


class _TalismanDetailView(WonderResonanceContextMixin, DetailView):
    pass


TalismanDetailView = registry.view("items.Talisman", "detail")


TalismanListView = registry.view("items.Talisman", "list")
TalismanCreateView = registry.view("items.Talisman", "create")
TalismanUpdateView = registry.view("items.Talisman", "update")
