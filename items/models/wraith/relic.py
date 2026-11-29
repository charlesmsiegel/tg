from django.db import models

from items.models.core.item import DerivedBackgroundCostMixin, ItemModel, background_cost_for_rating


class WraithRelic(DerivedBackgroundCostMixin, ItemModel):
    type = "wraith_relic"
    gameline = "wto"
    background_cost_rating_field = "level"

    level = models.IntegerField(default=1)
    background_cost = models.IntegerField(default=0)

    RELIC_TYPE_CHOICES = [
        ("common", "Common"),
        ("uncommon", "Uncommon"),
        ("rare", "Rare"),
        ("very_rare", "Very Rare"),
        ("legendary", "Legendary"),
    ]

    rarity = models.CharField(max_length=20, choices=RELIC_TYPE_CHOICES, default="common")

    # Properties
    pathos_cost = models.IntegerField(default=0, blank=True)

    class Meta:
        verbose_name = "Relic"
        verbose_name_plural = "Relics"

    def set_level(self, level):
        self.level = level
        self.background_cost = background_cost_for_rating(level)
        return True

    def has_level(self):
        return self.level != 0
