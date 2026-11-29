from typing import Any

from items.models.mage.wonder import WonderResonanceRating


class WonderResonanceContextMixin:
    """Load ratings and Resonance names for the shared Wonder detail template."""

    def get_context_data(self, **kwargs) -> dict[str, Any]:
        context = super().get_context_data(**kwargs)
        context["resonance"] = (
            WonderResonanceRating.objects.filter(wonder=self.object)
            .select_related("resonance")
            .order_by("resonance__name")
        )
        return context
