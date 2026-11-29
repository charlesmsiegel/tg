"""Checkbox and browser media for forms that can select or create an object."""

from django import forms


class CreateOrSelectWidget(forms.CheckboxInput):
    """
    Show the create fields when checked and the existing-object select otherwise.

    Spread pages load the toggle script through Django Media and page_media.
    Include {{ form.media }} when rendering standalone fragments.

    Usage in template:
        <div data-create-or-select-container="{{ form.field_name.html_name }}" data-create-or-select-mode="select">
            {{ form.select_field }}
        </div>
        <div data-create-or-select-container="{{ form.field_name.html_name }}" data-create-or-select-mode="create">
            {{ form.create_fields }}
        </div>

    Use the same group value as the checkbox. By default it uses the full
    HTML field name, which includes any form prefix.
    """

    class Media:
        js = ("widgets/create_or_select.js",)

    def __init__(self, group_name=None, attrs=None):
        """Set the optional browser group shared with the form's containers."""
        self.group_name = group_name
        super().__init__(attrs=attrs)

    def get_group_name(self, name):
        """Get the group name for this toggle, deriving from field name if not set."""
        return self.group_name or name

    def render(self, name, value, attrs=None, renderer=None):
        # Add data attributes for the toggle
        if attrs is None:
            attrs = {}

        group_name = self.get_group_name(name)
        attrs["data-create-or-select-toggle"] = "true"
        attrs["data-create-or-select-group"] = group_name

        existing = attrs.get("class", "")
        attrs["class"] = f"{existing} create-or-select-toggle".strip()

        return super().render(name, value, attrs, renderer)
