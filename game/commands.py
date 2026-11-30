"""Dice rolls and point commands for native scene posts and journals."""

import re
from copy import copy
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


# Each pool maps to its sheet field, direction of change and lower limit.
POINT_POOLS = {
    "WP": ("temporary_willpower", -1, 0),
    "Q": ("quintessence", -1, None),
    "P": ("paradox", 1, None),
}
DAMAGE_HANDLERS = {
    "B": "add_bashing",
    "L": "add_lethal",
    "A": "add_aggravated",
}
POINT_TAG = re.compile(
    r"#(?:"
    rf"(?P<pool>{'|'.join(POINT_POOLS)})(?P<amount>-?\d+)"
    r"|(?P<bare_wp>WP)"
    rf"|(?P<damage_amount>-?\d+)(?P<damage_type>{'|'.join(DAMAGE_HANDLERS)}))"
)


class MalformedDiceCommand(ValueError):
    """The message contains a point tag or roll the parser cannot interpret."""

    user_message = "Command does not match the expected format."


class DiceCommandUsageError(MalformedDiceCommand):
    """A parser rejection with a specific message for the player."""

    @property
    def user_message(self):
        return str(self)


def process_message(character, message):
    """Apply a message's point spends and roll its dice command.

    Returns ``(message, roll)``: the text to store, with the roll written out in
    it as before, and the roll as data (``roll_record``) for the roll strip, or
    ``None`` when the message has no dice command. A malformed command raises
    ``MalformedDiceCommand`` and leaves the character's original state intact.
    """
    # Point tags change scalar fields while resolving the roll. Use a separate
    # model instance so even a failed parse on an unsaved character is harmless.
    roller = copy(character) if "#" in message else character
    with transaction.atomic():
        try:
            expenditures, wp_spend, needs_save = _apply_point_tags(roller, message)
        except ValueError as exc:
            raise MalformedDiceCommand(str(exc)) from exc
        if needs_save:
            # Save hooks may update derived traits that the roll reads.
            roller.save()
        try:
            result = _roll_message(roller, message, expenditures, wp_spend)
        except MalformedDiceCommand:
            raise
        except ValueError as exc:
            raise MalformedDiceCommand(str(exc)) from exc
    if needs_save:
        # Keep the caller's instance in sync with the successfully saved copy.
        vars(character).update(vars(roller))
    return result


def _apply_point_tags(character, message):
    wp_spend = False
    expenditures = []

    for match in POINT_TAG.finditer(message):
        if damage_type := match["damage_type"]:
            amount = int(match["damage_amount"])
            for _ in range(amount):
                getattr(character, DAMAGE_HANDLERS[damage_type])()
            expenditures.append(f"{amount}{damage_type}")
            continue

        pool = match["pool"] or "WP"
        field, direction, lower_limit = POINT_POOLS[pool]
        if pool != "WP" and not hasattr(character, field):
            continue
        bare_wp = match["bare_wp"] is not None
        amount = 1 if bare_wp else int(match["amount"])
        value = getattr(character, field) + direction * amount
        setattr(character, field, max(value, lower_limit) if lower_limit is not None else value)
        if bare_wp:
            wp_spend = True
            expenditures.append(pool)
        else:
            expenditures.append(f"{amount}{pool}")

    spent = ", ".join(f"#{expenditure}" for expenditure in expenditures)
    return spent, wp_spend, bool(expenditures)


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


def _roll_message(character, message, expenditures, wp_spend):
    command = ROLL_COMMAND.search(message)
    if command is None:
        return message, None
    if ROLL_COMMAND.search(message, command.end()):
        raise DiceCommandUsageError("Use one dice command per message.")
    text = message[: command.start()].strip()
    arguments = POINT_TAG.sub(" ", message[command.end() :]).strip()
    kind = command["command"]
    pattern, run = DICE_COMMANDS[kind]
    match = re.fullmatch(pattern, arguments, re.IGNORECASE)
    if match is None:
        raise ValueError(MalformedDiceCommand.user_message)

    difficulty = int(match["difficulty"] or 6)
    specialty = (match["specialty"] or "").lower() == "true"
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
