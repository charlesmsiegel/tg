"""
Utility functions for the widgets app.

Shared helpers for response handling and choice normalization.
"""

from django.forms import CheckboxInput, Select
from django.forms.models import ModelChoiceIteratorValue
from django.forms.utils import flatatt
from django.utils.html import json_script
from django.utils.safestring import mark_safe

CHAIN_OPTIONS_PARAM = "_options"
CHAIN_OPTIONS_FRAGMENT = "chain-options"


def control_value(form, name, submitted=None):
    """Read a control from submitted HTML names or from its rendered initial value."""
    field = form.fields[name]
    widget = field.widget
    if submitted is None and form.is_bound:
        submitted = form.data
    if submitted is not None:
        input_name = form.add_prefix(name)
        if isinstance(widget, CheckboxInput):
            return input_name in submitted
        return submitted.get(input_name, "")

    value = form.get_initial_for_field(field, name)
    if isinstance(widget, CheckboxInput):
        return bool(widget.check_test(value))
    value = getattr(value, "pk", value)
    if value in (None, "") and isinstance(widget, Select) and not widget.allow_multiple_selected:
        # A single select shows its first option even without an explicit initial.
        for choice in widget.choices:
            option_value, label = choice[:2]
            if isinstance(label, list | tuple):
                if not label:
                    continue
                option_value = label[0][0]
            value = option_value
            break
    if isinstance(value, ModelChoiceIteratorValue):
        value = value.value
    return "" if value is None else value


def config_script(value, **attrs):
    """Encode inert JSON while retaining the managers' existing data selectors."""
    return mark_safe(json_script(value).replace("<script", "<script" + flatatt(attrs), 1))


def split_choice(choice):
    """Return the raw value and label, with None for absent or empty metadata."""
    metadata = choice[2] if len(choice) >= 3 else None
    return choice[0], choice[1], metadata or None


def choice_to_dict(choice):
    """Serialize an option for the embedded tree or JSON endpoint."""
    value, label, metadata = split_choice(choice)
    option = {"value": str(value), "label": str(label)}
    if metadata is not None:
        option["metadata"] = metadata
    return option


def normalize_choices(choices):
    """
    Normalize choices to a list of {value, label} dicts.

    Args:
        choices: An iterable of choices. Can be:
            - List of (value, label) tuples
            - List of (value, label, metadata) 3-tuples
            - QuerySet of model instances
            - List of model instances

    Returns:
        List of dicts with 'value', 'label', and optionally 'metadata' keys
    """
    choices_list = []
    for item in choices:
        if isinstance(item, list | tuple) and len(item) >= 2:
            choices_list.append(choice_to_dict(item))
        elif hasattr(item, "pk"):
            # Model instance
            choices_list.append({"value": str(item.pk), "label": str(item)})
    return choices_list
