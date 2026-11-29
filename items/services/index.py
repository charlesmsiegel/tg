"""Queries and grouping for the staff item index."""

from collections import Counter

from django.apps import apps
from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.core.paginator import Paginator
from django.db.models import Count

from game.models import Chronicle
from items.models.core.item import ItemModel
from items.models.core.weapon import Weapon
from items.models.hunter.gear import HunterGear

STAFF_ITEM_PAGE_SIZE = 200

# These groups lead the index. Other game lines follow in the configured order.
ITEM_GROUPS = (
    ("wonders", "Wonders"),
    ("grimoires", "Grimoires"),
    ("fetishes", "Fetishes & Talens"),
)


def _gamelines_by_content_type():
    """Map installed item types from existing ContentType rows."""
    app_label = ItemModel._meta.app_label
    gamelines = {
        model._meta.model_name: model.gameline
        for model in apps.get_app_config(app_label).get_models()
        if issubclass(model, ItemModel)
    }
    content_types = ContentType.objects.filter(app_label=app_label, model__in=gamelines)
    return {
        pk: gamelines[model_name] for pk, model_name in content_types.values_list("pk", "model")
    }


def staff_item_index_context(*, chronicle_key=None, line=None, page=None):
    """Select the scope and current page before loading any concrete items."""
    gamelines = _gamelines_by_content_type()
    # The polymorphic loader skips types whose model is gone. Exclude their
    # rows before counting as well so they cannot select a chronicle or page.
    visible = ItemModel.objects.visible().filter(polymorphic_ctype_id__in=gamelines)
    chronicles = {str(chronicle.pk): chronicle for chronicle in Chronicle.objects.all()}
    chronicles["none"] = None
    if chronicle_key not in chronicles:
        counts_by_chronicle = dict(
            visible.order_by().values_list("chronicle_id").annotate(total=Count("pk"))
        )
        chronicle_key = next(
            (
                key
                for key, chronicle in chronicles.items()
                if counts_by_chronicle.get(chronicle.pk if chronicle is not None else None)
            ),
            "none",
        )

    selected = chronicles[chronicle_key]
    scoped = visible.filter(chronicle_id=selected.pk if selected is not None else None)
    line_counts = Counter()
    for content_type_id, total in (
        scoped.order_by().values_list("polymorphic_ctype_id").annotate(total=Count("pk"))
    ):
        line_counts[gamelines[content_type_id]] += total
    item_count = sum(line_counts.values())

    if line not in line_counts:
        line = "all"
    if line != "all":
        scoped = scoped.filter(
            polymorphic_ctype_id__in=[pk for pk, gameline in gamelines.items() if gameline == line]
        )

    items = (
        scoped.with_polymorphic_ctype()
        .select_related("owner")
        .prefetch_related("owned_by")
        .order_by("name", "pk")
    )
    page_obj = Paginator(items, STAFF_ITEM_PAGE_SIZE).get_page(page)
    return {
        "selected_chronicle": selected,
        "chronicle_key": chronicle_key,
        "selected_line": line,
        "item_count": item_count,
        "chronicle_switch": [
            {"chronicle": chronicle, "key": key}
            for key, chronicle in chronicles.items()
            if key != chronicle_key
        ],
        "line_tabs": [{"key": "all", "label": "All lines", "count": item_count}]
        + [
            {"key": code, "label": gameline_label(code), "count": line_counts[code]}
            for code in [*settings.IMPLEMENTED_GAMELINES, settings.UMBRELLA_GAMELINE]
            if code in line_counts
        ],
        "page_obj": page_obj,
        "item_groups": group_items(page_obj.object_list),
    }


def gameline_label(code):
    """Return the game line's short label for the staff index."""
    name = settings.GAMELINES.get(code, {}).get("name", code)
    return name if code == settings.UMBRELLA_GAMELINE else name.split(":")[0]


def item_group(item):
    """Return the table key and label for an item."""
    line = item.get_gameline()
    if isinstance(item, HunterGear) and item.gear_type == "weapon":
        return "weapons", "Weapons"
    if line == "mta":
        return ITEM_GROUPS[1] if item.type == "grimoire" else ITEM_GROUPS[0]
    if line == "wta":
        return ITEM_GROUPS[2]
    if line == settings.UMBRELLA_GAMELINE:
        return ("weapons", "Weapons") if isinstance(item, Weapon) else (line, "Other items")
    return line, f"{gameline_label(line)} items"


def group_items(items):
    """Group items by kind and game line, with generic groups last."""
    groups = {}
    for item in items:
        key, label = item_group(item)
        groups.setdefault(key, {"key": key, "label": label, "items": []})["items"].append(item)

    umbrella = settings.UMBRELLA_GAMELINE
    order = [key for key, _ in ITEM_GROUPS] + [
        code for code in settings.IMPLEMENTED_GAMELINES if code not in ("mta", "wta")
    ]
    order += [
        code
        for code in settings.GAMELINES
        if code in groups and code not in order and code != umbrella
    ]
    order += ["weapons", umbrella]
    return [groups[key] for key in order if key in groups]
