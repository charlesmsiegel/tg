from django.views.generic import DetailView

from items.registry import registry

from .resonance import WonderResonanceContextMixin


class _ArtifactDetailView(WonderResonanceContextMixin, DetailView):
    pass


ArtifactDetailView = registry.view("items.Artifact", "detail")


ArtifactListView = registry.view("items.Artifact", "list")
ArtifactCreateView = registry.view("items.Artifact", "create")
ArtifactUpdateView = registry.view("items.Artifact", "update")
