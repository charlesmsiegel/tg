"""Dice rolls and point commands for native scene posts and journals."""

import re
from dataclasses import dataclass

from django.db import transaction

from core.utils import dice

# Version of the roll data stored on Post.roll.
ROLL_DATA_VERSION = 1
EXTENDED_MAX_ROLLS = 100

ROLLABLE_STAT_POOLS = (
    "arete",
    "banality",
    "conscience",
    "conviction",
    "courage",
    "faith",
    "glamour",
    "gnosis",
    "humanity",
    "instinct",
    "ka_rating",
    "pathos",
    "rage",
    "sekhem",
    "self_control",
    "willpower",
)


@dataclass(frozen=True)
class _PointPool:
    field: str
    label: str
    direction: int
    ceiling: str | None = None


POINT_POOLS = {
    "WP": _PointPool("temporary_willpower", "temporary Willpower", -1, "willpower"),
    "Q": _PointPool("quintessence", "Quintessence", -1),
    "P": _PointPool("paradox", "Paradox", 1, "PARADOX_LIMIT"),
}
DAMAGE_HANDLERS = {
    "B": "add_bashing",
    "L": "add_lethal",
    "A": "add_aggravated",
}
POINT_TAG = re.compile(
    r"#(?:"
    rf"(?P<pool>{'|'.join(POINT_POOLS)})(?P<amount>[+-]?\d+)"
    r"|(?P<bare_wp>WP)(?![+-])"
    rf"|(?P<damage_amount>[+-]?\d+)(?P<damage_type>{'|'.join(DAMAGE_HANDLERS)}))"
)


@dataclass(frozen=True)
class _PointTag:
    code: str
    amount: int
    willpower: bool = False


class MalformedDiceCommand(ValueError):
    """The message contains a point tag or roll the parser cannot interpret."""

    user_message = "Command does not match the expected format."


class DiceCommandUsageError(MalformedDiceCommand):
    """A parser rejection with a specific message for the player."""

    @property
    def user_message(self):
        return str(self)


def process_message(character, message, *, sync_on_commit=False):
    """Apply a message's point spends and roll its dice command.

    Returns ``(message, roll)``: the text to store, with the roll written out in
    it as before, and the roll as data (``roll_record``) for the roll strip, or
    ``None`` when the message has no dice command. A malformed command raises
    ``MalformedDiceCommand`` and leaves the character's original state intact.

    Posts and journals pass ``sync_on_commit=True`` so a later failure in their
    transaction leaves the caller's character instance intact as well.
    """
    roll = _parse_roll(message)
    tags = _parse_point_tags(message)
    if not tags:
        return _render_message(character, message, roll)
    if character is None or character.pk is None or character._state.adding:
        raise DiceCommandUsageError("Point tags require a saved character.")

    with transaction.atomic():
        roller = type(character).objects.select_for_update().get(pk=character.pk)
        spent, wp_spend, changed_fields = _apply_point_tags(roller, tags)
        if changed_fields and hasattr(roller, "_prepare_for_save"):
            # Some rollable ratings are derived from the saved sheet.
            roller._prepare_for_save()
        result = _render_message(roller, message, roll, spent, wp_spend)
        if changed_fields:
            roller.save(update_fields=changed_fields)
    if changed_fields:
        if sync_on_commit:
            pk = character.pk

            def synchronize():
                if character.pk != pk:
                    return
                try:
                    character.refresh_from_db(fields=changed_fields)
                except type(character).DoesNotExist:
                    pass

            transaction.on_commit(synchronize, robust=True)
        else:
            for field in changed_fields:
                setattr(character, field, getattr(roller, field))
    return result


def _parse_point_tags(message):
    tags = []
    for match in POINT_TAG.finditer(message):
        if match["bare_wp"]:
            tags.append(_PointTag("WP", 1, willpower=True))
            continue
        code = match["pool"] or match["damage_type"]
        numeral = match["amount"] or match["damage_amount"]
        if numeral.startswith(("+", "-")):
            label = POINT_POOLS[code].label if code in POINT_POOLS else "damage"
            raise DiceCommandUsageError(f"Use an unsigned number for {label} tags.")
        try:
            amount = int(numeral)
        except ValueError as exc:
            raise MalformedDiceCommand(str(exc)) from exc
        tags.append(_PointTag(code, amount))
    return tags


def _apply_damage_tag(character, tag):
    if not hasattr(character, "max_health_levels"):
        raise DiceCommandUsageError("Damage tags require a character with a health track.")
    health_field = character._meta.get_field("current_health_levels")
    # Bashing can fill a box, then raise its damage twice.
    limit = 3 * max(0, min(character.max_health_levels, health_field.max_length))
    if tag.amount > limit:
        raise DiceCommandUsageError(f"Use at most {limit} damage points in a single tag.")
    before = character.current_health_levels
    for _ in range(tag.amount):
        current = character.current_health_levels
        getattr(character, DAMAGE_HANDLERS[tag.code])()
        updated = character.current_health_levels
        if len(updated) > health_field.max_length:
            raise DiceCommandUsageError("This tag would exceed the stored health track capacity.")
        if updated == current:
            break
    return character.current_health_levels != before


def _apply_point_tags(character, tags):
    wp_spend = False
    expenditures = []
    changed_fields = set()

    for tag in tags:
        if tag.code in DAMAGE_HANDLERS:
            if _apply_damage_tag(character, tag):
                changed_fields.add("current_health_levels")
            expenditures.append(f"{tag.amount}{tag.code}")
            continue

        pool = POINT_POOLS[tag.code]
        if not hasattr(character, pool.field):
            if tag.code == "WP":
                raise DiceCommandUsageError("Willpower tags require temporary Willpower.")
            continue
        current = getattr(character, pool.field)
        value = current + pool.direction * tag.amount
        if value < 0:
            raise DiceCommandUsageError(f"This tag would leave {pool.label} below zero.")
        if pool.ceiling is not None:
            limit = getattr(character, pool.ceiling)
            if value > limit:
                raise DiceCommandUsageError(f"This tag would leave {pool.label} above {limit}.")
        if value != current:
            setattr(character, pool.field, value)
            changed_fields.add(pool.field)
        wp_spend = wp_spend or tag.willpower
        expenditures.append(tag.code if tag.willpower else f"{tag.amount}{tag.code}")

    spent = ", ".join(f"#{expenditure}" for expenditure in expenditures)
    return spent, wp_spend, changed_fields


def _rollable_traits(character):
    traits = {name: getattr(character, name, None) for name in ROLLABLE_STAT_POOLS}
    for source in ("get_attributes", "get_abilities"):
        get_traits = getattr(character, source, None)
        if get_traits is not None:
            traits.update(get_traits())
    return traits


def roll_record(kind, text, spent, *, pool, difficulty, specialty, results, **extra):
    """A dice command's outcome as data for ``Post.roll`` (the scene's roll strip).

    ``results`` are ``roll_result`` dicts in the order rolled. ``successes`` is
    their total (a botched roll counts as none) and ``botch`` is set when a roll
    botched; ``extra`` carries the kind's own facts (``pool_label``,
    ``willpower``, ``target``, ``max_rolls``, ``complete``).
    """
    record = {
        "version": ROLL_DATA_VERSION,
        "kind": kind,
        "text": text,
        "spent": spent,
        "pool": pool,
        "pool_label": "",
        "difficulty": difficulty,
        "specialty": specialty,
        "willpower": False,
        "rolls": results,
        "roll_count": len(results),
        "successes": sum(max(result["successes"], 0) for result in results),
        "botch": any(result["botch"] for result in results),
    }
    record.update(extra)
    return record


def _roll_line(text, spent, description, outcome):
    """The roll written into the message text, as posts have always stored it."""
    line = ""
    if text:
        line += text + ": "
    if spent:
        line += spent + ": "
    return line + description + ": " + outcome


def roll_result(number_of_dice, difficulty=6, specialty=False, willpower=False):
    """Roll once: ``{"dice", "difficulty", "successes", "botch"}``.

    A botch is a roll with no successes and at least one 1 (``dice`` reports it
    as negative successes). Willpower adds one success and so cancels a botch.
    """
    roll, success_count = dice(number_of_dice, difficulty=difficulty, specialty=specialty)
    if willpower:
        success_count = max(success_count + 1, 0)
    return {
        "dice": roll,
        "difficulty": difficulty,
        "successes": success_count,
        "botch": success_count < 0,
    }


def format_roll(result):
    return ", ".join(map(str, result["dice"])) + f": <b>{result['successes']}</b>"


def rolls_results(num_rolls, num_dice, difficulty, specialty):
    """``num_rolls`` rolls; a failure raises the next roll's difficulty, a botch ends them."""
    results = []
    for _ in range(num_rolls):
        result = roll_result(num_dice, difficulty=difficulty, specialty=specialty)
        results.append(result)
        if result["successes"] == 0:
            difficulty += 1
        if result["botch"]:
            break
    return results


def format_rolls(results):
    join_list = []
    for result in results:
        line = format_roll(result)
        if result["successes"] == 0:
            line += f": difficulty increased to {result['difficulty'] + 1}"
        join_list.append(line)
    return "Rolls:<br>" + "<br>".join(join_list)


def extended_roll_results(
    num_dice, target_successes, difficulty=6, specialty=False, max_rolls=EXTENDED_MAX_ROLLS
):
    """Roll until the successes reach ``target_successes``, a roll botches or ``max_rolls``."""
    results = []
    cumulative_successes = 0
    for _ in range(max_rolls):
        result = roll_result(num_dice, difficulty=difficulty, specialty=specialty)
        results.append(result)
        cumulative_successes += result["successes"]
        # A botch (negative successes) is a catastrophic failure.
        if result["botch"] or cumulative_successes >= target_successes:
            break
    return results


def format_extended_roll(results, target_successes, max_rolls):
    join_list = []
    running_total = 0
    for i, result in enumerate(results, 1):
        running_total += result["successes"]
        dice_str = ", ".join(map(str, result["dice"]))
        join_list.append(
            f"Roll {i}: {dice_str}: <b>{result['successes']}</b> (Total: {running_total})"
        )

    output = "Extended Roll:<br>" + "<br>".join(join_list)

    # Add final status
    if results and results[-1]["botch"]:
        output += "<br><b>BOTCH! Extended action failed catastrophically.</b>"
    elif running_total >= target_successes:
        output += (
            f"<br><b>SUCCESS! Target of {target_successes} reached in {len(results)} rolls.</b>"
        )
    else:
        output += f"<br><b>INCOMPLETE: Only {running_total}/{target_successes} successes after {max_rolls} rolls.</b>"
    return output


@dataclass(frozen=True)
class _RollOutput:
    pool: int
    description: str
    results: list[dict]
    outcome: str
    details: dict


def _single_roll(pool, difficulty, specialty, wp_spend, pool_label=""):
    result = roll_result(pool, difficulty=difficulty, specialty=specialty, willpower=wp_spend)
    pool_description = f"{pool_label} = {pool}" if pool_label else str(pool)
    return _RollOutput(
        pool=pool,
        description=f"roll of {pool_description} dice at difficulty {difficulty}",
        results=[result],
        outcome=format_roll(result),
        details={"pool_label": pool_label, "willpower": wp_spend},
    )


def _roll_fixed(args, _character, difficulty, specialty, wp_spend):
    return _single_roll(int(args["num_dice"]), difficulty, specialty, wp_spend)


def _roll_stat(args, character, difficulty, specialty, wp_spend):
    stats_string = args["stats"].strip()
    stat_parts = [part.strip() for part in stats_string.split("+")]
    stat_words = re.split(r"[\s+]+", stats_string.lower())
    if not all(stat_parts) or {"difficulty", "true", "false"}.intersection(stat_words):
        raise ValueError(MalformedDiceCommand.user_message)

    traits = _rollable_traits(character)
    pool = 0
    labels = []
    for stat in stat_parts:
        if stat.isdigit():
            pool += int(stat)
            labels.append(stat)
        else:
            trait = re.sub(r"[\s_-]+", "_", stat.lower())
            rating = traits.get(trait)
            if not isinstance(rating, int) or isinstance(rating, bool):
                raise DiceCommandUsageError(f"Stat '{stat}' not found on character")
            pool += rating
            labels.append(f"{stat.replace('_', ' ').title()} ({rating})")

    if pool <= 0:
        raise ValueError("Dice pool must be at least 1")
    return _single_roll(pool, difficulty, specialty, wp_spend, " + ".join(labels))


def _roll_multiple(args, _character, difficulty, specialty, _wp_spend):
    count = int(args["num_rolls"])
    pool = int(args["num_dice"])
    results = rolls_results(count, pool, difficulty=difficulty, specialty=specialty)
    return _RollOutput(
        pool=pool,
        description=f"{count} rolls of {pool} dice at difficulty {difficulty}",
        results=results,
        outcome=format_rolls(results),
        details={"requested_rolls": count},
    )


def _roll_extended(args, _character, difficulty, specialty, _wp_spend):
    pool = int(args["num_dice"])
    target = int(args["target"])
    results = extended_roll_results(pool, target, difficulty=difficulty, specialty=specialty)
    return _RollOutput(
        pool=pool,
        description=f"extended roll of {pool} dice at difficulty {difficulty} targeting {target} successes",
        results=results,
        outcome=format_extended_roll(results, target, EXTENDED_MAX_ROLLS),
        details={"target": target, "max_rolls": EXTENDED_MAX_ROLLS},
    )


_DIFFICULTY = r"\s+difficulty\s+(?P<difficulty>\d+)"
_SPECIALTY = r"\s+(?P<specialty>true|false)"
_ROLL_OPTIONS = rf"(?:{_DIFFICULTY})?(?:{_SPECIALTY})?"
_STAT_OPTIONS = rf"(?:{_DIFFICULTY}(?:{_SPECIALTY})?)?"
DICE_COMMANDS = {
    "extended": (r"(?P<num_dice>\d+)\s+target\s+(?P<target>\d+)" + _ROLL_OPTIONS, _roll_extended),
    "rolls": (
        r"(?P<num_rolls>\d+)\s+rolls\s+@\s+(?P<num_dice>\d+)" + _ROLL_OPTIONS,
        _roll_multiple,
    ),
    "stat": (r"(?P<stats>[-a-zA-Z0-9_\s+]+?)" + _STAT_OPTIONS, _roll_stat),
    "roll": (r"(?P<num_dice>\d+)" + _ROLL_OPTIONS, _roll_fixed),
}
COMMAND_KINDS = frozenset(DICE_COMMANDS)
ROLL_COMMAND = re.compile(rf"(?<!\S)/(?P<command>{'|'.join(DICE_COMMANDS)})(?=\s|$)")


def _parse_roll(message):
    command = ROLL_COMMAND.search(message)
    if command is None:
        return None
    if ROLL_COMMAND.search(message, command.end()):
        raise DiceCommandUsageError("Use one dice command per message.")
    text = message[: command.start()].strip()
    arguments = POINT_TAG.sub(" ", message[command.end() :]).strip()
    kind = command["command"]
    pattern, _ = DICE_COMMANDS[kind]
    match = re.fullmatch(pattern, arguments, re.IGNORECASE)
    if match is None:
        raise MalformedDiceCommand(MalformedDiceCommand.user_message)
    return kind, text, match


def _render_message(character, message, roll, expenditures="", wp_spend=False):
    if roll is None:
        return message, None
    try:
        return _roll_message(character, *roll, expenditures, wp_spend)
    except MalformedDiceCommand:
        raise
    except ValueError as exc:
        raise MalformedDiceCommand(str(exc)) from exc


def _roll_message(character, kind, text, match, expenditures, wp_spend):
    difficulty = int(match["difficulty"] or 6)
    specialty = (match["specialty"] or "").lower() == "true"
    _, run = DICE_COMMANDS[kind]
    output = run(match, character, difficulty, specialty, wp_spend)
    description = output.description + (" with relevant specialty" if specialty else "")
    record = roll_record(
        kind,
        text,
        expenditures,
        pool=output.pool,
        difficulty=difficulty,
        specialty=specialty,
        results=output.results,
        **output.details,
    )
    if "target" in record:
        record["complete"] = not record["botch"] and record["successes"] >= record["target"]
    return _roll_line(text, expenditures, description, output.outcome), record
