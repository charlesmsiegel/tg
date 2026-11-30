from django import forms

from characters.models.core import CharacterModel
from game.models import Chronicle
from game.security import filter_readable_locations, readable_chronicles
from locations.models.core import LocationModel


class ItemPlacementForm(forms.Form):
    chronicle = forms.ModelChoiceField(
        queryset=Chronicle.objects.none(), required=False, empty_label="No chronicle"
    )
    owned_by = forms.ModelMultipleChoiceField(
        queryset=CharacterModel.objects.none(),
        required=False,
        label="Held by",
        help_text="Choose characters from the item's chronicle.",
    )
    located_at = forms.ModelMultipleChoiceField(
        queryset=LocationModel.objects.none(),
        required=False,
        label="Located at",
        help_text="Choose locations from the item's chronicle.",
    )

    def __init__(self, *args, user, launch=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["chronicle"].queryset = readable_chronicles(user).order_by("name")
        holders = CharacterModel.objects.order_by("name")
        if not (user.is_staff or user.is_superuser):
            holders = holders.filter(owner=user)
        locations = filter_readable_locations(user, LocationModel.objects.order_by("name"))
        if launch is not None:
            self.initial["chronicle"] = launch
            self.fields["chronicle"].disabled = True
            holders = holders.filter(chronicle=launch)
            locations = locations.filter(chronicle=launch)
        self.fields["owned_by"].queryset = holders
        self.fields["located_at"].queryset = locations

    def clean(self):
        cleaned_data = super().clean()
        if "chronicle" not in cleaned_data:
            return cleaned_data
        chronicle = cleaned_data["chronicle"]
        chronicle_id = chronicle.pk if chronicle is not None else None
        for field in ("owned_by", "located_at"):
            if any(obj.chronicle_id != chronicle_id for obj in cleaned_data.get(field, ())):
                self.add_error(field, "Choose records from the same chronicle as the item.")
        return cleaned_data
