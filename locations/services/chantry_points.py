"""M20 chantry point rules using the model's price and allowance tables.

Predicates (``can_*``, ``*_error``, ``has_affordable_purchase``) read the
chantry as passed. Mutations that must read before writing recheck the
budget inside a transaction. PostgreSQL locks the row with SELECT FOR UPDATE.
SQLite takes its database-wide writer lock before the service reads by issuing
an UPDATE. An earlier read in the same outer transaction can still cause a
retryable lock conflict. Views, forms and templates never compute costs.
"""

from contextlib import contextmanager

from django.core.exceptions import ValidationError
from django.db import OperationalError, connection, transaction
from django.db.models import F

from characters.models.core.background_block import Background
from characters.models.mage.effect import Effect
from core.constants import CharacterStatus
from core.db import sqlite_lock_conflict

MAX_BACKGROUND_RATING = 5
MAX_IE_SCORE = 10
# Statuses in which the chantry wizard runs, so added points can still be spent.
OPEN_STATUSES = (CharacterStatus.UNAPPROVED, CharacterStatus.REVISION_REQUESTED)


@contextmanager
def _retryable_write_conflict():
    try:
        yield
    except OperationalError as error:
        if not sqlite_lock_conflict(error):
            raise
        raise ValidationError(
            "Concurrent chantry change. Refresh before retrying.", code="write_conflict"
        ) from error


def _lock_row(model, pk):
    """Read the current chantry after acquiring a writer or row lock."""
    with _retryable_write_conflict():
        rows = model.objects.all()
        if connection.vendor == "sqlite":
            # On SQLite SELECT FOR UPDATE is a plain read. This field and PK
            # share one table, so the ORM emits one UPDATE with no prior read.
            owner = model._meta.get_field("total_points").model
            if not owner._base_manager.filter(pk=pk).update(total_points=F("total_points")):
                raise ValidationError("That chantry no longer exists.")
        else:
            rows = rows.select_for_update()
        try:
            return rows.get(pk=pk)
        except model.DoesNotExist:
            raise ValidationError("That chantry no longer exists.") from None


def lock_chantry(chantry):
    """Lock and return the current chantry inside the caller's atomic block."""
    return _lock_row(type(chantry), chantry.pk)


def funding_error(chantry, total):
    """Why ``total`` cannot be the chantry's ``total_points``, or None when it can.

    The total may never drop below ``total_cost()``, the points already spent;
    otherwise ``points`` goes negative and ``rank`` no longer matches what was
    bought. A chantry not yet saved has spent nothing.
    """
    if total < 0:
        return "Total points must be 0 or higher."
    spent = chantry.total_cost() if chantry.pk is not None else 0
    if total < spent:
        return f"The chantry has already spent {spent} points; the total cannot be lower."
    return None


def set_total_points(chantry, total):
    """Fund the chantry with exactly ``total`` points. Returns the new total.

    A saved chantry's row is locked, re-checked with ``funding_error`` and written;
    the passed instance is updated. An unsaved chantry (the create forms build one
    before saving it) only gets the attribute set, and the caller saves it.
    """
    if chantry.pk is None:
        error = funding_error(chantry, total)
        if error:
            raise ValidationError(error)
        chantry.total_points = total
        return total
    with _retryable_write_conflict(), transaction.atomic():
        locked = lock_chantry(chantry)
        error = funding_error(locked, total)
        if error:
            raise ValidationError(error)
        locked.total_points = total
        locked.save(update_fields=["total_points"])
        chantry.total_points = total
        return total


def add_points(chantry, points):
    """Add ``points`` to a chantry still in its wizard.

    Returns the total read back after the UPDATE, which may already include a
    concurrent join's points; the passed instance is refreshed to the same value.

    One atomic ``UPDATE ... SET total_points = total_points + points``: two
    concurrent joins each add their own points instead of racing on a read, which
    ``select_for_update()`` alone cannot guarantee on SQLite. The same statement
    checks the status, so a chantry approved between a form's validation and its
    save is refused: points added to it could never be spent. Adding never lowers
    the total, so no balance check is needed; a negative amount is refused because
    lowering the total is ``set_total_points``' job.
    """
    if points < 0:
        raise ValidationError("Points can only be added; set the total to lower it.")
    model = type(chantry)
    with _retryable_write_conflict(), transaction.atomic():
        updated = model.objects.filter(pk=chantry.pk, status__in=OPEN_STATUSES).update(
            total_points=F("total_points") + points
        )
        if not updated:
            raise ValidationError("That chantry no longer exists or is no longer being built.")
        chantry.refresh_from_db(fields=["total_points"])
        return chantry.total_points


def _held_rating(chantry, bg):
    return chantry.backgrounds.filter(bg=bg).order_by("pk").first()


def next_dot_cost(chantry, bg, current_rating=None):
    """Point cost of the next dot of ``bg``; dots under the free floor cost 0."""
    if current_rating is None:
        held = _held_rating(chantry, bg)
        current_rating = held.rating if held is not None else 0
    if current_rating < chantry.free_dots(bg.property_name):
        return 0
    return chantry.trait_cost(bg.property_name)


def background_purchase_error(chantry, bg, *, points=None, current_rating=None):
    """Why one more dot of ``bg`` cannot be bought, or None when it can."""
    if bg.property_name not in chantry.allowed_backgrounds:
        return f"{bg} is not a chantry background."
    if current_rating is None:
        held = _held_rating(chantry, bg)
        current_rating = held.rating if held is not None else 0
    if current_rating >= MAX_BACKGROUND_RATING:
        return f"{bg} is already at {MAX_BACKGROUND_RATING} dots."
    if points is None:
        points = chantry.points
    cost = next_dot_cost(chantry, bg, current_rating)
    if cost > points:
        return f"{bg} costs {cost} points; {points} remain."
    return None


def can_buy_background(chantry, bg):
    return background_purchase_error(chantry, bg) is None


def ie_purchase_error(chantry, *, points=None):
    """Why one more Integrated Effects dot cannot be bought, or None."""
    if chantry.integrated_effects_score >= MAX_IE_SCORE:
        return f"Integrated Effects is already at {MAX_IE_SCORE}."
    if points is None:
        points = chantry.points
    cost = chantry.trait_cost("integrated_effects")
    if cost > points:
        return f"Integrated Effects costs {cost} points; {points} remain."
    return None


def can_buy_ie(chantry):
    return ie_purchase_error(chantry) is None


def affordable_backgrounds(chantry):
    """(new, existing): allowed Backgrounds not yet held, and held ratings,
    each of which can take one more dot now."""
    points = chantry.points
    held = {}
    for rating in chantry.backgrounds.select_related("bg").order_by("pk"):
        held.setdefault(rating.bg_id, rating)
    new, existing = [], []
    allowed = Background.objects.filter(property_name__in=chantry.allowed_backgrounds)
    for bg in allowed.order_by("name"):
        rating = held.get(bg.pk)
        current = rating.rating if rating is not None else 0
        if background_purchase_error(chantry, bg, points=points, current_rating=current):
            continue
        if rating is None:
            new.append(bg)
        else:
            existing.append(rating)
    return new, existing


def has_affordable_purchase(chantry):
    new, existing = affordable_backgrounds(chantry)
    return bool(new or existing) or can_buy_ie(chantry)


def advance_wizard_step(chantry, expected_step):
    """Advance once if the persisted chantry is still open and on this step."""
    # Updating this inherited field via Chantry would select parent IDs before
    # the UPDATE. Keep the stage and status predicates on the physical write.
    owner = chantry._meta.get_field("creation_status").model
    next_step = expected_step + 1
    with _retryable_write_conflict():
        advanced = owner._base_manager.filter(
            pk=chantry.pk, creation_status=expected_step, status__in=OPEN_STATUSES
        ).update(creation_status=next_step)
    if advanced:
        chantry.creation_status = next_step
    return bool(advanced)


def advance_background_step(chantry):
    """Advance an open chantry with no affordable purchases to Integrated Effects."""
    with _retryable_write_conflict(), transaction.atomic():
        locked = lock_chantry(chantry)
        if locked.status not in OPEN_STATUSES or locked.creation_status != 1:
            return False
        if has_affordable_purchase(locked):
            return False
        return advance_wizard_step(chantry, expected_step=1)


def buy_background_dot(chantry, bg, *, note="", display_alt_name=False):
    """Buy one dot of ``bg``: create its rating at 1 or raise the held one."""
    with _retryable_write_conflict(), transaction.atomic():
        locked = lock_chantry(chantry)
        error = background_purchase_error(locked, bg)
        if error:
            raise ValidationError(error)
        rating = _held_rating(locked, bg)
        if rating is None:
            return locked.backgrounds.create(
                bg=bg,
                rating=1,
                note=note,
                display_alt_name=display_alt_name,
            )
        rating.rating += 1
        rating.save(update_fields=["rating"])
        return rating


def buy_ie_dot(chantry):
    """Buy one Integrated Effects dot. Returns the new score."""
    with _retryable_write_conflict(), transaction.atomic():
        locked = lock_chantry(chantry)
        error = ie_purchase_error(locked)
        if error:
            raise ValidationError(error)
        locked.integrated_effects_score += 1
        locked.save(update_fields=["integrated_effects_score"])
        chantry.integrated_effects_score = locked.integrated_effects_score
        return locked.integrated_effects_score


def background_removal_error(rating):
    """Why ``rating`` cannot lose a dot, or None when it can.

    A positive rating whose ``bg`` was deleted (``SET_NULL``) has no free-dot floor.
    """
    if rating.rating <= 0:
        return "This background is already at zero dots."
    if rating.bg is None:
        return None
    floor = rating.chantry.free_dots(rating.bg.property_name)
    if rating.rating <= floor:
        return f"The first {floor} {rating.bg} dots are free and cannot be removed."
    return None


def _detach_linked_object(chantry, rating):
    linked_location_id = rating.linked_location_id
    if linked_location_id is not None:
        # A legacy rating can lose its Background while still linking a Node.
        if rating.bg is None or rating.bg.property_name == "node":
            chantry.nodes.remove(linked_location_id)
        if chantry.chantry_library_id == linked_location_id:
            chantry.chantry_library.contained_within.remove(chantry)
            chantry.chantry_library = None
            chantry.save(update_fields=["chantry_library"])
    rating.linked_object = None
    rating.url = ""
    rating.note = ""
    rating.complete = False


def remove_background_dot(rating):
    """Refund one dot. A rating that reaches 0 is deleted.

    A linked Node or Library is detached from the chantry and the link, note
    and URL are cleared so the wizard asks for it again. The linked object
    itself is never deleted. Raises ``ValidationError`` (instead of a bare
    ``DoesNotExist``) when a concurrent request already removed the rating,
    or its chantry, first.
    """
    with _retryable_write_conflict(), transaction.atomic():
        locked = _lock_row(rating._meta.get_field("chantry").related_model, rating.chantry_id)
        try:
            rating = locked.backgrounds.select_related("bg").get(pk=rating.pk)
        except type(rating).DoesNotExist:
            raise ValidationError("That purchase no longer exists.") from None
        rating.chantry = locked
        error = background_removal_error(rating)
        if error:
            raise ValidationError(error)
        if rating.linked_location_id or rating.linked_character_id:
            _detach_linked_object(locked, rating)
        rating.rating -= 1
        if rating.rating == 0:
            rating.delete()
            return None
        rating.save()
        return rating


def ie_removal_error(chantry):
    """Why the Integrated Effects score cannot drop by one, or None."""
    score = chantry.integrated_effects_score
    if score <= 0:
        return "Integrated Effects is already at 0."
    allowance = chantry.INTEGRATED_EFFECTS_NUMBERS[score - 1]
    spent = chantry.spent_integrated_effect_points()
    if spent > allowance:
        return (
            f"Chosen effects use {spent} points; Integrated Effects {score - 1} "
            f"allows {allowance}. Remove an effect first."
        )
    return None


def remove_ie_dot(chantry):
    """Refund an Integrated Effects dot and reopen Backgrounds from step 2."""
    with _retryable_write_conflict(), transaction.atomic():
        locked = lock_chantry(chantry)
        error = ie_removal_error(locked)
        if error:
            raise ValidationError(error)
        locked.integrated_effects_score -= 1
        fields = ["integrated_effects_score"]
        if locked.creation_status == 2:
            # The refunded build points can be spent on the Backgrounds step.
            locked.creation_status = 1
            fields.append("creation_status")
        locked.save(update_fields=fields)
        chantry.integrated_effects_score = locked.integrated_effects_score
        chantry.creation_status = locked.creation_status
        return locked.integrated_effects_score


def remove_effect(chantry, effect):
    """Remove a chosen integrated effect, freeing its IE points."""
    with _retryable_write_conflict(), transaction.atomic():
        locked = lock_chantry(chantry)
        if not locked.integrated_effects.filter(pk=effect.pk).exists():
            raise ValidationError(f"{effect} is not one of this chantry's effects.")
        locked.integrated_effects.remove(effect)


def affordable_effects(chantry):
    """Effects the chantry can still integrate: within its rank and its remaining IE points."""
    return Effect.objects.filter(
        rote_cost__gt=0,
        rote_cost__lte=chantry.current_ie_points(),
        max_sphere__lte=chantry.rank,
    ).exclude(pk__in=chantry.integrated_effects.values("pk"))


def has_affordable_effect(chantry):
    return affordable_effects(chantry).exists()


def apply_type_grants(chantry):
    """Give a library-type chantry its free Library dots.

    Creates the Library rating at the free floor or raises it to the floor.
    Does nothing for other types; dots already above the floor are kept.
    Returns the Library rating, or None when no grant applies.
    """
    with _retryable_write_conflict(), transaction.atomic():
        locked = lock_chantry(chantry)
        floor = locked.free_dots("library")
        if floor == 0:
            return None
        library, _ = Background.objects.get_or_create(
            property_name="library", defaults={"name": "Library"}
        )
        rating = _held_rating(locked, library)
        if rating is None:
            return locked.backgrounds.create(bg=library, rating=floor)
        if rating.rating < floor:
            rating.rating = floor
            rating.save(update_fields=["rating"])
        return rating
