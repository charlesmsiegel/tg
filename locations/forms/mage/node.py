from django import forms
from django.db import transaction

from characters.models.core.merit_flaw_block import MeritFlaw
from characters.models.mage.resonance import Resonance
from core.models import Number
from core.widgets import AutocompleteTextInput
from game.models import ObjectType
from locations.forms.mage.reality_zone import RealityZoneFormMixin
from locations.models.mage import Node
from locations.models.mage.node import NodeMeritFlawRating, NodeResonanceRating
from widgets import ChainedChoiceField, ChainedSelectMixin


class NodeResonanceRatingForm(forms.ModelForm):
    class Meta:
        model = NodeResonanceRating
        fields = ["resonance", "rating"]

    rating = forms.IntegerField(min_value=0, max_value=5, initial=0)
    resonance = forms.CharField(required=False, widget=AutocompleteTextInput(suggestions=[]))

    def __init__(self, *args, suggestions=None, **kwargs):
        super().__init__(*args, **kwargs)
        if suggestions is None:
            suggestions = [x.name.title() for x in Resonance.objects.order_by("name")]
        self.fields["resonance"].widget.suggestions = suggestions
        self.fields["resonance"].widget.attrs.update({"placeholder": "Enter Resonance Trait"})
        # The field is free text: show a saved rating's Resonance by name, not its pk,
        # so re-submitting the edit form keeps it.
        if self.instance.pk and self.instance.resonance_id is not None:
            self.initial["resonance"] = self.instance.resonance.name

    def clean_resonance(self):
        resonance = self.cleaned_data.get("resonance")
        return Resonance.objects.get_or_create(name=resonance)[0]


class BaseNodeResonanceRatingFormSet(forms.BaseInlineFormSet):
    def __init__(self, *args, suggestions=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.suggestions = suggestions or [
            x.name.title() for x in Resonance.objects.order_by("name")
        ]

    def _construct_form(self, i, **kwargs):
        kwargs["suggestions"] = self.suggestions
        return super()._construct_form(i, **kwargs)


NodeResonanceRatingFormSet = forms.inlineformset_factory(
    Node,
    NodeResonanceRating,
    form=NodeResonanceRatingForm,
    formset=BaseNodeResonanceRatingFormSet,
    extra=1,
    can_delete=False,
)


class NodeMeritFlawForm(ChainedSelectMixin, forms.ModelForm):
    class Meta:
        model = NodeMeritFlawRating
        fields = ["mf", "rating"]

    mf = ChainedChoiceField(choices=[], required=False)
    rating = ChainedChoiceField(parent_field="mf", choices_map={}, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        # Get node object type for filtering MeritFlaws
        n = ObjectType.objects.get_or_create(
            name="node", defaults={"type": "loc", "gameline": "mta"}
        )[0]

        # Build mf choices
        mfs = MeritFlaw.objects.filter(allowed_types__in=[n]).order_by("name")
        self.fields["mf"].choices = [("", "---------")] + [(str(mf.pk), str(mf)) for mf in mfs]

        # Build rating choices_map (mf → ratings)
        rating_choices_map = {}
        for mf in mfs:
            ratings = mf.ratings.all().order_by("value")
            rating_choices_map[str(mf.pk)] = [(str(r.pk), str(r.value)) for r in ratings]
        self.fields["rating"].choices_map = rating_choices_map

        # A saved row stores the rating's value; the select offers Number pks.
        if self.instance.pk and self.instance.mf_id is not None:
            self.initial["mf"] = str(self.instance.mf_id)
            number = self.instance.mf.ratings.filter(value=self.instance.rating).first()
            if number is not None:
                self.initial["rating"] = str(number.pk)

        # Re-run chain setup
        self.rebuild_chains()

    def clean_mf(self):
        """Convert string PK back to MeritFlaw object."""
        mf_pk = self.cleaned_data.get("mf")
        if mf_pk:
            return MeritFlaw.objects.get(pk=mf_pk)
        return None

    def clean(self):
        cleaned_data = super().clean()
        if "rating" not in cleaned_data:
            return cleaned_data

        # The chain validates the selected Number's PK before we store its value.
        rating_pk = cleaned_data["rating"]
        if rating_pk:
            try:
                cleaned_data["rating"] = Number.objects.get(pk=rating_pk).value
            except Number.DoesNotExist:
                self.add_error(
                    "rating",
                    forms.ValidationError("Select a valid rating.", code="invalid_choice"),
                )
        elif self.instance.pk and self.instance.mf_id is None and cleaned_data.get("mf") is None:
            # A deleted merit or flaw leaves its existing numeric rating on the Node.
            cleaned_data["rating"] = self.instance.rating
        else:
            self.add_error(
                "rating",
                forms.ValidationError("Choose a rating for this merit or flaw.", code="required"),
            )
        return cleaned_data


NodeMeritFlawRatingFormSet = forms.inlineformset_factory(
    Node,
    NodeMeritFlawRating,
    form=NodeMeritFlawForm,
    extra=1,
    can_delete=False,
)


class NodeForm(RealityZoneFormMixin, forms.ModelForm):
    class Meta:
        model = Node
        fields = (
            "name",
            "rank",
            "description",
            "ratio",
            "size",
            "quintessence_form",
            "tass_form",
            "contained_within",
            "gauntlet",
            "shroud",
            "dimension_barrier",
        )

    def __init__(self, *args, **kwargs):
        # Pop kwargs from GenericBackgroundView that this form doesn't use
        kwargs.pop("obj", None)
        kwargs.pop("npc_role", None)
        super().__init__(*args, **kwargs)
        self.fields["name"].widget.attrs.update({"placeholder": "Enter name here"})
        self.fields["quintessence_form"].widget.attrs.update(
            {"placeholder": "Enter Quintessence Form here"}
        )
        self.fields["tass_form"].widget.attrs.update({"placeholder": "Enter Tass Form here"})
        self.fields["description"].widget.attrs.update({"placeholder": "Enter description here"})
        self.fields["contained_within"].required = False

        self.resonance_formset = NodeResonanceRatingFormSet(
            instance=self.instance,
            data=self.data if self.is_bound else None,
            prefix="resonance",
        )
        self.merit_flaw_formset = NodeMeritFlawRatingFormSet(
            instance=self.instance,
            data=self.data if self.is_bound else None,
            prefix="merit_flaw",
        )

    def is_valid(self):
        valid = super().is_valid()
        valid = valid and self.resonance_formset.is_valid()
        valid = valid and self.merit_flaw_formset.is_valid()
        return valid

    def save(self, commit=True):
        if not self.is_valid() or not hasattr(self, "weekly_output"):
            raise ValueError("The Node could not be saved because the data didn't validate.")

        node = super().save(commit=False)
        node.set_rank(self.cleaned_data["rank"])
        node.quintessence_per_week, node.tass_per_week = self.weekly_output
        if commit:
            with transaction.atomic():
                # Write the Node row first to serialize form saves before changing ratings.
                node.save()
                self.save_m2m()
                for formset in (self.resonance_formset, self.merit_flaw_formset):
                    formset.instance = node
                    formset.save()
                self.save_reality_zone(node)
                # Unchanged inline forms leave concurrent edits to their rows intact.
                node.update_output()
                if (node.quintessence_per_week, node.tass_per_week) != self.weekly_output:
                    node.save(update_fields=["quintessence_per_week", "tass_per_week"])

        return node

    def clean(self):
        cleaned_data = super().clean()

        rank = cleaned_data.get("rank")
        if rank is None:
            raise forms.ValidationError("Rank cannot be none")

        ratio = cleaned_data.get("ratio")
        size = cleaned_data.get("size")
        if ratio is None or size is None:
            return cleaned_data

        if not self.resonance_formset.is_valid():
            raise forms.ValidationError("Please correct the resonance errors below")

        if not self.merit_flaw_formset.is_valid():
            raise forms.ValidationError("Please correct the merit/flaw errors below")

        if self.can_edit_reality_zone and not self.reality_zone_formset.is_valid():
            raise forms.ValidationError("Please correct the reality zone errors below")

        self.clean_reality_zone(rank)
        self.weekly_output = Node.calculate_weekly_output(
            rank=rank,
            resonance_total=self._rating_total(self.resonance_formset),
            merit_flaw_total=self._rating_total(self.merit_flaw_formset),
            ratio=ratio,
            size=size,
        )
        return cleaned_data

    @staticmethod
    def _rating_total(formset):
        """Sum each submitted row after verifying that Django will save it."""
        existing_ids = {row.pk for row in formset.get_queryset()}
        initial_ids = [form.instance.pk for form in formset.initial_forms]
        if len(initial_ids) != len(existing_ids) or set(initial_ids) != existing_ids:
            raise forms.ValidationError("Node ratings changed. Reload the form and try again.")
        return sum(
            form.cleaned_data.get("rating", 0)
            for form in formset
            if form.cleaned_data and not form.cleaned_data.get("DELETE", False)
        )
