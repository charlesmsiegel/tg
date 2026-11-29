# Widgets, fields, mixins and tags

This page is the reference for every server-side component in the `widgets` app: what
it renders, which options it takes, what JavaScript it declares and how a form or
template uses it. It is for developers building forms. Chained selects have their own
page ([chained selects](chained-selects.md)); the browser side is in
[JavaScript](javascript.md).

## Page media

Widgets declare their scripts through Django `Media`. You do not add `<script>` tags for
them: [`core/tl_base.html`](../../core/templates/core/tl_base.html) ends with

```django
{% load widget_media %}
{% page_media %}
```

and `page_media` (in [`templatetags/widget_media.py`](../templatetags/widget_media.py))
renders one combined, de-duplicated `Media` for the page. It collects:

1. Media registered during the current render by other tags through
   `register_media(context, media)`: `{% formset %}`, `{% formset_script %}` and
   `{% filterable_list_script %}` use it.
2. The `media` of every form (`forms.BaseForm`) among the context's values.
3. For every formset (`BaseFormSet`) among the context's values, or under the key
   `"formset"` of a dict value (the shape `MultipleFormsetsMixin` produces), the
   formset's media, its empty form's media and `widgets/formset_manager.js`.

`page_media` looks only at those shapes. It skips context values that are Django
`LazyObject`s (such as `csrf_token` and `user`) without evaluating them: an `isinstance`
check on the lazy `csrf_token` would evaluate it and set a CSRF cookie on every page,
which would also stop anonymous pages from being shared by the page cache (see
[core utilities](../../core/docs/utilities.md#caching)).

Registered media is stored on the render context frame of the outermost template
render, so includes can register media and the base template still sees it, and a
reused `Context` does not leak media into another response.

A template rendered on its own (an htmx fragment, a standalone page that does not
extend `tl_base.html`) must render the media itself, with `{{ form.media }}` or by
ending with `{% load widget_media %}{% page_media %}`.

## Chained selects

`ChainedChoiceField`, `ChainedModelChoiceField`, `ChainedSelect`, `HtmxChainedSelect`
and `ChainedSelectMixin` build cascading dropdowns (affiliation, then faction, then
subfaction). See [chained selects](chained-selects.md).

## Conditional fields: `ConditionalFieldsMixin`

[`mixins/conditional.py`](../mixins/conditional.py). A form mixin that shows or hides
fields based on other fields' values, their selected option's metadata or context
variables, from one declarative rule set.

```python
# characters/forms/core/chained_freebies.py (abridged)
BASE_CONDITIONAL_FIELDS = {
    "example": {
        "hidden_when": {
            "category": {"value_in": ["-----", "Willpower", "Quintessence", "Rotes", "Resonance"]}
        },
    },
    "value": {"visible_when": {"category": {"value_is": "MeritFlaw"}}},
    "pooled": {
        "visible_when": {
            "category": {"value_is": "Background"},
            "example": {"metadata_truthy": "poolable"},
            "_context": {"is_group_member": True},
        },
    },
}


class ChainedHumanFreebiesForm(ConditionalFieldsMixin, ChainedSelectMixin, forms.Form):
    def get_conditional_context(self):
        context = super().get_conditional_context()
        if self.instance:
            context["is_group_member"] = getattr(self.instance, "is_group_member", False)
        return context

    def get_conditional_rules(self):
        return dict(BASE_CONDITIONAL_FIELDS)
```

Rule keys per target field:

| Key | Meaning |
|-----|---------|
| `visible_when` | `{source: checks}`; the field is visible only when **every** check holds |
| `hidden_when` | Same format; the field is hidden when **any** check holds (evaluated only if still visible) |
| `wrapper_id` | Optional id of the element to show or hide. The default is `form.add_prefix(name) + "_wrap"`. |

Checks on a source field: `value_is`, `value_in`, `value_not_in`, `checked_is` (for a
checkbox; other checks on the same source are then ignored), `metadata_is` (`{key:
value}` compared as strings against the selected option's metadata) and
`metadata_truthy` (`"key"`, true when the value is `"true"`, `"True"` or `True`). The
special source `_context` compares `get_conditional_context()` values with `==`. A
source that is not a field of the form fails its check.

| Method or attribute | Purpose |
|---------------------|---------|
| `conditional_fields` / `get_conditional_rules()` | The rules; override the method for dynamic rules |
| `conditional_context` / `get_conditional_context()` | Values for `_context` checks; also settable with the `conditional_context=` form kwarg |
| `conditional_js()` | This form's rules, context, and control and wrapper IDs as an inert `data-conditional-rules` JSON script. Render it with `{{ form.conditional_js }}`. |
| `media` | Adds `widgets/conditional.js`, except in htmx mode |
| `field_visibility(values)` | `{field: bool}` for a dict of submitted string values, with the same semantics as the browser |
| `current_values()` | The values the browser would read now (bound data, or initial values, with an unselected select counted as its first option) |
| `visibility`, `visibility_json()` | `field_visibility(current_values())`, as a dict or JSON |

Render each form's rule script with its fields. The browser manager applies each
script's rules to that form's rendered control IDs and toggles `d-none` on its
wrappers. Use the field's HTML name plus `_wrap` for the default wrapper ID.
For example, `example` uses `example_wrap` without a prefix and `x-example_wrap`
when the form has `prefix="x"`. If a rule sets `wrapper_id`, use that ID instead.

```django
<div id="{{ form.example.html_name }}_wrap">
    {% include "core/tl/field.html" with field=form.example %}
</div>
{{ form.conditional_js }}
```

The manager reapplies the current rules after htmx swaps and formset changes.
See [Conditional fields JavaScript](javascript.md#conditional-fields).

In htmx mode (after `ChainedSelectMixin.enable_htmx_chains()`), the form's media and
`conditional_js()` leave the browser manager out; the server computes visibility with
`field_visibility()` and the chargen views send it to the page as a `tg-visibility`
event (see [chained selects](chained-selects.md#htmx-mode)).

## Create or select

`CreateOrSelectField` is a `BooleanField` that defaults to optional. Checked means
create and unchecked means select. Use `label` for the checkbox label and
`group_name` to give its two containers a shared name. `CreateOrSelectWidget` uses
the field's HTML name as the default group. It adds `data-create-or-select-toggle`
and `data-create-or-select-group` and loads `widgets/create_or_select.js` through
Django media. [Field source](../fields/create_or_select.py) ·
[Widget source](../widgets/create_or_select.py)

For a `ModelForm` that selects one existing object or creates a new one, declare
the rule once in `CreateOrSelectMixin.create_or_select_config`. Name the toggle
and selection fields there, along with the error to show when no selection is made
in select mode. Use `select_or_create` as the toggle name.
[Mixin source](../mixins/create_or_select.py)

```python
# items/forms/mage/sorcerer_artifact.py (abridged)
class ArtifactCreateOrSelectForm(CreateOrSelectMixin, forms.ModelForm):
    create_or_select_config = {
        "toggle_field": "select_or_create",
        "select_field": "select",
        "error_message": "You must either select an existing Artifact or choose to create a new one.",
    }

    select_or_create = CreateOrSelectField(label="Create new Artifact?")
    select = forms.ModelChoiceField(queryset=SorcererArtifact.objects.all(), required=False)

    class Meta:
        model = SorcererArtifact
        fields = ["select_or_create", "select", "name", "rank", "description"]
```

- In select mode, the selection field checks the submitted choice against its
  queryset. The mixin adds the configured field error if no selection was made.
  It uses a selected object as `self.instance` and returns it from `save()`.
- The mixin runs normal `ModelForm` model validation and saving only in create mode.
- `is_creating()` reports the mode. `get_selected_object()` returns the existing
  object in select mode when a selection was made.

The ritual form uses the mixin to require `select_ritual` in select mode. A nested
workflow can define its own rule in `clean()`. The Rote creation form uses separate
`select_or_create_rote` and `select_or_create_effect` toggles and validates each
selection when its branch requires one.
[Ritual form](../../characters/forms/mage/numina.py) ·
[Rote form](../../characters/forms/mage/rote.py)

In the template, mark the two containers with the same group name:

```django
{% include "core/misc/check.html" with field=form.select_or_create %}
<div data-create-or-select-container="{{ form.select_or_create.html_name }}" data-create-or-select-mode="select">
    {% include "core/tl/field.html" with field=form.select %}
</div>
<div data-create-or-select-container="{{ form.select_or_create.html_name }}" data-create-or-select-mode="create" class="d-none">
    {% include "core/tl/field.html" with field=form.name %}
</div>
```

## Dot rating: `DotRatingInput`

[`widgets/dots.py`](../widgets/dots.py). A `NumberInput` rendered with clickable dots
(`widgets/dot_rating.html`). The number input stays the form control, so the form posts
the same value with or without JavaScript.

`DotRatingInput(*, minimum=0, maximum=5, label="", alpine=True, attrs=None)`:

- With `alpine=True`, the characters chargen shell loads the Alpine component
  `tgDots` from `characters/static/characters/js/chargen-components.js`. The widget
  uses that component on interactive chargen pages.
- With `alpine=False`, the widget declares `widgets/dot_rating.js` through Django
  Media. The widgets app's `window.TGDots` driver initializes the `data-dot-rating` markup.

`label` (default: the field name in title case) labels the button group; `minimum` and
`maximum` bound the rating. The chargen views swap bounded number fields to this widget
with `characters.views.core.chargen_mixins.use_dot_widgets()`.

## Option metadata: `OptionMetadataSelect`

`OptionMetadataSelect` renders choices as `(value, label)` pairs or
`(value, label, metadata)` triples. Each entry in the metadata mapping becomes a
`data-<key>` attribute on the `<option>`. The select gets `data-metadata-select` and
its Django media loads `widgets/metadata_select.js`, which fires a `metadata:change`
event and provides `OptionMetadata.get()`. [Widget source](../widgets/metadata_select.py).

Give a Django `ChoiceField` ordinary pairs for validation, then assign the triples
to its widget after form initialization.

```python
from django import forms

from widgets import OptionMetadataSelect

effect_choices = [
    ("existing", "Existing effect", {}),
    ("free", "Free effect", {"cost": 0}),
]


class EffectForm(forms.Form):
    effect = forms.ChoiceField(
        choices=[(value, label) for value, label, _ in effect_choices],
        widget=OptionMetadataSelect,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["effect"].widget.choices = effect_choices
```

Here `free` validates as a regular choice and renders with `data-cost="0"`. A choice
without metadata adds no metadata attributes. Chained fields have their own option
metadata handling. [Chained selects](chained-selects.md).

## Dynamic formsets: `{% formset %}`

[`templatetags/formset_tags.py`](../templatetags/formset_tags.py). A block tag that
renders a whole formset with add and remove buttons driven by
`widgets/formset_manager.js`.

```django
{% load formset_tags %}
{# characters/templates/characters/core/background_block/form.html (abridged) #}
{% formset form prefix="backgrounds" add_label="+ Add background" add_class="tl-btn tl-btn--ghost tl-btn--sm" remove_class="tl-btn tl-btn--quiet" wrapper_class="tl-bgrow" %}
    {% for hidden in subform.hidden_fields %}{{ hidden }}{% endfor %}
    {% include "core/tl/field.html" with field=subform.bg label="Background" help="" %}
    {% include "core/tl/field.html" with field=subform.rating label="Rating" help="" %}
{% endformset %}
```

It renders the management form, a container `<div id="<prefix>_formset"
data-formset-container data-formset-prefix="<prefix>">` with one row per form, a hidden
`<div id="empty_<prefix>_form" class="d-none">` holding the empty form's row, and an add
button (`data-formset-add`). Inside the block, render the row's fields through
`subform`. The outer `form` remains available. Each row is marked
`data-formset-form`. The block generates Remove buttons (`data-formset-remove`)
when `show_remove` is true, omitting initial rows if `can_delete` is false.
The block registers the formset's media, the empty form's
media and `formset_manager.js` for `{% page_media %}`.

| Argument | Default |
|----------|---------|
| first argument | The formset (required) |
| `prefix` | `formset.prefix` |
| `add_label` / `add_class` | `"Add"` / `""` |
| `remove_label` / `remove_class` | `"Remove"` / `"tg-btn btn-danger btn-sm"` |
| `wrapper_class` | `"form-row"` |
| `show_remove` | `True` |
| `animate` | `False` (adds `data-formset-animate`) |

Pass options as `key=value`. Quoted values are strings, `True` and `False` are
booleans, and other values resolve as template variables. Labels, prefixes, and
CSS classes are HTML-escaped. Labels explicitly marked safe retain their trusted
HTML markup.

For hand-built markup, the library also has `{% formset_script %}` (register the
manager's media), `{% formset_container prefix empty_form_id=None animate=False %}`
(container data attributes), `{% formset_add_btn prefix label="Add" **attrs %}` and
`{% formset_form_wrapper %}`, which adds the required `data-formset-form` marker
to a row. Put the Remove button inside its row and give the button the prefix of
the formset container that owns that row. The Mage wonder form templates in
`items` use these tags. `widgets.widgets.formset_manager_script_tag()` returns
the manager's `<script>` tag for code that needs it outside a template.

Indices below Django's `INITIAL_FORMS` are fixed, including on initial forms
without a primary key. Remove checks the row's own `DELETE` checkbox, when present,
and hides the row. An initial row without a `DELETE` checkbox stays in place.
Removing an extra row without that checkbox compacts the remaining extra indices.
[Formset JavaScript](javascript.md#formsets).

## Filterable lists

[`widgets/filterable.py`](../widgets/filterable.py) and
[`templatetags/filterable_list.py`](../templatetags/filterable_list.py). A client-side
filter for a server-rendered list, configured entirely with data attributes (listed in
[JavaScript](javascript.md#filterable-lists)). Load the script with:

```django
{% load filterable_list %}
{% filterable_list_script %}
```

The characters reference list shells (`characters/tl/reference_list.html` and
`characters/tl/ref2_list.html`) use the tag to register `widgets/filterable.js` for
`{% page_media %}`. For Python callers, `filterable_list_script_tag()` returns the
standalone `<script>` tag.

## Helpers

[`utils.py`](../utils.py):

- `config_script(value, **attrs)` returns `json_script(value)` with extra attributes on
  the `<script>` tag (for example `data-chain-tree="chain_0"`). The JSON is escaped for
  HTML and has type `application/json`, so it never runs.
- `normalize_choices(choices)` turns choice pairs, metadata triples, or model instances
  into dictionaries with string `value` and `label` keys for the JSON endpoint.
  The shared choice parser omits missing or falsy metadata in JSON responses, embedded
  trees, and `OptionMetadataSelect`. A nonempty mapping retains all its entries,
  including false, zero, and empty-string values.

## See also

- [Chained selects](chained-selects.md)
- [JavaScript](javascript.md)
- [Core templates and static files](../../core/docs/templates-and-static.md)
- [`core.views.generic.MultipleFormsetsMixin`](../../core/docs/views.md#multipleformsetsmixin)
- [Frontend architecture](../../docs/architecture/frontend.md)
