from django.db import models

from items.models.core.item import DerivedBackgroundCostMixin, ItemModel, background_cost_for_rating


class WraithArtifact(DerivedBackgroundCostMixin, ItemModel):
    type = "wraith_artifact"
    gameline = "wto"
    background_cost_rating_field = "level"

    level = models.IntegerField(default=1)
    background_cost = models.IntegerField(default=0)

    ARTIFACT_TYPE_CHOICES = [
        ("soulforged", "Soulforged"),
        ("skin", "Skin Artifact"),
        ("spectre", "Spectre Artifact"),
        ("other", "Other"),
    ]

    artifact_type = models.CharField(
        max_length=20, choices=ARTIFACT_TYPE_CHOICES, default="soulforged"
    )

    # Soulforging materials
    MATERIAL_CHOICES = [
        ("soulsteel", "Soulsteel"),
        ("stygian_steel", "Stygian Steel"),
        ("necropolis_steel", "Necropolis Steel"),
        ("ash_iron", "Ash-Iron"),
        ("labyrinthine_adamas", "Labyrinthine Adamas"),
    ]

    material = models.CharField(max_length=30, choices=MATERIAL_CHOICES, default="soulsteel")

    # Properties
    corpus = models.IntegerField(default=0)
    pathos_cost = models.IntegerField(default=0)

    class Meta:
        verbose_name = "Artifact"
        verbose_name_plural = "Artifacts"

    def set_level(self, level):
        self.level = level
        self.background_cost = background_cost_for_rating(level)
        return True

    def has_level(self):
        return self.level != 0
