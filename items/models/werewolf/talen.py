from django.db import models

from items.models.core.item import DerivedBackgroundCostMixin
from items.models.mage.wonder import Wonder


class Talen(DerivedBackgroundCostMixin, Wonder):
    """
    Talens are one-use spirit-infused items. Unlike Fetishes, which can be
    used multiple times, Talens are consumed or destroyed after a single use.
    The Wonder parent provides the persisted rating and Resonance relations.
    """

    type = "talen"
    gameline = "wta"

    gnosis = models.IntegerField(default=0)
    spirit = models.CharField(default="", max_length=200, blank=True)

    class Meta:
        verbose_name = "Talen"
        verbose_name_plural = "Talens"
