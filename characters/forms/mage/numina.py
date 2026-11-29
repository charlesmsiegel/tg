from django import forms
from django.db.models import Q

from characters.models.core.ability_block import Ability
from characters.models.mage.focus import Practice
from characters.models.mage.sorcerer import (
    LinearMagicPath,
    LinearMagicRitual,
    PathRating,
    Sorcerer,
)
from widgets import ChainedChoiceField, ChainedSelectMixin, CreateOrSelectField, CreateOrSelectMixin

NUMINA_TOTAL = 5
NUMINA_TOTAL_ERROR = "Must choose exactly five levels of Numina"


class NuminaChoicesMixin:
    """Turn the chained Practice/Ability choice strings into model instances."""

    def clean_practice(self):
        value = self.cleaned_data.get("practice")
        return Practice.objects.filter(pk=value).first() if value else None

    def clean_ability(self):
        value = self.cleaned_data.get("ability")
        return Ability.objects.filter(pk=value).first() if value else None


class StartingNuminaFormSetMixin:
    """Chargen numina: the rated paths total exactly five levels."""

    def rows(self):
        return [
            form.cleaned_data
            for form in self.forms
            if form.cleaned_data.get("path") is not None
            and form.cleaned_data.get("rating") is not None
        ]

    def clean(self):
        super().clean()
        if any(form.errors for form in self.forms):
            return
        if sum(row["rating"] for row in self.rows()) != NUMINA_TOTAL:
            raise forms.ValidationError(NUMINA_TOTAL_ERROR)


class NuminaPathForm(NuminaChoicesMixin, ChainedSelectMixin, forms.ModelForm):
    class Meta:
        model = PathRating
        fields = ["path", "rating", "practice", "ability"]

    path = forms.ModelChoiceField(
        queryset=LinearMagicPath.objects.filter(numina_type="hedge_magic"),
        empty_label="Choose a Path",
    )
    rating = forms.IntegerField(min_value=0, max_value=5, initial=0)
    practice = ChainedChoiceField(choices=[], required=False)
    ability = ChainedChoiceField(parent_field="practice", choices_map={}, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        # Build practice choices
        practices = (
            Practice.objects.exclude(polymorphic_ctype__model="specializedpractice")
            .exclude(polymorphic_ctype__model="corruptedpractice")
            .order_by("name")
        )
        self.fields["practice"].choices = [("", "---------")] + [
            (str(p.pk), str(p)) for p in practices
        ]

        # Build ability choices_map (practice → abilities)
        ability_choices_map = {}
        for practice in practices:
            abilities = practice.abilities.all().order_by("name")
            ability_choices_map[str(practice.pk)] = [(str(a.pk), str(a)) for a in abilities]
        self.fields["ability"].choices_map = ability_choices_map

        # Re-run chain setup
        self.rebuild_chains()


class BaseNuminaPathRatingFormSet(StartingNuminaFormSetMixin, forms.BaseInlineFormSet):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        for form in self.forms:
            form.fields["path"].queryset = LinearMagicPath.objects.filter(numina_type="hedge_magic")
            # Hedge magic is cast through a practice and ability; rows lacking
            # either never counted toward the starting five levels.
            form.fields["practice"].required = True
            form.fields["ability"].required = True


NuminaPathRatingFormSet = forms.inlineformset_factory(
    Sorcerer,
    PathRating,
    form=NuminaPathForm,
    extra=1,
    can_delete=False,
    formset=BaseNuminaPathRatingFormSet,
)


class PsychicPathForm(NuminaChoicesMixin, ChainedSelectMixin, forms.ModelForm):
    class Meta:
        model = PathRating
        fields = ["path", "rating", "practice", "ability"]

    path = forms.ModelChoiceField(
        queryset=LinearMagicPath.objects.filter(numina_type="psychic"),
        empty_label="Choose a Path",
    )
    rating = forms.IntegerField(min_value=0, max_value=5, initial=0)
    practice = ChainedChoiceField(choices=[], required=False)
    ability = ChainedChoiceField(parent_field="practice", choices_map={}, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        # Build practice choices
        practices = (
            Practice.objects.exclude(polymorphic_ctype__model="specializedpractice")
            .exclude(polymorphic_ctype__model="corruptedpractice")
            .order_by("name")
        )
        self.fields["practice"].choices = [("", "---------")] + [
            (str(p.pk), str(p)) for p in practices
        ]

        # Build ability choices_map (practice → abilities)
        ability_choices_map = {}
        for practice in practices:
            abilities = practice.abilities.all().order_by("name")
            ability_choices_map[str(practice.pk)] = [(str(a.pk), str(a)) for a in abilities]
        self.fields["ability"].choices_map = ability_choices_map

        # Re-run chain setup
        self.rebuild_chains()


class BasePsychicPathRatingFormSet(StartingNuminaFormSetMixin, forms.BaseInlineFormSet):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        for form in self.forms:
            form.fields["path"].queryset = LinearMagicPath.objects.filter(numina_type="psychic")


PsychicPathRatingFormSet = forms.inlineformset_factory(
    Sorcerer,
    PathRating,
    form=PsychicPathForm,
    extra=1,
    can_delete=False,
    formset=BasePsychicPathRatingFormSet,
)


class NuminaRitualForm(CreateOrSelectMixin, forms.ModelForm):
    create_or_select_config = {
        "select_field": "select_ritual",
        "error_message": "Choose an existing ritual or create a new one.",
    }
    select_or_create = CreateOrSelectField(group_name="select_or_create")
    select_ritual = forms.ModelChoiceField(queryset=LinearMagicRitual.objects.all())

    class Meta:
        model = LinearMagicRitual
        fields = ["name", "description", "path", "level"]

    def __init__(self, *args, **kwargs):
        pk = kwargs.pop("pk")
        self.sorcerer = Sorcerer.objects.get(pk=pk)
        super().__init__(*args, **kwargs)
        for field in self.fields:
            self.fields[field].required = False

        self.fields["name"].required = False

        self.fields["name"].widget.attrs.update({"placeholder": "Enter name here"})
        self.fields["description"].widget.attrs.update({"placeholder": "Enter description here"})

        self.fields["path"].queryset = self.sorcerer.paths.all()

        rituals = Q()

        for path in self.sorcerer.pathrating_set.all():
            ritual_levels = list(
                self.sorcerer.rituals.filter(path=path.path).values_list("level", flat=True)
            )
            if ritual_levels:
                maximum_level_ritual = max(ritual_levels)
            else:
                maximum_level_ritual = 0

            rituals |= Q(
                **{
                    "path": path.path,
                    "level__lte": min([path.rating, maximum_level_ritual + 1]),
                }
            )
        examples = LinearMagicRitual.objects.filter(rituals).exclude(
            id__in=[x.id for x in self.sorcerer.rituals.all()]
        )

        self.fields["select_ritual"].queryset = examples
