# Item forms

The `items` app uses registry-generated forms, a type chooser, placement on create,
and owner-limited edit forms. It also provides the Wonder form used by Mage
character creation, the Vampire artifact forms and the Sorcerer artifact chooser.

## Generated forms

Most item types have no form class. The registry builds a `ModelForm` from the
`fields` declared in [`items/registry.py`](../registry.py): the action's
`options["fields"]` when present, otherwise the spec's `fields`. `form_updates` then
adds placeholder attributes or help text to named fields. See
[views and URLs](views-and-urls.md#how-views-are-built) for the mechanism.

| Model | Create fields | Update fields (when different) |
|-------|---------------|--------------------------------|
| `ItemModel` | `name`, `description` | Same, or `LimitedItemEditForm` for editors without a scoped editor role |
| `Weapon`, `MeleeWeapon`, `ThrownWeapon` | `name`, `description`, `difficulty`, `damage`, `damage_type`, `conceal` | |
| `RangedWeapon` | Weapon fields plus `range`, `rate`, `clip` | |
| `Material` | `name`, `is_hard` | |
| `Medium` | `name`, `length_modifier_type`, `length_modifier` | |
| `Artifact` | `name`, `rank`, `background_cost`, `quintessence_max`, `description`, `power` | |
| `Charm` | Artifact fields plus `arete` | |
| `Talisman` | `name`, `rank`, `background_cost`, `quintessence_max`, `description`, `powers`, `arete` | |
| `Periapt` | Charm fields plus `max_charges`, `current_charges`, `is_consumable` | |
| `Grimoire` | `name`, `rank`, `background_cost`, `description`, `abilities`, `spheres`, `date_written`, `faction`, `practices`, `instruments`, `is_primer`, `language`, `length`, `cover_material`, `inner_material`, `medium`, `rotes` | Same without `background_cost` |
| `SorcererArtifact` | `name`, `rank`, `description` | |
| `Fetish`, `Talen` | `name`, `rank`, `description`, `gnosis`, `spirit` | |
| `Bloodstone` | `name`, `description`, `blood_stored`, `max_blood`, `is_active`, `created_by_generation`, `stone_type` | |
| `WraithRelic` | `name`, `description`, `level`, `rarity`, `pathos_cost` | |
| `WraithArtifact` | `name`, `description`, `level`, `artifact_type`, `material`, `corpus`, `pathos_cost` | |
| `Treasure` | `name`, `description`, `rating`, `treasure_type`, `creator`, `creation_method`, `permanence`, `special_abilities`, `glamour_storage`, `glamour_affinity` | |
| `Dross` | `name`, `description`, `quality`, `glamour_value`, `physical_form`, `color`, `source`, `is_stable`, `decay_rate`, `resonance`, `special_effects`, `restricted_to`, `is_consumable`, `recharge_method`, `container_description`, `estimated_value` | |
| `Relic` (Demon) | `name`, `description`, `relic_type`, `complexity`, `lore_used`, `power`, `material`, `house`, `is_permanent`, `difficulty`, `dice_pool` | |
| `HunterGear` | `name`, `description`, `gear_type`, `damage`, `range`, `rate`, `capacity`, `concealability`, `availability`, `legality`, `requires_training` | |
| `HunterRelic` | `name`, `description`, `power_level`, `background_cost`, `is_blessed`, `is_cursed`, `requires_faith`, `is_unique`, `powers`, `activation_cost`, `origin`, `limitations` | |
| `MummyRelic` | `name`, `description`, `rank`, `relic_type`, `era`, `original_owner`, `powers`, `ba_cost`, `associated_hekau`, `requires_sekhem`, `requires_ritual`, `is_cursed`, `is_unique`, `is_sentient`, `material`, `hieroglyphic_inscription`, `history`, `current_location_notes` | |
| `Vessel` | `name`, `description`, `rank`, `vessel_type`, `transfer_rate`, `efficiency`, `is_portable`, `requires_ritual`, `is_attuned`, `attuned_to`, `material`, `inscriptions` | Adds `current_ba` |
| `Ushabti` | `name`, `description`, `rank`, `purpose`, `physical_rating`, `mental_rating`, `special_abilities`, `material`, `size_description`, `appearance`, `command_word`, `obeys_only_creator`, `creator` | Adds `is_currently_animated`, `animation_duration_hours` |

The Fetish and Talen forms use rank to determine background cost and omit
Quintessence. See [computed fields](models.md#computed-fields-at-a-glance) for
how each item type determines its cost.

The Vessel update form reports a field error when its current Ba exceeds the
capacity for the submitted rank.

`Wonder` and `VampireArtifact` use form classes, described below.

Each type's form template (for example `items/mummy/vessel/form.html`) renders these
fields by name. When you add a field to the registry, add it to the template too;
[`tests/views/test_spread_forms.py`](../tests/views/test_spread_forms.py) fails when
a form field is not rendered.

## `ItemCreationForm`

Source: [`items/forms/core/item_creation.py`](../forms/core/item_creation.py).

A plain `Form` with chained selects (`widgets.ChainedSelectMixin`) used on the items
index and the public items list to pick a type to create.

| Field | Notes |
|-------|-------|
| `gameline` | `ChainedChoiceField`; choices are the `GameLine.CHOICES` that have at least one creatable type |
| `item_type` | `ChainedChoiceField` whose options depend on `gameline`; values are registry slugs, labels are `ModelSpec.menu_label` |

Pass the user: `ItemCreationForm(user=request.user)`. Without an authenticated user
the choices stay empty. The choices come from `registry.menu(user)`, so ordinary
players see only Mage types (see
[views and URLs](views-and-urls.md#creating-an-item-from-a-menu)). The form is
submitted with GET to `core:object_type_redirect`. The chooser also sends an
explicitly selected, readable `?chronicle=<pk>` as hidden context when present.
The staff index's automatic listing scope leaves the create context empty.

## Item placement on create

The create page for each registry `ItemModel` type renders a separate
[`ItemPlacementForm`](../forms/core/placement.py) with prefix `placement`.
All three fields are optional.

| Field | Choices |
|-------|---------|
| `chronicle` | Readable chronicles, with **No chronicle** as the default. A readable chronicle carried in the create URL preselects and locks this field. |
| `owned_by` (Held by) | The signed-in user's characters. Staff and superusers can also select other users' characters. |
| `located_at` (Located at) | Locations the user can open in full or see as a public detail card. Card access covers Public locations and Chronicle Only locations in a readable chronicle. |

Each holder and location must match the item's selected chronicle. Choosing
**No chronicle** requires standalone holders and locations. A readable launch
chronicle also narrows both lists to that chronicle. Validation reports an error
on the holder or location field when its selection belongs to a different scope.
The chronicle page's creation shortcut has its own chooser and can launch the
same typed create page.

## `LimitedItemEditForm`

Source: [`items/forms/core/limited_edit.py`](../forms/core/limited_edit.py).

A `ModelForm` on `ItemModel` with only `description`, `public_info` and `image`.
`_ItemUpdateView` gives it to editors who pass `EDIT_FULL` but lack a scoped editor
role, typically the item's owner, so they can describe the item without changing its
name or mechanics. The `image` help text notes that a new image needs storyteller
approval.

## Vampire artifact forms

Source: [`items/forms/vampire/artifact.py`](../forms/vampire/artifact.py).

| Form | Fields | Used by |
|------|--------|---------|
| `VampireArtifactForm` | `name`, `description`, `power_level` (input `min=1`, `max=5`), `background_cost` (`min=0`, `max=10`), `is_cursed`, `is_unique`, `requires_blood`, `powers`, `history` | Create for everyone; update for scoped editors |
| `LimitedVampireArtifactEditForm` | `description`, `history` | Update for other editors |

The `min`/`max` values are HTML input attributes only; the model does not constrain
these fields.

## `WonderForm`

Source: [`items/forms/mage/wonder.py`](../forms/mage/wonder.py).

`WonderForm` is owned by the `items` app. It creates Charms, Artifacts and Talismans
and edits existing Wonders, including their Resonance ratings and powers. The item
pages and the Mage, MtA human and Companion character creation steps use the same
form. The `characters` app supplies the Effect selector, Effect and Resonance traits.

### Fields and formsets

| Field | Notes |
|-------|-------|
| `wonder_type` | Chooses the class on create. On edit it displays the existing subtype and is disabled. |
| `name`, `description` | Required |
| `rank` | Required integer from 0 to 10, labeled "Rank" |
| `arete` | Optional integer. The edit form fills it from subtypes that store Arete. |
| `resonance_formset` | `WonderResonanceRatingFormSet`, prefix `resonance`. A new or changed positive rating requires a trait name. New rating values range from 0 to 5, and an existing higher rating can be kept. |
| `effect_formset` | `WonderPowerFormSet`, prefix `effects`. Each `characters.forms.mage.effect.EffectCreateOrSelectForm` row selects an existing Effect or defines a new one from Sphere ratings. |

Constructor keyword arguments: `instance` (an existing Wonder to edit) and `rank`
(stored on the form, default 0). The instance supplies the initial name, description,
rank, Arete, Resonance rows and selected powers. An edit must include the existing
power rows, even when the description is the only changed value. `is_valid()` requires
the form and both formsets to be valid.

### Validation rules (`clean()`)

With `rank` as R:

1. `rank` is required.
2. Charms and Talismans need `arete`, and `arete` must be at least R. A Periapt edit
   also checks that its Arete covers the rank.
3. The Resonance ratings must total at least R.
4. A Charm or Artifact requires one power. A Talisman may have up to R powers.
5. No single power may cost more than R (Charm) or 2R (Artifact, Talisman). A power's
   cost is the selected Effect's `cost()` or the sum of the Sphere ratings of a new one.
   Blank ratings on a new Effect count as zero.
6. Extra Resonance (total minus R), plus Arete above R for Charms, Artifacts and Periapts,
   plus the cost of every power must not exceed 3R.

### Saving

`save(commit=True)` updates the supplied instance or creates the chosen subtype. It
saves the Wonder, its Resonance ratings and its power links in one transaction.
New trait names are resolved when saving the ratings. Selecting an existing Effect
reuses that record. An Effect created in a power row is saved separately before the
form attaches it to the Wonder. The form returns the Wonder.

Because the concrete class is known only after validation, `_WonderCreateView` calls
`form.save(commit=False)` to get an instance before `prepare_created_object()` runs;
see [views and URLs](views-and-urls.md#custom-views).

The template is `items/mage/wonder/form_include.html` with
[`static/items/js/wonder-form.js`](../static/items/js/wonder-form.js); see
[templates](templates.md#wonder-form).

## `ArtifactCreateOrSelectForm`

Source: [`items/forms/mage/sorcerer_artifact.py`](../forms/mage/sorcerer_artifact.py).

A `ModelForm` on `SorcererArtifact` with `widgets.CreateOrSelectMixin`: tick
`select_or_create` to create a new artifact from `name`, `rank` and `description`, or
leave it unticked and choose one in `select` (any `SorcererArtifact`). Every field is
optional; the mixin requires a selection when not creating. `save()` returns the
selected artifact or the new one. The Sorcerer character wizard
(`characters.views.mage.sorcerer`) uses it with the template
`items/mage/artifact/form_include.html`.

## See also

- [Item models](models.md)
- [Views and URLs](views-and-urls.md)
- [Item templates](templates.md)
- [Character creation](../../docs/architecture/character-creation.md)
- [widgets app](../../widgets/README.md)
