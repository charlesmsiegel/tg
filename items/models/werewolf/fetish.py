from django.db import models

from items.models.core.item import DerivedBackgroundCostMixin
from items.models.mage.wonder import Wonder


class Fetish(DerivedBackgroundCostMixin, Wonder):
    """Werewolf spirit item sharing Wonder's persisted rating and Resonance relations."""

    type = "fetish"
    gameline = "wta"

    gnosis = models.IntegerField(default=0)
    spirit = models.CharField(default="", max_length=100, blank=True)

    class Meta:
        verbose_name = "Fetish"
        verbose_name_plural = "Fetishes"
