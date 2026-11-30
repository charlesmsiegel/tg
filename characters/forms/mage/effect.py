from django import forms
from django.forms import modelformset_factory

from characters.models.mage.effect import Effect
from widgets import CreateOrSelectField, CreateOrSelectMixin

SPHERE_FIELDS = (
    "correspondence",
    "time",
    "spirit",
    "matter",
    "life",
    "forces",
    "entropy",
    "mind",
    "prime",
)


class EffectForm(forms.ModelForm):
    class Meta:
        model = Effect
        fields = ["name", "description", *SPHERE_FIELDS]


EffectFormSet = modelformset_factory(Effect, form=EffectForm, extra=1, can_delete=False)


class EffectCreateOrSelectForm(CreateOrSelectMixin, forms.ModelForm):
    """Form for selecting an existing Effect or creating a new one."""

    create_or_select_config = {
        "toggle_field": "select_or_create",
        "select_field": "select",
        "error_message": "You must either select an existing effect or choose to create a new one.",
    }

    select_or_create = CreateOrSelectField(label="Create new Effect?")
    select = forms.ModelChoiceField(queryset=Effect.objects.all(), required=False)

    class Meta:
        model = Effect
        fields = ["select_or_create", "select", *EffectForm.Meta.fields]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.keys():
            self.fields[field].required = False

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get("select_or_create"):
            for sphere in SPHERE_FIELDS:
                if sphere in cleaned_data and cleaned_data[sphere] is None:
                    cleaned_data[sphere] = 0
        return cleaned_data

    def cost(self):
        selected = self.get_selected_object()
        if selected is not None:
            return selected.cost()
        return sum(self.cleaned_data.get(sphere) or 0 for sphere in SPHERE_FIELDS)


EffectCreateOrSelectFormSet = modelformset_factory(
    Effect, form=EffectCreateOrSelectForm, extra=1, can_delete=False
)
