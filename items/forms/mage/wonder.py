from django import forms
from django.db import transaction

from characters.forms.mage.effect import EffectCreateOrSelectForm
from characters.models.mage.resonance import Resonance
from core.widgets import AutocompleteTextInput
from items.models.mage.artifact import Artifact
from items.models.mage.charm import Charm
from items.models.mage.talisman import Talisman
from items.models.mage.wonder import Wonder, WonderResonanceRating


class WonderResonanceRatingForm(forms.ModelForm):
    rating_limit = 5

    class Meta:
        model = WonderResonanceRating
        fields = ["resonance", "rating"]

    rating = forms.IntegerField(min_value=0, max_value=rating_limit, initial=0)
    resonance = forms.CharField(
        max_length=Resonance._meta.get_field("name").max_length,
        required=False,
        widget=AutocompleteTextInput(suggestions=[]),
    )

    def __init__(self, *args, suggestions=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.resonance_name = None
        if self.instance.pk is not None and self.instance.rating > self.rating_limit:
            self.fields["rating"] = forms.IntegerField(
                min_value=0, max_value=self.instance.rating, initial=0
            )
        if suggestions is None:
            suggestions = [x.name.title() for x in Resonance.objects.order_by("name")]
        self.fields["resonance"].widget.suggestions = suggestions
        self.fields["resonance"].widget.attrs.update({"placeholder": "Enter Resonance Trait"})
        if self.instance.resonance_id is not None:
            self.initial["resonance"] = self.instance.resonance.name

    def clean_resonance(self):
        self.resonance_name = self.cleaned_data["resonance"]
        if not self.resonance_name:
            return None
        if (
            self.instance.resonance_id is not None
            and self.resonance_name == self.instance.resonance.name
        ):
            return self.instance.resonance
        return Resonance.objects.filter(name=self.resonance_name).first()

    def clean_rating(self):
        rating = self.cleaned_data["rating"]
        if rating > self.rating_limit and rating != self.instance.rating:
            raise forms.ValidationError(f"Set a new rating of {self.rating_limit} or lower.")
        return rating

    def clean(self):
        cleaned_data = super().clean()
        if (
            "resonance" in cleaned_data
            and not self.resonance_name
            and (cleaned_data.get("rating") or 0) > 0
            and (self.instance._state.adding or self.has_changed())
        ):
            self.add_error("resonance", "Enter a Resonance trait for this rating.")
        return cleaned_data

    def save(self, commit=True):
        rating = super().save(commit=False)
        if commit:
            if rating.resonance_id is None and self.resonance_name:
                rating.resonance, _ = Resonance.objects.get_or_create(name=self.resonance_name)
            rating.save()
        return rating


class BaseWonderResonanceRatingFormSet(forms.BaseInlineFormSet):
    def __init__(self, *args, suggestions=None, **kwargs):
        kwargs.setdefault("queryset", WonderResonanceRating.objects.select_related("resonance"))
        super().__init__(*args, **kwargs)
        self.suggestions = suggestions or [
            x.name.title() for x in Resonance.objects.order_by("name")
        ]

    def _construct_form(self, i, **kwargs):
        # Pass suggestions to each form
        kwargs["suggestions"] = self.suggestions
        return super()._construct_form(i, **kwargs)


WonderResonanceRatingFormSet = forms.inlineformset_factory(
    Wonder,
    WonderResonanceRating,
    form=WonderResonanceRatingForm,
    formset=BaseWonderResonanceRatingFormSet,
    extra=1,
    can_delete=False,
)
WonderPowerFormSet = forms.formset_factory(EffectCreateOrSelectForm, extra=1)


class WonderForm(forms.Form):
    WONDER_CHOICES = [
        ("charm", "Charm"),
        ("artifact", "Artifact"),
        ("talisman", "Talisman"),
    ]

    wonder_classes = {
        "charm": Charm,
        "artifact": Artifact,
        "talisman": Talisman,
    }
    single_power_types = {"charm", "artifact", "periapt"}

    wonder_type = forms.ChoiceField(choices=WONDER_CHOICES, label="Wonder Type", required=True)
    name = forms.CharField(max_length=Wonder._meta.get_field("name").max_length, label="Name")
    description = forms.CharField(widget=forms.Textarea, label="Description", required=True)
    rank = forms.IntegerField(label="Rank", min_value=0, max_value=10)
    arete = forms.IntegerField(label="Arete", required=False)

    def __init__(self, *args, **kwargs):
        self.instance = kwargs.pop("instance", None)
        self.rank = kwargs.pop("rank", 0)
        if self.instance is not None:
            kwargs["initial"] = {
                "name": self.instance.name,
                "description": self.instance.description,
                "rank": self.instance.rank,
                "arete": getattr(self.instance, "arete", None),
                **(kwargs.get("initial") or {}),
                "wonder_type": self.instance.type,
            }
        super().__init__(*args, **kwargs)
        if self.instance is not None:
            label = str(self.instance._meta.verbose_name).title()
            self.fields["wonder_type"].choices = [(self.instance.type, label)]
            self.fields["wonder_type"].disabled = True
            if not hasattr(self.instance, "arete"):
                self.fields["arete"].disabled = True
        self.fields["name"].widget.attrs.update({"placeholder": "Enter name here"})
        self.fields["description"].widget.attrs.update({"placeholder": "Enter description here"})

        self.resonance_formset = WonderResonanceRatingFormSet(
            instance=self.instance,
            data=self.data if self.is_bound else None,
            prefix="resonance",
        )

        power_initial = self._initial_powers()
        self.effect_formset = WonderPowerFormSet(
            initial=power_initial,
            data=self.data if self.is_bound else None,
            prefix="effects",
        )
        if power_initial and self.instance.type in self.single_power_types:
            self.effect_formset.extra = 0

    def _initial_powers(self):
        if self.instance is None:
            return []
        if self.instance.type == "talisman" and self.instance.pk is not None:
            return [{"select": pk} for pk in self.instance.powers.values_list("pk", flat=True)]
        if self.instance.type in self.single_power_types and self.instance.power_id is not None:
            return [{"select": self.instance.power_id}]
        return []

    def _power_forms(self):
        return [form for form in self.effect_formset if form.cleaned_data]

    def is_valid(self):
        valid = super().is_valid()
        valid = valid and self.resonance_formset.is_valid()
        valid = valid and self.effect_formset.is_valid()
        return valid

    def save(self, commit=True):
        if not self.is_valid():
            raise ValueError("Save requires a valid Wonder form.")
        wonder_type = self.cleaned_data["wonder_type"]
        wonder = self.instance if self.instance is not None else self.wonder_classes[wonder_type]()
        for field in ("name", "description", "rank"):
            setattr(wonder, field, self.cleaned_data[field])
        if hasattr(wonder, "arete") and self.cleaned_data["arete"] is not None:
            wonder.arete = self.cleaned_data["arete"]
        if not commit:
            return wonder

        with transaction.atomic():
            wonder.save()
            self.resonance_formset.instance = wonder
            self.resonance_formset.save()
            effects = [form.save() for form in self._power_forms()]
            if wonder_type in self.single_power_types and effects:
                wonder.power = effects[0]
                wonder.save(update_fields=["power"])
            elif wonder_type == "talisman":
                wonder.powers.set(effects)
        return wonder

    def clean(self):
        cleaned_data = super().clean()
        wonder_type = cleaned_data.get("wonder_type")
        rank = cleaned_data.get("rank")
        if rank is None:
            return cleaned_data
        points = rank * 3
        # A blank Arete is None (allowed for Artifacts); cost it as equal to rank.
        arete = cleaned_data.get("arete")
        if arete is None and wonder_type == "periapt":
            arete = self.instance.arete
        if arete is None:
            arete = rank

        if cleaned_data.get("arete") is None and wonder_type in {"charm", "talisman"}:
            raise forms.ValidationError("Charms and Talismans must have Arete ratings")

        if not self.resonance_formset.is_valid():
            raise forms.ValidationError("Please correct the resonance errors below")

        if arete < rank and wonder_type in {"charm", "talisman"}:
            raise forms.ValidationError(
                "Charms and Talismans need Arete rating at least equal to rank"
            )
        if arete < rank and wonder_type == "periapt":
            self.add_error("arete", "Periapt Arete rating must be at least equal to rank.")
            return cleaned_data

        total_resonance_rating = sum(
            form.cleaned_data.get("rating", 0)
            for form in self.resonance_formset
            if form.cleaned_data and not form.cleaned_data.get("DELETE", False)
        )

        if total_resonance_rating < rank:
            raise forms.ValidationError("Resonance total must match or exceed rank")

        if not self.effect_formset.is_valid():
            raise forms.ValidationError("Please correct the effect errors below")
        initial_count = len(self.effect_formset.initial)
        if (
            self.effect_formset.initial_form_count() != initial_count
            or self.effect_formset.total_form_count() < initial_count
        ):
            raise forms.ValidationError("Include the Wonder's existing powers.")
        power_forms = self._power_forms()
        if wonder_type in {"charm", "artifact"} and not power_forms:
            raise forms.ValidationError("Choose or create a power for this Wonder.")
        if wonder_type in self.single_power_types and len(power_forms) > 1:
            raise forms.ValidationError("This Wonder can only have one power.")
        if wonder_type == "talisman" and len(power_forms) > rank:
            raise forms.ValidationError("Talismans may have up to their rank in powers.")
        if power_forms and wonder_type not in self.single_power_types | {"talisman"}:
            raise forms.ValidationError("This Wonder has no powers to configure.")

        max_cost = rank if wonder_type == "charm" else 2 * rank
        power_costs = [form.cost() for form in power_forms]
        if any(cost > max_cost for cost in power_costs):
            raise forms.ValidationError(f"Some Effects too expensive, maximum cost is {max_cost}")

        total_cost = total_resonance_rating - rank + sum(power_costs)
        if wonder_type != "talisman":
            total_cost += arete - rank

        if total_cost > points:
            raise forms.ValidationError(
                "Extra Resonance, Arete, and Effects must be less than 3 times the rank of the Wonder"
            )
        return cleaned_data
