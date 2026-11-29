"""Boolean toggle for forms that can select or create an object."""

from django import forms

from ..widgets.create_or_select import CreateOrSelectWidget


class CreateOrSelectField(forms.BooleanField):
    """An optional checkbox whose checked value selects create mode.

    Configure cross-field validation on the form through CreateOrSelectMixin.
    """

    widget = CreateOrSelectWidget

    def __init__(self, *, group_name=None, **kwargs):
        """Set the checkbox group alongside the standard BooleanField arguments."""
        kwargs.setdefault("required", False)
        kwargs.setdefault("widget", CreateOrSelectWidget(group_name=group_name))
        super().__init__(**kwargs)
