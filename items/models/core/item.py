from django.db import models

from core.models import Model, ModelManager, ModelQuerySet
from core.registry_urls import RegistryURLMixin


def background_cost_for_rating(rating, *, multiplier=1):
    """Price an item from its rating, optionally at a different rate per dot."""
    return rating if multiplier == 1 else rating * multiplier


class DerivedBackgroundCostMixin:
    """Keep an item's stored cost in step with its rating when that rating is saved."""

    background_cost_rating_field = "rank"

    def save(
        self, force_insert=False, force_update=False, using=None, update_fields=None, **kwargs
    ):
        rating_field = self.background_cost_rating_field
        if update_fields is not None:
            update_fields = set(update_fields)
            if rating_field in update_fields:
                update_fields.add("background_cost")
            else:
                # An in-memory rating excluded from this save cannot determine the stored cost.
                update_fields.discard("background_cost")

        # Model.save validates the entire instance, including fields outside update_fields.
        self.background_cost = background_cost_for_rating(getattr(self, rating_field))

        return super().save(
            force_insert=force_insert,
            force_update=force_update,
            using=using,
            update_fields=update_fields,
            **kwargs,
        )


class ItemQuerySet(ModelQuerySet):
    """Custom queryset for ItemModel with chainable query patterns."""

    # Inherits all methods from ModelQuerySet
    pass


# Create ItemModelManager from ModelManager to inherit polymorphic_ctype optimization
ItemModelManager = ModelManager.from_queryset(ItemQuerySet)


class ItemModel(RegistryURLMixin, Model):
    type = "item"

    owned_by = models.ManyToManyField("characters.CharacterModel", blank=True)
    located_at = models.ManyToManyField("locations.LocationModel", blank=True)

    objects = ItemModelManager()

    class Meta:
        verbose_name = "Item"
        verbose_name_plural = "Items"

    def owned_by_list(self):
        return list(self.owned_by.all())
