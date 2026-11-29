# Widget JavaScript

This page describes the browser side of the `widgets` app: the seven scripts in
[`static/widgets/`](../static/widgets/), the markup each one looks for, the events they
fire and the global objects they expose. It is for developers writing templates that use
these components or scripts that talk to them. The server side is in
[widgets](widgets.md) and [chained selects](chained-selects.md).

## Common behaviour

- Each script is plain JavaScript with no dependencies, wrapped in an IIFE, and safe to
  load more than once: it returns early if its global already exists.
- Each initialises on `DOMContentLoaded` (or at once if the document has loaded) and
  again after `htmx:afterSwap`, so content swapped in by htmx is enhanced.
- Each makes `init()` safe to repeat, so an htmx swap can initialize the current
  elements without duplicating listeners.
- Configuration is read from `data-*` attributes and from inert
  `<script type="application/json">` tags; none of the scripts evaluates code from the
  page.
- Scripts are loaded through Django `Media` and `{% page_media %}` (see
  [widgets](widgets.md#page-media)); do not add `<script>` tags for them by hand.

| Script | Global | Loaded by |
|--------|--------|-----------|
| `chained.js` | `window.ChainedSelect` | `ChainedSelect` widget media |
| `conditional.js` | `window.ConditionalFields` | `ConditionalFieldsMixin.media` (not in htmx mode) |
| `create_or_select.js` | `window.CreateOrSelect` | `CreateOrSelectWidget` media |
| `dot_rating.js` | `window.TGDots` | `DotRatingInput(alpine=False)` media |
| `metadata_select.js` | `window.OptionMetadata` | `OptionMetadataSelect` media |
| `formset_manager.js` | `window.FormsetManager` | `{% formset %}`, `{% formset_script %}`, any formset in the context |
| `filterable.js` | `window.FilterableList` | `{% filterable_list_script %}` |

## Chained selects

`chained.js` handles selects with `data-chained-select`:

| Attribute | Meaning |
|-----------|---------|
| `data-chain-name` | The chain the select belongs to |
| `data-chain-position` | Its position (0 = root) |
| `data-parent-field` | The parent field name |
| `data-ajax-url`, `data-form-path` | Fetch options from the endpoint instead of the tree |
| `data-empty-label` | Label of the empty option |

Each chain instance groups selects with the same `data-chain-name` and Django
field prefix inside the same formset row or HTML form. The manager reads the live
`name` (or `id`) so added and renumbered rows keep their own chains. The part after
the last `-` is the logical field name. A root's adjacent
`<script type="application/json" data-chain-tree="<chain name>">` contains that
instance's option tree, keyed `"<parent field>:<parent value>"`.

When a select changes, the next select in the chain is filled (from the tree, or by
`fetch` from the endpoint with `field`, `parent_value` and `form` parameters, showing
"Loading..." and disabling the select meanwhile) and every select further down is reset
to its empty option. Options get `data-*` attributes from each choice's `metadata`. The
filled select fires `change` so the chain continues and conditional rules re-run.
Each child accepts only its current request while the initiating parent and value
are still current. Clearing a child or resetting it from an ancestor invalidates
its pending request. A failed current request shows "Error loading".

API: `ChainedSelect.init()`, `ChainedSelect.setValue(chainName, fieldName, value)`,
`ChainedSelect.getValues(chainName)`. The methods that take only a chain name use
the last live instance with that name in document order.

On interactive chargen pages chained selects use htmx attributes instead (see
[chained selects](chained-selects.md#htmx-mode)) and `chained.js` is not loaded.

## Conditional fields

`conditional.js` keeps one independent rule set per
`<script type="application/json" data-conditional-rules>` emitted by
`form.conditional_js`. Each set contains the form's rules, context, and the IDs
of its Django controls and template wrappers. Forms can use the same logical field
names with different prefixes on the same page.

The manager applies the rules when a source fires `change` or `metadata:change`.
It toggles `d-none` on the wrapper identified by the rule's explicit `wrapper_id`
or the default `form.add_prefix(name) + "_wrap"`. A field named `example` uses
`example_wrap` without a prefix. Outside formset rows, use page-unique IDs for source
controls and wrappers. For server evaluation through `field_visibility()`, see the
[ConditionalFieldsMixin reference](widgets.md#conditional-fields-conditionalfieldsmixin).

Metadata for `metadata_is` and `metadata_truthy` comes from `OptionMetadata.get()` when
that script is present, else from the selected option's `dataset`.

`ConditionalFields.init()` can run more than once. It picks up rules from
formset changes and `htmx:afterSwap`, then reapplies them to the current controls.
Place each formset row's rule script and wrappers inside that row. The manager
resolves IDs using the row's current prefix when FormsetManager renumbers them.
This covers the exact row prefix and IDs starting with that prefix followed by `-`,
with or without the leading `id_`. Other custom IDs are resolved as rendered inside
their row.
In server-driven htmx chains, chargen computes visibility and sends
`tg-visibility`. [Chained selects](chained-selects.md#htmx-mode).

## Create or select

`create_or_select.js` finds checkboxes with `data-create-or-select-toggle` and, for each
`data-create-or-select-group` value, the two containers
`[data-create-or-select-container="<group>"][data-create-or-select-mode="select"]` and
`[...][data-create-or-select-mode="create"]`. Checked shows the create container and
hides the select container (with `d-none`); unchecked does the reverse. A toggle without
both containers logs a warning and is left alone. It also re-initialises on
`formset:widgetsInit`.

API: `CreateOrSelect.setMode(group, createMode)`, `CreateOrSelect.getMode(group)`.

## Dot ratings

The widgets app owns the plain JavaScript driver `window.TGDots` in `widgets/dot_rating.js`.
`DotRatingInput(alpine=False)` loads it through widget media. The driver enhances
`[data-dot-rating][data-min][data-max]` containers holding a
number `<input>` and a hidden `.tg-dot-buttons` group of `button.tg-dot[data-value]`:

- enhancing hides the input and shows the dots;
- clicking dot *n* sets the rating to *n*, or to *n* − 1 when *n* is already the value
  (so a dot can be cleared), clamped to `data-min`..`data-max`, then fires `input` and
  `change` on the input so totals and validators update;
- typing in the input, or a script changing it and firing `input`/`change`, repaints the
  dots (`is-filled`, `aria-pressed`).

Click, input and change listeners are delegated to `document`. The driver exposes
`window.TGDots.enhance(root)` and `window.TGDots.paint(control)`.

The characters app owns the Alpine component `tgDots` in
[`chargen-components.js`](../../characters/static/characters/js/chargen-components.js).
The interactive chargen shell loads the script, which registers `tgDots` on
`alpine:init`. `DotRatingInput(alpine=True)` binds the control with `x-data="tgDots"`.

## Option metadata

`metadata_select.js` watches selects with `data-metadata-select` and, on change (and on
load when a value is selected), dispatches a bubbling `metadata:change` event with
`detail = {value, metadata, select}`, where `metadata` is the selected option's
`dataset`. `chained.js` also fires it through this script after refilling a select.

API: `OptionMetadata.get(selectOrSelector)`, `OptionMetadata.isTrue(select, key)`
(`"true"`, `"True"` or `true`), `OptionMetadata.getField(select, key, default)`,
`OptionMetadata.fireMetadataChange(select)`.

## Formsets

`formset_manager.js` manages `[data-formset-container][data-formset-prefix]` containers.

| Markup | Meaning |
|--------|---------|
| `data-formset-container`, `data-formset-prefix="<prefix>"` | The container rows are appended to |
| `data-formset-empty-form="<id>"` | Id of the empty-form template (default `empty_<prefix>_form`) |
| `data-formset-animate="true"` | Fade rows in and out |
| `data-formset-add="<prefix>"` | Add button |
| `data-formset-remove="<prefix>"` | Remove button inside a row owned by the container for this prefix |
| `data-formset-form` | Required marker on each row, including the empty-form template |

**Add** copies the empty form's inner HTML, replaces `__prefix__` with the current
`TOTAL_FORMS` value, appends the row, increments `id_<prefix>-TOTAL_FORMS`, re-runs
`ChainedSelect.init()` and `ConditionalFields.init()`, and dispatches `formset:widgetsInit`
on the row and `formset:added` (`detail = {prefix, index, form}`) on the container.

**Remove** looks for the button's nearest `[data-formset-form]` row. The row
must belong to the formset container named by the button's prefix. A missing row
marker or a different owning container leaves the DOM as it is.

Django's `INITIAL_FORMS` management value sets the boundary between initial and
extra rows. Initial rows keep their original indices, including rows without a
primary key. When a row has its own `DELETE` checkbox, Remove checks it and hides
the row so it stays in the POST with deletion marked. An initial row without that
checkbox stays in place.

Remove takes an extra row without a `DELETE` checkbox out of the DOM. The manager
then compacts only the extra indices, starting at `INITIAL_FORMS`, in `name`, `id`,
`label[for]` and `data-prefix` values. Hidden extra rows still count because they
are submitted. `TOTAL_FORMS` becomes `INITIAL_FORMS` plus the number of remaining
extra rows. When a row is hidden or removed, the manager dispatches
`formset:removed` on `document` with `detail = {prefix, form, deleted}`.

API: `FormsetManager.init()`, `FormsetManager.addForm(prefix)`,
`FormsetManager.addForms(prefix, count)`, `FormsetManager.getFormCount(prefix)`.

The empty form, container and button ids follow the conventions of
`core.views.generic.MultipleFormsetsMixin` (`<prefix>_formset`, `empty_<prefix>_form`).

## Filterable lists

`filterable.js` filters elements marked `data-filterable-item` inside a container
with `data-filterable-list="<name>"`. Each item belongs to its nearest list
container. Give each list a distinct name. Controls can be anywhere on the page.
A control with `data-filter-list="<name>"` matches only the list with that exact
name. A filter input without `data-filter-list` is shared across all lists.

| Attribute | On | Filter |
|-----------|----|--------|
| `data-filter-input="field"` | text input | Item's `data-field` contains the text (case-insensitive) |
| `data-filter-select="field"` | select | Item's `data-field` equals the value; with `data-filter-match="token"`, one of its space-separated words equals it |
| `data-filter-checkbox="field"` | checkbox (`value`) | Item has `data-field="<value>"` or a `data-field-<value>="true"`-style flag; the mode comes from the nearest `data-filter-mode` (`all`, default; `any`; `none`) |
| `data-filter-max="field"` | number input | Item's `data-field` is at most the value |
| `data-filter-clear` | button | Resets the filters for the matching list |
| `data-filter-count` | element | Shows "X of Y shown" for the matching list |
| `data-filter-no-results` | element | Shown when a nonempty list has no matches. Start it with `hidden` |

On a page with several lists, set `data-filter-list` on each Clear button, count, and
no-results message so each reports or acts on its own list. Single-list pages can
leave those controls unscoped. You can use more than one output element for a list.

Clearing a list resets its own filter inputs and any shared filter inputs it uses.
Every list using a cleared shared input refreshes, and the other lists' scoped
filters still apply. After `htmx:afterSwap`, the manager refreshes its lists and
matches their controls again. Hidden items get `display: none`.

## See also

- [Widgets](widgets.md)
- [Chained selects](chained-selects.md)
- [Frontend architecture](../../docs/architecture/frontend.md)
- [Core `tl.js`](../../core/docs/templates-and-static.md#tljs)
