# Chained selects

This page explains the cascading dropdowns in the `widgets` app: a child `<select>`
whose options depend on the value of its parent (affiliation, then faction, then
subfaction; category, then example, then value). It covers the fields, the form mixin,
the three ways a child gets its options, server-side validation and the JSON endpoint.
It is for developers writing forms with dependent choices.

## The pieces

| Piece | Where | Role |
|-------|-------|------|
| `ChainedChoiceField` | [`fields/chained.py`](../fields/chained.py) | A `ChoiceField` with `parent_field` and either `choices_map` or `choices_callback` |
| `ChainedModelChoiceField` | same | A `ModelChoiceField` with `parent_field` and `parent_fk`; `get_queryset_for_parent(value)` filters `queryset` on `{parent_fk: value}` |
| `ChainedSelect` | [`widgets/chained.py`](../widgets/chained.py) | The `<select>` for the classic (embedded tree or endpoint) modes; declares `widgets/chained.js` |
| `HtmxChainedSelect` | same | The `<select>` for htmx mode; declares no script |
| `ChainedSelectMixin` | [`mixins/chained.py`](../mixins/chained.py) | Links the fields of a form into chains, configures the widgets, populates children and validates |
| `chained_select_options` | [`views.py`](../views.py) | JSON options for registered forms |

## Declaring a chain

```python
from widgets import ChainedChoiceField, ChainedSelectMixin


class OriginForm(ChainedSelectMixin, forms.Form):
    affiliation = ChainedChoiceField(
        choices=[("traditions", "Traditions"), ("technocracy", "Technocracy")]
    )
    faction = ChainedChoiceField(
        parent_field="affiliation",
        choices_map={
            "traditions": [("hermetic", "Order of Hermes")],
            "technocracy": [("iteration_x", "Iteration X")],
        },
    )
```

`ChainedChoiceField(*, parent_field=None, choices_map=None, choices_callback=None,
empty_label="---------", choices=(), **kwargs)`:

- A root field (no `parent_field`) uses `choices`; an empty choice with `empty_label` is
  prepended when missing.
- A child field starts with only the empty choice. `get_choices_for_parent(value)`
  returns the empty choice plus `choices_map[value]` (a non-string value such as a pk
  is looked up by its string form when that is a key) or, failing that, the result of
  `choices_callback(value)`.
- Choices may be triples `(value, label, metadata)`. In the embedded tree and JSON
  endpoint modes, a nonempty metadata mapping becomes `data-*` attributes on the
  options. Missing or empty metadata is omitted. Conditional rules can use
  `metadata_is` and `metadata_truthy` to test the selected option.
  [ConditionalFieldsMixin](widgets.md#conditional-fields-conditionalfieldsmixin).
- `valid_value()` accepts any value for a child field; the mixin validates it against
  the parent in `clean()`.

## What `ChainedSelectMixin` does

The mixin calls `rebuild_chains()` during initialization. Call it again after
setting per-instance `choices_map` or `choices_callback` values. Rebuilding
retains any htmx options settings already enabled.

For classic widgets, `rebuild_chains()` works as follows.

1. Finds the chained fields and builds one chain per root: a chained field with no
   `parent_field`, followed by the child whose `parent_field` names it, and so on. Chains
   are named `chain_0`, `chain_1`, ... in field order.
2. Replaces each chain field's widget with a `ChainedSelect` if it is not one, and sets
   `chain_name`, `chain_position`, `parent_field` and `empty_label` on it.
3. Builds the choice tree for the chain: the root's choices under `_root`, and each
   child's `choices_map` under `"<parent field>:<parent value>"`. The tree is attached to
   the root widget, which renders it after itself as
   `<script type="application/json" data-chain-tree="chain_0">`.
4. Configures automatic AJAX for fields that have a `choices_callback` and an
   empty or missing `choices_map`. The owning app must register those fields.
   The widget gets the dotted `form_path` and an `ajax_url` from the form's
   `chained_ajax_url` or `reverse("__chained_select_ajax__")`. The reversed URL
   includes the mount prefix. A local choice map supplies an embedded tree.
5. Fills each child's choices from its parent's current value so a bound form
   re-renders with the right options.

`chain_value(name, submitted=None)` resolves one field's value. An explicit
`submitted` mapping or the form's bound data is read by HTML field name,
including the form prefix. On an unbound form the resolver uses the initial
value, reducing a model instance to its primary key. A select with no initial
value uses its first option. `ConditionalFieldsMixin.current_values()` uses the
same resolution for visibility rules and returns values keyed by logical field
name.

`clean()` checks each chained child with a value: the value must be among
`get_choices_for_parent(<cleaned parent value>)`, else the field gets "Invalid
selection for the chosen `<parent>`." (code `invalid_choice`). Only
`ChainedChoiceField` children are checked this way; a `ChainedModelChoiceField` child is
validated only against its own `queryset`, so narrow that queryset yourself.

Because chains start at a chained field with no parent, a chain whose root is a plain
`ChoiceField` (as `category` is in the freebie forms) is not configured for the classic
modes. `chain_for(name)` follows `parent_field` links from any field and is what htmx
mode uses.

## Three ways to fill a child

### Embedded tree (default)

When every child has a `choices_map`, all options are in the page. `chained.js` reads
the tree and, when a parent changes, fills the next child from
`tree["<parent>:<value>"]` and resets the ones below it. No request is made.

### JSON endpoint

When a registered child has a `choices_callback` and an empty or missing
`choices_map`, `chained.js` fetches its options. The default request at the
project root has this shape.

```text
GET /__chained_select__/?form=<form_path>&field=<child field>&parent_value=<id>
```

`tg.urls` includes `widgets.urls` at the root without a namespace, so
`reverse("__chained_select_ajax__")` resolves to `/__chained_select__/` in the
default deployment. The route has the `WIDGET` policy. Anonymous callers get
`{"error": "Authentication required"}` with status 401.
[URL declaration](../urls.py) · [JSON view](../views.py)

`chained_select_options` accepts GET requests for registered form and field
pairs. The registry maps dotted form paths to the allowed child fields. After
checking the registration and parent ID, the view resolves the registered path
with `import_string` and constructs the form with `user=request.user`. The form's
`allowed_chained_parent(field_name, parent_id)` decides which parents it would
offer that user.

| Check | Failure |
|-------|---------|
| Signed in | 401 `{"error": "Authentication required"}` |
| `form` is registered and `field` is one of its allowed fields | 400 `{"error": "Unknown form or field"}` |
| `parent_value` is an ASCII decimal string of at most 20 digits and at least 1 | 400 `{"error": "Invalid parent"}` |
| The parent is one the form would offer this user | 400 `{"error": "Invalid parent"}` |

On success, the view calls the field's `choices_callback` with the parent ID
and returns `{"choices": [{"value", "label"[, "metadata"]}]}` through
`normalize_choices`. Unexpected errors during form construction or choice loading
are logged and return HTTP 500 with `{"error": "Unable to load choices"}`. The
browser ignores responses whose request was superseded or reset.

Register each automatic AJAX form from its owning app with
`widgets.registry.register_chained_form(form_path, fields)`. The form must accept
the requesting `user` and implement `allowed_chained_parent()`. Form initialization
raises `ImproperlyConfigured` when a callback-only field lacks a registration.

`CharactersConfig.ready()` registers `characters.forms.mage.mage.MageCreationForm`
for `faction` and `subfaction`. Its parent check keeps the requested parent in the
form's allowed affiliation and faction choices.
[Registry](../registry.py) · [Characters app config](../../characters/apps.py) ·
[Endpoint tests](../tests/test_ajax_authorization.py)

### htmx mode

Call `form.enable_htmx_chains(options_url, options_param="_options", expected_fragment="chain-options")`
to fill child selects from a view through htmx. The form finds its chains through
`chain_for()`, which can start at a plain `ChoiceField`. It uses `chain_value()` to
fill each child from its parent and gives Django `(value, label)` pairs to render.

Each parent `HtmxChainedSelect` then sets `hx-get` to the options URL,
`hx-trigger="change"`, `hx-target="#<child id>"`, `hx-swap="innerHTML"`, and
`hx-sync="this:replace"`. `hx-include` sends the controls in that chain.
`hx-vals` sends the logical child name under `options_param`, and `data-tg-expect`
contains `expected_fragment`. Enabling this mode sets `form.htmx_chains = True`,
so `ConditionalFieldsMixin` leaves its browser script out. A standard form POST
still binds child options from the submitted parents.

Call `form.chain_options(name, submitted)` with the child's logical field name
and a mapping keyed by HTML field names, such as `request.GET`. The method
returns `None` for an unknown field or a field without a parent. The result
dictionary has four keys.

| Key | Value |
|-----|-------|
| `choices` | `(str(value), label)` pairs for the requested child's options |
| `resets` | `(auto_id, empty_label)` pairs for the child selects farther down the chain |
| `values` | Chain values by logical field name. The requested child and its descendants are blanked. |
| `ancestors` | Captured ancestor values keyed by their HTML field names, including any form prefix |

The owning view authorizes the request, renders the response, and applies any
visibility rules. Chargen uses the default `_options` parameter and explicitly
sets `expected_fragment="chargen-options"`. Its response includes `TG-Fragment:
chargen-options`, `TG-Chain` built from `ancestors`, and `tg-visibility` from
`field_visibility(values)` when the form provides it. [Character creation](../../docs/architecture/character-creation.md#interactive-htmx-workflows).

## Rendering

Render chained fields like any other field; the media is collected by
`{% page_media %}` in the base template:

```django
{% include "core/tl/field.html" with field=form.affiliation %}
{% include "core/tl/field.html" with field=form.faction %}
```

In a fragment that does not extend `core/tl_base.html`, add `{{ form.media }}`.

## See also

- [Widgets](widgets.md)
- [JavaScript](javascript.md#chained-selects)
- [Character creation](../../docs/architecture/character-creation.md)
- [Route policies](../../core/docs/permissions-and-policies.md#route-policies)
- [`widgets/mixins/chained.py`](../mixins/chained.py)
