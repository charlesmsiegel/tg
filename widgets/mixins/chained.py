"""
Chained Select Form Mixin

Mixin for forms with chained select fields.
"""

from itertools import pairwise

from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.urls import reverse

from ..fields.chained import ChainedChoiceField, ChainedModelChoiceField
from ..registry import REGISTERED_FORMS
from ..utils import (
    CHAIN_OPTIONS_FRAGMENT,
    CHAIN_OPTIONS_PARAM,
    choice_to_dict,
    control_value,
)
from ..widgets.chained import ChainedSelect, HtmxChainedSelect


class ChainedSelectMixin:
    """
    Mixin for forms with chained select fields.

    Automatically:
    - Detects ChainedChoiceFields and links them into chains
    - Configures widgets with proper data attributes
    - Builds and embeds choice trees for client-side operation
    - Validates that selections are consistent

    Usage:
        class MyForm(ChainedSelectMixin, forms.Form):
            affiliation = ChainedChoiceField(choices=[...])
            faction = ChainedChoiceField(parent_field='affiliation', choices_map={...})
            subfaction = ChainedChoiceField(parent_field='faction', choices_map={...})

    That's it! Include {{ form.media }} in your template and it just works.
    """

    # Override to use a custom AJAX URL instead of the auto-registered one
    chained_ajax_url = None
    htmx_chains = False
    _htmx_settings = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.rebuild_chains()

    def _get_form_path(self):
        """Get the full import path for this form class."""
        cls = self.__class__
        return f"{cls.__module__}.{cls.__name__}"

    def rebuild_chains(self):
        """Refresh the widgets after changing fields, choices or choice maps."""

        # Find all chained fields and their relationships
        chained_fields = {}
        for name, field in self.fields.items():
            if isinstance(field, ChainedChoiceField | ChainedModelChoiceField):
                chained_fields[name] = {
                    "field": field,
                    "parent": getattr(field, "parent_field", None),
                }

        if not chained_fields:
            return

        # Build chains by following parent relationships
        chains = self._build_chains(chained_fields)

        # Configure each chain
        for chain_name, field_names in chains.items():
            self._configure_chain(chain_name, field_names)
        if self._htmx_settings is not None:
            self.enable_htmx_chains(**self._htmx_settings)

    def _build_chains(self, chained_fields):
        """
        Build chains from parent relationships.
        Returns dict of chain_name -> [field_names in order]
        """
        chains = {}
        chain_counter = 0

        # Find root fields (no parent)
        roots = [name for name, info in chained_fields.items() if not info["parent"]]

        for root in roots:
            chain_name = f"chain_{chain_counter}"
            chain_counter += 1

            # Follow the chain from root to leaves
            chain = [root]
            current = root

            while True:
                # Find child of current
                child = None
                for name, info in chained_fields.items():
                    if info["parent"] == current:
                        child = name
                        break

                if child:
                    chain.append(child)
                    current = child
                else:
                    break

            chains[chain_name] = chain

        return chains

    def _configure_chain(self, chain_name, field_names):
        """Configure widgets and build choice tree for a chain."""

        # Build the complete choices tree for embedding
        choices_tree = {}

        form_path = self._get_form_path()

        for position, field_name in enumerate(field_names):
            field = self.fields[field_name]
            parent_field = field_names[position - 1] if position > 0 else None

            # Store chain info on field
            field._chain_name = chain_name
            field._chain_position = position

            # Configure widget
            widget = field.widget
            uses_ajax = (
                isinstance(field, ChainedChoiceField)
                and field.choices_callback
                and not field.choices_map
            )
            # Remember explicit widget settings while applying an automatic endpoint.
            original_ajax = getattr(
                widget,
                "_chain_ajax_defaults",
                (getattr(widget, "ajax_url", None), getattr(widget, "form_path", None)),
            )
            if uses_ajax:
                if field_name not in REGISTERED_FORMS.get(form_path, ()):
                    raise ImproperlyConfigured(
                        f"Chained AJAX field {form_path}.{field_name} is not registered"
                    )
                widget_url = self.chained_ajax_url or reverse("__chained_select_ajax__")
                widget_form_path = form_path
            else:
                widget_url, widget_form_path = original_ajax
            settings = {
                "chain_name": chain_name,
                "chain_position": position,
                "parent_field": parent_field,
                "choices_tree": choices_tree if position == 0 else None,
                "empty_label": field.empty_label,
                "ajax_url": widget_url,
                "form_path": widget_form_path,
            }
            if isinstance(widget, ChainedSelect):
                for setting, value in settings.items():
                    setattr(widget, setting, value)
            else:
                widget = ChainedSelect(choices=field.choices, attrs=widget.attrs, **settings)
                field.widget = widget
            if uses_ajax:
                widget._chain_ajax_defaults = original_ajax
            elif hasattr(widget, "_chain_ajax_defaults"):
                del widget._chain_ajax_defaults

            # Build choices tree for this field
            if isinstance(field, ChainedChoiceField):
                if position == 0:
                    # Root field - store its choices
                    choices_tree["_root"] = [
                        choice_to_dict(choice) for choice in field.choices if choice[0] != ""
                    ]
                    choices_tree["_root_field"] = field_name

                # Get choices map for children to use (for embedded mode)
                if field.choices_map:
                    for parent_val, child_choices in field.choices_map.items():
                        key = f"{parent_field}:{parent_val}"
                        choices_tree[key] = [choice_to_dict(choice) for choice in child_choices]

        # Populate choices for bound forms / initial data
        self._populate_initial_choices(field_names)

    def _populate_initial_choices(self, field_names):
        """Populate child fields based on initial/bound data."""
        for parent, field_name in pairwise(field_names):
            field = self.fields[field_name]
            if isinstance(field, ChainedChoiceField):
                # Django Select renders pairs. Metadata stays in the map and tree.
                options = field.get_choices_for_parent(self.chain_value(parent))
                field.choices = [choice[:2] for choice in options]

    def chain_for(self, name):
        """Field names of the chain containing ``name``, root first.

        Follows ``parent_field`` links, so a plain ChoiceField can be the root
        (as ``category`` is in the freebie forms).
        """
        children = {}
        for field_name, field in self.fields.items():
            parent = getattr(field, "parent_field", None)
            if isinstance(field, ChainedChoiceField) and parent in self.fields:
                children[parent] = field_name
        root = name
        while getattr(self.fields[root], "parent_field", None) in self.fields:
            root = self.fields[root].parent_field
        chain = [root]
        while chain[-1] in children:
            chain.append(children[chain[-1]])
        return chain

    def enable_htmx_chains(
        self,
        options_url,
        *,
        options_param=CHAIN_OPTIONS_PARAM,
        expected_fragment=CHAIN_OPTIONS_FRAGMENT,
    ):
        """Fetch child options from ``options_url`` instead of an embedded tree.

        Children are (re)filled from the current parent values, so a bound form
        re-renders with the options for what was submitted.
        """
        self.htmx_chains = True
        self._htmx_settings = {
            "options_url": options_url,
            "options_param": options_param,
            "expected_fragment": expected_fragment,
        }
        roots = {
            tuple(self.chain_for(name))
            for name, field in self.fields.items()
            if isinstance(field, ChainedChoiceField) and field.parent_field in self.fields
        }
        for names in roots:
            include = ", ".join(f"#{self[name].auto_id}" for name in names)
            for position, name in enumerate(names):
                field = self.fields[name]
                child = names[position + 1] if position + 1 < len(names) else None
                field.widget = HtmxChainedSelect(
                    child=child,
                    child_id=self[child].auto_id if child else None,
                    include=include,
                    attrs=field.widget.attrs,
                    choices=field.choices,
                    **self._htmx_settings,
                )
            self._populate_initial_choices(names)

    def chain_value(self, name, submitted=None):
        """Read a control by logical name, using the submitted mapping if supplied."""
        return control_value(self, name, submitted)

    def chain_options(self, name, submitted):
        """Return a child's options, resets and captured values, or None for a non-child."""
        field = self.fields.get(name)
        if not isinstance(field, ChainedChoiceField) or field.parent_field not in self.fields:
            return None
        chain = self.chain_for(name)
        if name not in chain[1:]:
            return None
        position = chain.index(name)
        values = {ancestor: self.chain_value(ancestor, submitted) for ancestor in chain[:position]}
        ancestors = {self.add_prefix(ancestor): value for ancestor, value in values.items()}
        values.update(dict.fromkeys(chain[position:], ""))
        choices = field.get_choices_for_parent(values[field.parent_field])
        return {
            "choices": [(str(choice[0]), choice[1]) for choice in choices],
            "resets": [
                (self[below].auto_id, self.fields[below].empty_label)
                for below in chain[position + 1 :]
            ],
            "values": values,
            "ancestors": ancestors,
        }

    def clean(self):
        """Validate chained field consistency."""
        cleaned_data = super().clean()

        # Find all chains and validate
        validated_chains = set()

        for field_name, field in self.fields.items():
            if not isinstance(field, ChainedChoiceField | ChainedModelChoiceField):
                continue
            if not field.parent_field:
                continue

            chain_name = getattr(field, "_chain_name", None)
            if chain_name in validated_chains:
                continue

            # Validate this field against its parent
            value = cleaned_data.get(field_name)
            parent_value = cleaned_data.get(field.parent_field)

            # Handle model instances - get the pk for comparison. A field's
            # clean_<name>() may already have turned its value into one.
            if hasattr(parent_value, "pk"):
                parent_value = parent_value.pk
            if hasattr(value, "pk"):
                value = value.pk

            if value and isinstance(field, ChainedChoiceField):
                valid_choices = field.get_choices_for_parent(parent_value)
                valid_values = [str(c[0]) for c in valid_choices]

                if str(value) not in valid_values:
                    self.add_error(
                        field_name,
                        ValidationError(
                            f"Invalid selection for the chosen {field.parent_field}.",
                            code="invalid_choice",
                        ),
                    )

        return cleaned_data
