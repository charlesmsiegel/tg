# Mage chantries

This page explains how a Mage `Chantry` works: its fields and personnel, the point
rules that price its backgrounds and Integrated Effects, the service that spends and
refunds points, the three ways a chantry is created, the seven-step creation wizard,
and submission for approval. It is for developers changing chantry behaviour and for
agents that create or edit chantries. Terms such as Background, Integrated Effects and
Effect are defined in the [glossary](../../docs/reference/glossary.md).

## The model

Source: [`locations/models/mage/chantry.py`](../models/mage/chantry.py).

`Chantry` (`type = "chantry"`, `gameline = "mta"`) extends `BackgroundBlock` and
`LocationModel`.

| Field | Meaning |
|-------|---------|
| `faction` | FK `characters.MageFaction` |
| `leadership_type` | `panel`, `teachers`, `triumvirate`, `democracy`, `anarchy`, `single_deacon`, `council_of_elders`, `meritocracy` |
| `season` | `spring`, `winter`, `summer`, `autumn` |
| `chantry_type` | `exploration`, `ancestral`, `hereditary`, `college`, `squatter`, `war`, `library`, `healing`, `research`, `fortress`, `diplomatic` |
| `total_points` | The points the chantry has to spend |
| `integrated_effects_score` | The Integrated Effects rating, 0–10 |
| `integrated_effects` | M2M `characters.Effect`: the effects bought with that rating |
| `nodes` | M2M `Node` (related name `chantry_nodes`) |
| `chantry_library` | FK `Library` (related name `chantry`) |
| `members`, `leaders`, `investigator`, `guardian`, `teacher` | M2M `characters.Human` (related names `member_of`, `chantry_leader_at`, `investigator_at`, `guardian_of`, `teacher_at`) |
| `ambassador`, `node_tender` | FK `characters.Human` (related names `ambassador_from`, `tends_node_at`) |
| `cabals` | M2M `characters.Cabal` |

The chantry's backgrounds are `ChantryBackgroundRating` rows, reached through
`chantry.backgrounds`. `total_background_rating(property_name)` sums them, and the
`BackgroundBlock` properties (`chantry.allies`, `chantry.resources`...) read it; they are
read-only, since only the points service may change ratings. `node`, `library` and
`sanctum` are not such properties (django-polymorphic's accessors for those location
types hold the names), so call `total_background_rating()` for them. `get_traits()`
returns every allowed background's rating plus `integrated_effects` (the score);
`points_spent()` is `total_cost()`; `has_node()` compares the ranks of `nodes` with the
Node rating; `set_chantry_type()` saves and applies the type's free dots
(`apply_type_grants()`). `rank` is derived from `total_points` and cannot be set.

`get_independent_members()` returns members who belong to none of the chantry's
cabals. `Chantry.cleanup_character_organizations(character)` removes a character from
every chantry role; the module registers it with
`core.utils.CharacterOrganizationRegistry`, so it runs wherever that registry's
cleanup handlers are called.

### `ChantryBackgroundRating`

One purchased background. It inherits `bg` (FK `characters.Background`), `rating`,
`note`, `url` and `complete` from `core.models.BaseBackgroundRating`. A database
check constrains `rating` to 0 through 5 inclusive. The model adds these fields.

| Field | Meaning |
|-------|---------|
| `chantry` | FK `Chantry`, related name `backgrounds` |
| `display_alt_name` | Show the background's alternate name |
| `linked_location`, `linked_character` | Optional links to the object created for this rating in the wizard. A database check allows at most one link. |

Read and write the link through the `linked_object` property. The getter returns the
concrete (polymorphic) instance or `None`. The setter accepts a `LocationModel`
(Node, Library or Sanctum), a `CharacterModel` (an Allies NPC), or `None` and raises
`TypeError` for anything else. The two foreign keys point to separate polymorphic
tables.

On a recognized legacy schema,
[migration 0016](../../tg_schema/docs/migrations.md#0016_chantry_background_rating_checks)
clamps ratings to 0–5. When both links are set, it keeps the location link and
clears the character link. Both linked objects remain in the database.

## Point rules

The model defines the prices; the service in
[`locations/services/chantry_points.py`](../services/chantry_points.py) is the only
code that spends or refunds points. Views, forms and templates read the results and
never compute costs themselves.

### Background costs

`Chantry.allowed_backgrounds` lists the backgrounds a chantry may hold.
`Chantry.TRAIT_COSTS` defines the cost per dot. The Backgrounds step renders the
prices grouped by `Chantry.trait_cost_groups()`. For a name outside the price
table, `trait_cost(property_name)` returns an unaffordable cost.

`free_dots(property_name)` returns the dots held at no cost. A chantry whose
`chantry_type` is `library` gets `LIBRARY_TYPE_FREE_DOTS` (3) free Library dots; those
dots are also a floor that cannot be refunded.

- `bg_cost(rating)` = `trait_cost × max(0, rating - free_dots)`.
- `total_cost()` = the sum of `bg_cost` over every rating, plus
  `trait_cost("integrated_effects") × integrated_effects_score`.
- `points` (property) = `total_points - total_cost()`: the points left to spend.

### Funding

`total_points` is written only by the points service: `set_total_points(chantry, total)`
and `add_points(chantry, points)`. `funding_error(chantry, total)` is the rule they
apply: the total must be 0 or more and, on a saved chantry, at least `total_cost()`, so
the balance can never go negative behind the wizard's back. Every form that funds a
chantry goes through them:

| Form | How it funds |
|------|--------------|
| `ChantryCreateForm` (wizard entry) | `set_total_points()` on the unsaved chantry with the entered total |
| `ChantrySelectOrCreateForm`, creating | `set_total_points()` with the character's Chantry background rating |
| `ChantrySelectOrCreateForm`, joining | `add_points()` with that rating, as one atomic `UPDATE` |
| The direct create and update forms | `ChantryFundingMixin`: when the submitted total differs from the stored one, `clean_total_points()` asks `funding_error()` for a field error, and on a saved chantry `save()` writes the other fields with `update_fields` (never `total_points`) and then the total with `set_total_points()` under its lock, in one transaction. A storyteller edit cannot race a player's purchase into a negative balance; a submission matching the stored total leaves it untouched. The submitted total is absolute, so a join that lands between the page load and the save is replaced by it, as with any edit-the-total form. A refusal at save time (`ValidationError`) rolls the whole save back and becomes a form error. |

`add_points()` only funds a chantry whose status is in `OPEN_STATUSES` (`Un`, `Rev`),
checked in the same `UPDATE`: points joined into a chantry that left the wizard could
never be spent. `set_total_points()` has no status rule, since storytellers edit
approved chantries. `rank` follows `total_points`, so funding a chantry is the only way
to raise its rank.

### Rank

`rank` is a read-only property computed from `total_points`:

| `total_points` | Rank |
|----------------|------|
| 0–10 | 1 |
| 11–20 | 2 |
| 21–30 | 3 |
| 31–70 | 4 |
| 71 or more | 5 |

### Integrated Effects

`INTEGRATED_EFFECTS_NUMBERS` maps the Integrated Effects score to the effect points it
provides:

| Score | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 |
|-------|---|---|---|---|---|---|---|---|---|---|----|
| Effect points | 0 | 4 | 8 | 15 | 20 | 25 | 35 | 45 | 55 | 70 | 90 |

- `integrated_effects_number()` is the allowance for the current score.
- `spent_integrated_effect_points()` sums `rote_cost` over the chosen effects.
- `current_ie_points()` is the allowance minus the spent points.

An effect can be integrated when its `rote_cost` is positive and at most
`current_ie_points()`, and its `max_sphere` is at most the chantry's rank
(`chantry_points.affordable_effects()`).

## The points service

Source: [`locations/services/chantry_points.py`](../services/chantry_points.py).

Predicates read the chantry as passed. Mutations that read before writing acquire
the database lock and re-check their preconditions inside a transaction. See
[concurrent wizard changes](#concurrent-wizard-changes) for the PostgreSQL and
SQLite behavior. Invalid mutations raise `ValidationError`.
`MAX_BACKGROUND_RATING` is 5 and `MAX_IE_SCORE` is 10.

| Function | Kind | Behaviour |
|----------|------|-----------|
| `next_dot_cost(chantry, bg, current_rating=None)` | Predicate | 0 below the free floor, otherwise `trait_cost` |
| `background_purchase_error(chantry, bg, *, points=None, current_rating=None)` | Predicate | Why one more dot cannot be bought (not allowed, already at 5, too expensive), or `None` |
| `can_buy_background(chantry, bg)` | Predicate | `background_purchase_error(...) is None` |
| `ie_purchase_error(chantry, *, points=None)` / `can_buy_ie(chantry)` | Predicate | The same for an Integrated Effects dot |
| `affordable_backgrounds(chantry)` | Predicate | `(new, existing)`: allowed backgrounds not yet held, and held ratings, that can take one more dot now |
| `has_affordable_purchase(chantry)` | Predicate | Any background or Integrated Effects dot is affordable |
| `advance_wizard_step(chantry, expected_step)` | Mutation | Advances one step when the stored step matches and the chantry is open. Returns whether the update applied and updates the instance on success. |
| `affordable_effects(chantry)` / `has_affordable_effect(chantry)` | Predicate | Effects that fit the remaining effect points and the rank |
| `buy_background_dot(chantry, bg, *, note="", display_alt_name=False)` | Mutation | Creates the rating at 1 or raises the held one; returns the rating |
| `buy_ie_dot(chantry)` | Mutation | Raises `integrated_effects_score`; returns the new score and updates the passed instance |
| `background_removal_error(rating)` | Predicate | Refuses to go below the free floor |
| `remove_background_dot(rating)` | Mutation | Refunds one dot and deletes the rating at 0. A linked Node is removed from `chantry.nodes`, a linked Library is detached from `chantry_library` (and the chantry removed from its containers); the link, note and URL are cleared and `complete` reset, so the wizard asks again. The linked object is never deleted. |
| `ie_removal_error(chantry)` / `remove_ie_dot(chantry)` | Predicate / Mutation | Lowers the score unless the chosen effects would exceed the lower allowance |
| `remove_effect(chantry, effect)` | Mutation | Removes a chosen effect |
| `apply_type_grants(chantry)` | Mutation | For a library-type chantry, creates the Library rating at the floor or raises it to the floor; does nothing for other types |
| `funding_error(chantry, total)` | Predicate | Why `total` cannot be the chantry's `total_points` (negative, or below `total_cost()` on a saved chantry), or `None` |
| `set_total_points(chantry, total)` | Mutation | Sets `total_points` after `funding_error`; on a saved chantry locks and writes the row and updates the instance, on an unsaved one only sets the attribute for the caller to save. Returns the total |
| `add_points(chantry, points)` | Mutation | Adds a non-negative amount with one atomic `UPDATE ... SET total_points = total_points + points` (no read, so concurrent joins never lose points) whose `WHERE` also requires a status in `OPEN_STATUSES`; refuses a vanished chantry or one that left the wizard. Refreshes the instance and returns the new total |

## Three ways to create a chantry

| Route | Who | What happens |
|-------|-----|--------------|
| `/locations/mage/create/chantry/` (`locations:mage:create:chantry`, `ChantryBasicsView`) | Any logged-in user | `ChantryCreateForm` starts the wizard and sets `total_points`. This is the chantry's `get_creation_url()` and the menu target. |
| `/locations/mage/create/chantry/direct/` (`locations:mage:create:chantry_direct`, `ChantryCreateView`) | Staff, superusers, and scoped Mage storytellers and head storytellers | The all-fields form adds `chronicle` to `DIRECT_FORM_FIELDS` in [`views/mage/chantry.py`](../views/mage/chantry.py). `ChantryFundingMixin` checks `total_points` through `funding_error()`. |
| The Chantry background step of the Mage-family character wizards (`characters.views.mage.background_views.CharacterChantryBackgroundView`) | The character's player | `ChantrySelectOrCreateForm` either creates a chantry funded with the background's rating (owner = the character's player, chronicle = the character's chronicle, `status = "Un"`, `creation_status = 1`) or adds that rating, through `chantry_points.add_points()`, to one of the player's own unfinished chantries in the same chronicle (`joinable_chantries()`). The character is added to `members`. See [forms](forms.md#chantryselectorcreateform). |

The wizard offers chronicles from `readable_chronicles(user)` and lets the player
leave the field blank for a standalone chantry. A submitted chronicle outside
that scope yields HTTP 403. Before the first save, `prepare_created_object()`
checks the chronicle and applies the creation rules for ownership and status.
A player owns their unapproved draft. Staff and authorized storytellers can
create a shared chantry without a personal owner. The wizard sets
`creation_status = 1`, applies type grants, and redirects to the chantry.

The direct form uses `PermissionManager.manageable_chronicles(user, Chantry.gameline)`.
A scoped storyteller must select a chronicle they can manage for Mage. Staff
and superusers can create standalone chantries even when there are no chronicles.
The direct form applies type grants after saving. The list and wizard pages use
`can_create_directly` to show the link to authorized creators.

## The creation wizard

A chantry's `get_absolute_url()` is the polymorphic router `/locations/<pk>/`. For a
`Chantry` the registry's `dispatch_view` sends that request to `ChantryCreationView`,
a `core.views.generic.DictView` keyed on `creation_status`:

| `creation_status` | View | Step |
|-------------------|------|------|
| 1 | `ChantryPointsView` | Buy background and Integrated Effects dots with `ChantryPointForm` |
| 2 | `ChantryIntegratedEffectsView` | Choose or create effects with `ChantryEffectsForm` |
| 3 | `ChantryNodeView` | Detail each Node rating with `NodeForm` |
| 4 | `ChantryLibrarysView` | Detail each Library rating with `LibraryForm` |
| 5 | `ChantryAlliesView` | Detail each Allies rating with `characters.forms.core.linked_npc.LinkedNPCForm` |
| 6 | `ChantrySanctumView` | Detail each Sanctum rating with `SanctumForm` |

The router shows a step only while the chantry's `status` is `Un` or `Rev` and the
user has `EDIT_FULL` on it; a reader with `VIEW_FULL` but no edit right is sent to the
detail page, and anyone else gets a 404. Once `creation_status` passes 6, or the
chantry is submitted or approved, the router renders `ChantryDetailView`. Before any of
this, the generic router checks the `OBJECT_DETAIL` policy, so a user without
`VIEW_FULL` sees only the public projection. All steps use the template
`locations/mage/chantry/locgen.html` and post back to `/locations/<pk>/`.

### Concurrent wizard changes

The main wizard form carries `wizard_step`, the stored step when the page was
rendered. When detailing an unfinished background, it also carries
`wizard_rating`, that rating's ID. While the wizard is open, a mismatched
value redirects the browser to the current page.
The rating ID keeps a repeated submission from filling the next unfinished
background on the same step. A purchase repeated on the same step uses the
current eligibility checks. Legacy POSTs without these fields still use the
current step and rating, so a replay from a legacy caller can look like a new
submission.

Before changing the chantry, the wizard reloads it and checks its open status
and the user's edit permission. Step advances update the stored step only when
it still matches the expected step. PostgreSQL uses `select_for_update()` on
the Chantry row. On SQLite, the service starts with a single-table update to
acquire the writer before checking affordability and the current state. A
request whose earlier reads prevent it from acquiring the SQLite writer gets
a validation error asking the user to refresh and retry. A separate reader
can still block the enclosing request commit in SQLite rollback-journal mode.
If that commit times out, Django rolls back the request.

### Step 1: backgrounds

`ChantryPointForm` offers only what the service allows: the category (`Integrated
Effects`, `New Background`, `Existing Background`) and, chained to it, the backgrounds
from `affordable_backgrounds()`. Saving calls `buy_ie_dot()` or
`buy_background_dot()`. Submitting with no purchase selected advances to step 2 when
`has_affordable_purchase()` finds no available purchase. The service re-checks
the rule inside the write transaction. If a purchase fails after form
validation, the wizard shows the service's message on the same step.

### Step 2: Integrated Effects

`ChantryEffectsForm` selects an existing Effect (limited to `max_sphere <= rank`,
`rote_cost <= current_ie_points()`, not already chosen) or creates one, and adds it to
`integrated_effects`. Submitting with no effect selected advances to step 3 when
no effect points remain.

### Refunds

The Backgrounds step offers a refund for one dot of a purchased background.
Either of the first two steps can refund an Integrated Effects dot. The
Integrated Effects step can also remove a selected effect, freeing the effect
points it uses and keeping the Effect in the catalogue. Refunding an Integrated
Effects dot on that step returns to Backgrounds so the player can spend the
refunded chantry points.

Each refund posts to its own route. See [views and URLs](views-and-urls.md#routes-outside-the-registry).
`ChantryRemoveForm` validates the selected refund and calls the points service.
The service refuses a Library refund at the free floor or an Integrated Effects
dot refund if the selected effects would exceed the lower allowance. The wizard
displays the reason and keeps the purchase in place.

### Steps 3 to 6: detailing resources

`ChantryBackgroundView` (the base of the four step views) finds the chantry's first
incomplete rating of its background (`node`, `library`, `allies` or `sanctum`):

- With nothing to detail, GET shows the step without a form and POST advances.
- Otherwise, when the form has a `rank` field, it is fixed to the rating (the input's
  `min` and `max` are both set to it). On a valid POST the new
  object takes the chantry's owner and chronicle and `status = "Sub"`, and the rating
  records it: `note` (the object's name), `url`, `linked_object` and `complete = True`.
  When no incomplete rating of that background remains, the chantry advances.

A model form's instance gets the owner and chronicle before it is first saved, so a
library's generated books share them. The node step also adds the new node to
`chantry.nodes`, and the library step sets it as `chantry_library` (`set_library()`,
which also places the library inside the chantry), so `has_node()`, `has_library()` and
the refund service see them.

## Submission and return

Chantries go through the shared approval flow in `core.services.approval`
(see [XP and approvals](../../docs/architecture/xp-and-approvals.md)), which calls two
hooks on the model:

- `submission_errors()` returns the reasons the chantry cannot be submitted yet; the
  approval service refuses submission while the list is not empty, and the object
  actions template tag hides the submit button. The checks are: every wizard step
  finished (`creation_status > 6`); no more points spent than held; no affordable
  background or Integrated Effects purchase left; the chosen effects within the
  allowance; no affordable effect left; every rating an allowed background rated 1–5;
  and every Node, Library, Allies and Sanctum rating `complete`.
- `on_returned_for_revision()` sets `creation_status` back to 1 when a storyteller
  returns the chantry, so the owner re-enters the wizard at step 1.

## Editing an existing chantry

`/locations/mage/update/chantry/<pk>/` (`locations:mage:update:chantry`,
`ChantryUpdateView`) is the all-fields form for storytellers. Its policy is
`OBJECT_ST_WRITE`: the user needs a scoped editor role (admin, head storyteller or
storyteller of the chantry's chronicle) as well as `EDIT_FULL`. Changing
`chantry_type` runs `apply_type_grants()` after saving. The template
`locations/mage/chantry/form.html` must render every field in `DIRECT_FORM_FIELDS`;
a field the template omits is blanked on save.

## See also

- [Location models](models.md)
- [Nodes](nodes.md)
- [Location forms](forms.md)
- [Views and URLs](views-and-urls.md)
- [Character creation](../../docs/architecture/character-creation.md)
- [XP and approvals](../../docs/architecture/xp-and-approvals.md)
