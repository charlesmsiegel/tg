from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, router, transaction

from items.models.core.item import DerivedBackgroundCostMixin, ItemModel


class Vessel(DerivedBackgroundCostMixin, ItemModel):
    """
    Magical container for storing Ba/Sekhem energy.
    Represents Background: Vessel for Mummy.
    Like a battery for spiritual power.
    """

    type = "vessel"
    gameline = "mtr"

    # ========================================
    # CAPACITY
    # ========================================

    rank = models.IntegerField(
        default=1,
        validators=[MinValueValidator(1), MaxValueValidator(10)],
        help_text="Quality/power of the vessel (1-10)",
    )

    background_cost = models.IntegerField(
        default=1,
        validators=[MinValueValidator(1), MaxValueValidator(10)],
        help_text="Background points (usually equals rank)",
    )

    # Storage capacity (Ba points)
    max_ba = models.IntegerField(
        default=10,
        validators=[MinValueValidator(1), MaxValueValidator(100)],
        help_text="Maximum Ba this vessel can store",
    )

    current_ba = models.IntegerField(
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        help_text="Current Ba stored",
    )

    # ========================================
    # VESSEL TYPE
    # ========================================

    VESSEL_TYPE_CHOICES = [
        ("canopic", "Canopic Jar"),
        ("scarab", "Scarab Amulet"),
        ("ankh", "Ankh"),
        ("crystal", "Crystal or Gemstone"),
        ("urn", "Ceremonial Urn"),
        ("statue", "Small Statue"),
        ("cartouche", "Cartouche"),
        ("other", "Other"),
    ]

    vessel_type = models.CharField(
        max_length=20,
        choices=VESSEL_TYPE_CHOICES,
        default="canopic",
        help_text="Form of the vessel",
    )

    # ========================================
    # TRANSFER PROPERTIES
    # ========================================

    # How much Ba can be transferred per turn
    transfer_rate = models.IntegerField(
        default=1,
        validators=[MinValueValidator(1), MaxValueValidator(10)],
        help_text="Ba per turn that can be added/withdrawn",
    )

    # Efficiency (some Ba might be lost in transfer)
    efficiency = models.IntegerField(
        default=100,
        validators=[MinValueValidator(50), MaxValueValidator(100)],
        help_text="Percentage of Ba retained during transfer (50-100%)",
    )

    # ========================================
    # SPECIAL PROPERTIES
    # ========================================

    is_portable = models.BooleanField(default=True, help_text="Can this vessel be easily carried?")

    requires_ritual = models.BooleanField(
        default=False, help_text="Does transferring Ba require a ritual?"
    )

    is_attuned = models.BooleanField(
        default=False,
        help_text="Is this vessel attuned to a specific mummy? (only they can use it)",
    )

    # If attuned, to whom?
    attuned_to = models.ForeignKey(
        "characters.Mummy",
        blank=True,
        null=True,
        on_delete=models.SET_NULL,
        related_name="attuned_vessels",
        help_text="Mummy this vessel is attuned to",
    )

    # ========================================
    # PHYSICAL DESCRIPTION
    # ========================================

    material = models.CharField(
        max_length=100,
        blank=True,
        help_text="Gold, alabaster, lapis lazuli, etc.",
    )

    inscriptions = models.TextField(blank=True, help_text="Hieroglyphic or magical inscriptions")

    # ========================================
    # HELPER METHODS
    # ========================================

    def store_ba(self, amount):
        """Store Ba in vessel, return actual amount stored"""
        space_available = self.max_ba - self.current_ba
        # Apply transfer rate limit
        amount = min(amount, self.transfer_rate)
        # Apply space limit
        amount_to_store = min(amount, space_available)
        # Apply efficiency
        actual_stored = int(amount_to_store * (self.efficiency / 100.0))

        self.current_ba += actual_stored
        self.save()
        return actual_stored

    def withdraw_ba(self, amount):
        """Withdraw Ba from vessel, return actual amount withdrawn"""
        # Apply transfer rate limit
        amount = min(amount, self.transfer_rate)
        # Apply current storage limit
        amount_to_withdraw = min(amount, self.current_ba)

        self.current_ba -= amount_to_withdraw
        self.save()
        return amount_to_withdraw

    def is_full(self):
        """Is the vessel at maximum capacity?"""
        return self.current_ba >= self.max_ba

    def is_empty(self):
        """Is the vessel depleted?"""
        return self.current_ba == 0

    def can_use(self, mummy):
        """Check if a mummy can use this vessel"""
        if self.is_attuned and self.attuned_to != mummy:
            return False
        return True

    def _derive_ba_capacity(self):
        if isinstance(self.rank, int):
            self.max_ba = self.rank * 10
            return self.max_ba
        return None

    def clean(self):
        super().clean()
        capacity = self._derive_ba_capacity()
        if capacity is not None and isinstance(self.current_ba, int) and self.current_ba > capacity:
            raise ValidationError(
                {"current_ba": f"Stored Ba cannot exceed this vessel's capacity of {capacity}."}
            )

    def save(
        self, force_insert=False, force_update=False, using=None, update_fields=None, **kwargs
    ):
        capacity_fields = {"rank", "current_ba"}
        skip_validation = kwargs.get("skip_validation", False)
        if update_fields is not None:
            update_fields = set(update_fields)
            update_fields.discard("max_ba")
            if "rank" in update_fields or ("current_ba" in update_fields and not skip_validation):
                update_fields.add("max_ba")
        kwargs.update(
            force_insert=force_insert,
            force_update=force_update,
            using=using,
            update_fields=update_fields,
        )
        omitted = capacity_fields - update_fields if update_fields else set()
        if not omitted or self.pk is None or skip_validation:
            return self._save_with_ba_capacity(**kwargs)

        # Validate the values that will remain in the database on a partial save.
        using = using or router.db_for_write(type(self), instance=self)
        kwargs["using"] = using
        with transaction.atomic(using=using):
            rows = type(self).objects.using(using).filter(pk=self.pk)
            if len(omitted) == 1:
                rows = rows.select_for_update()
            stored = rows.values(*omitted).first()
            if stored is None:
                return self._save_with_ba_capacity(**kwargs)
            unsaved = {name: getattr(self, name) for name in stored}
            for name, value in stored.items():
                setattr(self, name, value)
            try:
                return self._save_with_ba_capacity(**kwargs)
            finally:
                for name, value in unsaved.items():
                    setattr(self, name, value)

    def _save_with_ba_capacity(self, **kwargs):
        self._derive_ba_capacity()
        return super().save(**kwargs)

    save.alters_data = True

    # ========================================
    # URLS
    # ========================================

    class Meta:
        verbose_name = "Vessel"
        verbose_name_plural = "Vessels"
