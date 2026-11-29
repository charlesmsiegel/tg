from django.views.generic import DetailView

from items.registry import registry

from .resonance import WonderResonanceContextMixin


class _PeriaptDetailView(WonderResonanceContextMixin, DetailView):
    pass


PeriaptDetailView = registry.view("items.Periapt", "detail")


PeriaptListView = registry.view("items.Periapt", "list")
PeriaptCreateView = registry.view("items.Periapt", "create")
PeriaptUpdateView = registry.view("items.Periapt", "update")
