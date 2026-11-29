"""
XP Spending Service base classes and infrastructure.

This module provides the core architecture for XP spending operations,
including the metaclass for handler inheritance, factory pattern, and
the base HumanXPSpendingService with common handlers.

Also provides apply/deny infrastructure for processing approved/denied
XP spending requests.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from characters.costs import get_meritflaw_xp_cost, get_xp_cost
from characters.models.core.ability_block import Ability
from characters.models.core.attribute_block import Attribute
from characters.models.core.background_block import Background, BackgroundRating
from characters.models.core.merit_flaw_block import MeritFlaw
from characters.services.trait_names import split_background_trait_name

if TYPE_CHECKING:
    from game.models import XPSpendingRequest


@dataclass(frozen=True)
class XPSpendQuote:
    """A priced trait change before any XP is reserved."""

    trait: str
    trait_name: str
    trait_type: str
    trait_value: int
    cost: int
    message: str


@dataclass
class XPSpendResult:
    """Result of an XP spending operation."""

    success: bool
    trait: str
    cost: int
    message: str
    error: str | None = None
    request: XPSpendingRequest | None = None

    @classmethod
    def fail(cls, error):
        return cls(success=False, trait="", cost=0, message="", error=error)


@dataclass
class XPApplyResult:
    """Result of applying or denying an XP spending request."""

    success: bool
    trait: str
    message: str
    error: str | None = None


def handler(category: str):
    """
    Decorator to register a method as an XP spending handler for a category.

    Works with XPSpendingServiceMeta to properly register handlers per-class
    while supporting inheritance.

    Args:
        category: The category name this handler processes (e.g., "Attribute", "Ability")

    Returns:
        Decorator function that marks the method with its category
    """

    def decorator(func):
        func._xp_handler_category = category
        return func

    return decorator


def applier(category: str):
    """
    Decorator to register a method as an XP apply handler for a trait type.

    Works with XPSpendingServiceMeta to properly register appliers per-class
    while supporting inheritance. Used when approving XP spending requests.

    Args:
        category: The trait_type this applier processes (e.g., "attribute", "ability")
                  Must match the trait_type stored in XPSpendingRequest

    Returns:
        Decorator function that marks the method with its category
    """

    def decorator(func):
        func._xp_applier_category = category
        return func

    return decorator


class XPSpendingServiceMeta(type):
    """
    Metaclass that ensures each subclass gets its own handler and applier registries
    with parent handlers/appliers inherited.

    This fixes the broken decorator pattern in the original implementation
    where decorators modified the base class dict instead of the subclass.
    """

    def __new__(mcs, name, bases, namespace):
        cls = super().__new__(mcs, name, bases, namespace)

        # Start with empty dicts for this class
        handlers = {}
        appliers = {}

        # Inherit handlers and appliers from parent classes
        for base in bases:
            if hasattr(base, "_handlers") and isinstance(base._handlers, dict):
                handlers.update(base._handlers)
            if hasattr(base, "_appliers") and isinstance(base._appliers, dict):
                appliers.update(base._appliers)

        # Register any methods decorated with @handler or @applier in this class
        for attr_name, attr_value in namespace.items():
            if hasattr(attr_value, "_xp_handler_category"):
                handlers[attr_value._xp_handler_category] = attr_name
            if hasattr(attr_value, "_xp_applier_category"):
                appliers[attr_value._xp_applier_category] = attr_name

        # Also check for handlers/appliers defined in the class after creation
        # (handles methods defined via other means)
        for attr_name in dir(cls):
            if attr_name.startswith("_"):
                try:
                    attr_value = getattr(cls, attr_name)
                    if hasattr(attr_value, "_xp_handler_category"):
                        if attr_value._xp_handler_category not in handlers:
                            handlers[attr_value._xp_handler_category] = attr_name
                    if hasattr(attr_value, "_xp_applier_category"):
                        if attr_value._xp_applier_category not in appliers:
                            appliers[attr_value._xp_applier_category] = attr_name
                except AttributeError:
                    pass

        cls._handlers = handlers
        cls._appliers = appliers
        return cls


class XPSpendingService(metaclass=XPSpendingServiceMeta):
    """
    Abstract base service class for XP spending operations.

    Uses a handler registry pattern with proper inheritance support
    via the XPSpendingServiceMeta metaclass.

    Provides:
    - quote(): Price a proposed spend without writes
    - spend(): Create pending XP spending requests
    - apply(): Apply approved XP spending requests
    - deny(): Deny and refund XP spending requests
    """

    _handlers: dict[str, str] = {}
    _appliers: dict[str, str] = {}

    def __init__(self, character):
        """
        Initialize the service with a character.

        Args:
            character: The character spending XP
        """
        self.character = character

    def spend(
        self,
        category: str,
        example: Any = None,
        value: int | None = None,
        note: str = "",
        **kwargs,
    ) -> XPSpendResult:
        """Price a trait change, deduct its XP and return the pending request."""
        try:
            with transaction.atomic():
                quote = self._price(category, example, value, note, **kwargs)
                if isinstance(quote, XPSpendResult):
                    return quote
                request = self._file_request(quote)
        except ValidationError as error:
            return XPSpendResult.fail(str(error))
        return XPSpendResult(
            success=True,
            trait=quote.trait,
            cost=quote.cost,
            message=quote.message,
            request=request,
        )

    def quote(
        self,
        category: str,
        example: Any = None,
        value: int | None = None,
        note: str = "",
        **kwargs,
    ) -> XPSpendQuote | XPSpendResult:
        """Price the selection and validate its debit without writing."""
        try:
            quote = self._price(category, example, value, note, **kwargs)
            if isinstance(quote, XPSpendQuote):
                self.character.validate_xp_spend(quote.cost)
        except ValidationError as error:
            return XPSpendResult.fail(str(error))
        return quote

    def _price(self, category, example, value, note, **kwargs) -> XPSpendQuote | XPSpendResult:
        handler_name = self._handlers.get(category)
        if handler_name is None:
            return XPSpendResult.fail(f"Unknown XP category: {category}")

        handler_method = getattr(self, handler_name, None)
        if handler_method is None:
            return XPSpendResult.fail(f"Handler not implemented: {handler_name}")
        return handler_method(example=example, value=value, note=note, **kwargs)

    def _file_request(self, quote: XPSpendQuote) -> XPSpendingRequest:
        return self.character.spend_xp(
            trait_name=quote.trait_name,
            trait_display=quote.trait,
            cost=quote.cost,
            category=quote.trait_type,
            trait_value=quote.trait_value,
        )

    def apply(self, xp_request, approver) -> XPApplyResult:
        """
        Apply an approved XP spending request.

        Looks up the appropriate applier based on the request's trait_type,
        then applies the trait change to the character.

        Args:
            xp_request: XPSpendingRequest instance to apply
            approver: User approving the request

        Returns:
            XPApplyResult with success/failure info
        """
        trait_type = xp_request.trait_type
        applier_name = self._appliers.get(trait_type)

        if applier_name is None:
            return XPApplyResult(
                success=False,
                trait=xp_request.trait_name,
                message="",
                error=f"Unknown trait type for apply: {trait_type}",
            )

        applier_method = getattr(self, applier_name, None)
        if applier_method is None:
            return XPApplyResult(
                success=False,
                trait=xp_request.trait_name,
                message="",
                error=f"Applier not implemented: {applier_name}",
            )

        try:
            return applier_method(xp_request=xp_request, approver=approver)
        except Exception as e:
            return XPApplyResult(
                success=False,
                trait=xp_request.trait_name,
                message="",
                error=str(e),
            )

    def deny(self, xp_request, denier) -> XPApplyResult:
        """
        Deny an XP spending request and refund the XP.

        Args:
            xp_request: XPSpendingRequest instance to deny
            denier: User denying the request

        Returns:
            XPApplyResult with success/failure info
        """
        # Refund the XP cost
        self.character.xp += xp_request.cost
        self.character.save()

        # Mark as denied
        xp_request.approved = "Denied"
        xp_request.approved_by = denier
        xp_request.approved_at = timezone.now()
        xp_request.save()

        return XPApplyResult(
            success=True,
            trait=xp_request.trait_name,
            message=f"Denied and refunded {xp_request.cost} XP for {xp_request.trait_name}",
        )

    @property
    def available_categories(self) -> list[str]:
        """Return list of XP categories this service supports."""
        return list(self._handlers.keys())

    @property
    def available_appliers(self) -> list[str]:
        """Return list of trait types this service can apply."""
        return list(self._appliers.keys())


class XPSpendingServiceFactory:
    """
    Factory to get the correct XP spending service for any character instance.

    Uses character.type to determine which service class to instantiate.
    """

    _service_map: dict[str, type[XPSpendingService]] = {}

    @classmethod
    def register(cls, character_type: str, service_class: type[XPSpendingService]):
        """
        Register a service class for a character type.

        Args:
            character_type: The character.type string (e.g., "mage", "vampire")
            service_class: The XPSpendingService subclass to use
        """
        cls._service_map[character_type] = service_class

    @classmethod
    def get_service(cls, character) -> XPSpendingService:
        """
        Get the appropriate XP spending service for a character.

        Args:
            character: Any Character instance

        Returns:
            Appropriate XPSpendingService subclass instance
        """
        char_type = character.type
        service_class = cls._service_map.get(char_type, HumanXPSpendingService)
        return service_class(character)

    @classmethod
    @contextmanager
    def locked(cls, character):
        """Yield a service bound to a row-locked, freshly read ``character``.

        Opens a transaction and re-reads the character with
        ``select_for_update()`` so concurrent spends serialize and each sees
        the other's deduction. Views spend through this; unit tests may still
        build services around in-memory instances with ``get_service``.
        """
        with transaction.atomic():
            fresh = type(character).objects.select_for_update().get(pk=character.pk)
            yield cls.get_service(fresh)

    @classmethod
    def get_categories_for_character(cls, character) -> list[str]:
        """Get available XP categories for a character type."""
        service = cls.get_service(character)
        return service.available_categories


class HumanXPSpendingService(XPSpendingService):
    """
    XP spending service for Human characters.

    Provides common handlers that all character types share:
    - Attribute
    - Ability
    - New Background
    - Existing Background
    - Willpower
    - MeritFlaw
    """

    @handler("Attribute")
    def _handle_attribute(self, example, **kwargs) -> XPSpendQuote:
        """Handle attribute XP spending."""
        trait = example.name
        current_value = getattr(self.character, example.property_name)
        new_value = current_value + 1

        # Calculate cost: multiplier × current value
        # Note: Attributes should never be 0 in WoD; formula handles edge case
        cost = get_xp_cost("attribute") * current_value

        return XPSpendQuote(
            trait_name=example.property_name,
            trait=trait,
            cost=cost,
            trait_type="attribute",
            trait_value=new_value,
            message=f"Spent {cost} XP on {trait}",
        )

    @handler("Ability")
    def _handle_ability(self, example, **kwargs) -> XPSpendQuote:
        """Handle ability XP spending."""
        trait = example.name
        current_value = getattr(self.character, example.property_name)
        new_value = current_value + 1

        # Calculate cost: multiplier × current value (new ability = 3)
        if current_value == 0:
            cost = get_xp_cost("new_ability")
        else:
            cost = get_xp_cost("ability") * current_value

        return XPSpendQuote(
            trait_name=example.property_name,
            trait=trait,
            cost=cost,
            trait_type="ability",
            trait_value=new_value,
            message=f"Spent {cost} XP on {trait}",
        )

    @handler("Background")
    def _handle_background(self, example, note="", **kwargs) -> XPSpendQuote:
        """Handle background XP spending.

        Automatically detects new vs existing background based on example type:
        - Background model = new background (will create BackgroundRating)
        - BackgroundRating model = existing background (increase rating)
        """
        is_new = isinstance(example, Background)

        if is_new:
            # New background - example is a Background model
            if note:
                trait = example.name + f" ({note})"
            else:
                trait = example.name
            new_value = 1

            # New background base cost, apply background multiplier
            multiplier = example.multiplier if hasattr(example, "multiplier") else 1
            cost = get_xp_cost("new_background") * multiplier

            return XPSpendQuote(
                trait_name="",
                trait=trait,
                cost=cost,
                trait_type="new-background",
                trait_value=new_value,
                message=f"Spent {cost} XP on new background {trait}",
            )
        else:
            # Existing background - example is a BackgroundRating model
            trait = example.bg.name + (f" ({example.note})" if example.note else "")
            current_value = example.rating
            new_value = current_value + 1

            # Calculate cost: multiplier × current value, apply background multiplier
            bg_multiplier = example.bg.multiplier if hasattr(example.bg, "multiplier") else 1
            cost = get_xp_cost("background") * current_value * bg_multiplier

            return XPSpendQuote(
                trait_name="",
                trait=trait,
                cost=cost,
                trait_type="background",
                trait_value=new_value,
                message=f"Spent {cost} XP on {trait}",
            )

    # Legacy handlers for backward compatibility
    @handler("New Background")
    def _handle_new_background(self, example, note="", **kwargs) -> XPSpendQuote:
        """Legacy handler - redirects to unified Background handler."""
        return self._handle_background(example, note=note, **kwargs)

    @handler("Existing Background")
    def _handle_existing_background(self, example, **kwargs) -> XPSpendQuote:
        """Legacy handler - redirects to unified Background handler."""
        return self._handle_background(example, **kwargs)

    @handler("Willpower")
    def _handle_willpower(self, **kwargs) -> XPSpendQuote:
        """Handle willpower XP spending."""
        trait = "Willpower"
        current_value = self.character.willpower
        new_value = current_value + 1

        # Calculate cost: multiplier × current value
        cost = get_xp_cost("willpower") * current_value

        return XPSpendQuote(
            trait_name="willpower",
            trait=trait,
            cost=cost,
            trait_type="willpower",
            trait_value=new_value,
            message=f"Spent {cost} XP on Willpower",
        )

    @handler("MeritFlaw")
    def _handle_merit_flaw(self, example, value=None, **kwargs) -> XPSpendQuote | XPSpendResult:
        """Handle merit/flaw XP spending."""
        trait = example.name
        if value not in example.get_ratings():
            return XPSpendResult(
                success=False,
                trait=trait,
                cost=0,
                message="",
                error=f"Invalid rating for {trait}.",
            )
        current_rating = self.character.mf_rating(example)

        # Calculate cost: 3 × |new_rating - current_rating|
        cost = get_meritflaw_xp_cost(current_rating, value)

        return XPSpendQuote(
            trait_name="",
            trait=trait,
            cost=cost,
            trait_type="meritflaw",
            trait_value=value,
            message=f"Spent {cost} XP on {trait}",
        )

    # =========================================================================
    # APPLIERS - Apply approved XP spending requests
    # =========================================================================

    @applier("attribute")
    def _apply_attribute(self, xp_request, approver) -> XPApplyResult:
        """Apply approved attribute XP spending."""
        att = Attribute.objects.get(name=xp_request.trait_name)
        self.character.approve_xp_spend(
            xp_request.id, att.property_name, xp_request.trait_value, approver
        )
        return XPApplyResult(
            success=True,
            trait=xp_request.trait_name,
            message=f"Approved {att.name} increase to {xp_request.trait_value}",
        )

    @applier("ability")
    def _apply_ability(self, xp_request, approver) -> XPApplyResult:
        """Apply approved ability XP spending."""
        abb = Ability.objects.get(name=xp_request.trait_name)
        self.character.approve_xp_spend(
            xp_request.id, abb.property_name, xp_request.trait_value, approver
        )
        return XPApplyResult(
            success=True,
            trait=xp_request.trait_name,
            message=f"Approved {abb.name} increase to {xp_request.trait_value}",
        )

    @applier("background")
    def _apply_background(self, xp_request, approver) -> XPApplyResult:
        """Apply approved existing background XP spending.

        The request stores only the display name the rating had when the player
        spent the XP. If no rating matches it now (renamed, deleted, or the note
        changed), or the rating no longer sits one dot below the value the
        player paid for, the approval is refused and the request stays pending
        so the storyteller sees why and the XP is not lost.
        """
        trait_name = xp_request.trait_name
        bg_name, note = split_background_trait_name(trait_name)

        bgr = self.character.backgrounds.filter(bg__name=bg_name, note=note).first()
        if bgr is None:
            return XPApplyResult(
                success=False,
                trait=trait_name,
                message="",
                error=f"No background rating matches {trait_name}; deny the request to refund it.",
            )
        if bgr.rating + 1 != xp_request.trait_value:
            return XPApplyResult(
                success=False,
                trait=trait_name,
                message="",
                error=(
                    f"{trait_name} is now rated {bgr.rating}, but the request paid for"
                    f" rating {xp_request.trait_value}; deny the request to refund it."
                ),
            )
        bgr.rating = xp_request.trait_value
        bgr.save()

        # Mark as approved
        xp_request.approved = "Approved"
        xp_request.approved_by = approver
        xp_request.approved_at = timezone.now()
        xp_request.save()

        return XPApplyResult(
            success=True,
            trait=trait_name,
            message=f"Approved {trait_name} increase",
        )

    @applier("new-background")
    def _apply_new_background(self, xp_request, approver) -> XPApplyResult:
        """Apply approved new background XP spending."""
        trait_name = xp_request.trait_name
        bg_name, note = split_background_trait_name(trait_name)

        bg = Background.objects.get(name=bg_name)
        BackgroundRating.objects.create(
            char=self.character,
            bg=bg,
            rating=xp_request.trait_value,
            note=note,
        )

        # Mark as approved
        xp_request.approved = "Approved"
        xp_request.approved_by = approver
        xp_request.approved_at = timezone.now()
        xp_request.save()

        return XPApplyResult(
            success=True,
            trait=trait_name,
            message=f"Approved new background {trait_name}",
        )

    @applier("willpower")
    def _apply_willpower(self, xp_request, approver) -> XPApplyResult:
        """Apply approved willpower XP spending."""
        self.character.approve_xp_spend(
            xp_request.id, "willpower", xp_request.trait_value, approver
        )
        return XPApplyResult(
            success=True,
            trait="Willpower",
            message=f"Approved Willpower increase to {xp_request.trait_value}",
        )

    @applier("meritflaw")
    @transaction.atomic
    def _apply_merit_flaw(self, xp_request, approver) -> XPApplyResult:
        """Apply approved merit/flaw XP spending."""
        trait = xp_request.trait_name
        mf = MeritFlaw.objects.get(name=trait)
        if not self.character.add_mf(mf, xp_request.trait_value):
            return XPApplyResult(
                success=False,
                trait=trait,
                message="",
                error=f"Invalid rating for {trait}.",
            )

        # Mark as approved
        xp_request.approved = "Approved"
        xp_request.approved_by = approver
        xp_request.approved_at = timezone.now()
        xp_request.save()

        return XPApplyResult(
            success=True,
            trait=trait,
            message=f"Approved merit/flaw {trait}",
        )


# Register base human type
XPSpendingServiceFactory.register("human", HumanXPSpendingService)
