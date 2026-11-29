from django.urls import path

from locations.registry import registry
from locations.views.mage.chantry import (
    ChantryRemoveBackgroundView,
    ChantryRemoveEffectView,
    ChantryRemoveIntegratedEffectsDotView,
)

urls = registry.urls("mage", "update") + [
    path(
        "chantry/<int:pk>/remove-background/",
        ChantryRemoveBackgroundView.as_view(),
        name="chantry_remove_background",
    ),
    path(
        "chantry/<int:pk>/remove-ie-dot/",
        ChantryRemoveIntegratedEffectsDotView.as_view(),
        name="chantry_remove_ie_dot",
    ),
    path(
        "chantry/<int:pk>/remove-effect/",
        ChantryRemoveEffectView.as_view(),
        name="chantry_remove_effect",
    ),
]
