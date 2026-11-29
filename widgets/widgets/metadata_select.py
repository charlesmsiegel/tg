"""Select widget with option metadata and a browser metadata:change event."""

from django import forms

from ..utils import split_choice


class OptionMetadataSelect(forms.Select):
    """
    A Select widget that attaches data attributes to options.

    Choices can be provided in two formats:
    - Standard: [(value, label), ...]
    - With metadata: [(value, label, {'key': 'value'}), ...]
    """

    class Media:
        js = ("widgets/metadata_select.js",)

    @property
    def choices(self):
        """Get choices as 2-tuples for Django's Select widget."""
        return self._choices

    @choices.setter
    def choices(self, value):
        """Set choices, extracting metadata from 3-tuples."""
        self._choices_with_metadata = {}
        normalized = []
        for choice in value:
            if len(choice) < 3:
                normalized.append(choice)
                continue
            option_value, label, metadata = split_choice(choice)
            normalized.append((option_value, label))
            key = str(option_value)
            if metadata is None:
                self._choices_with_metadata.pop(key, None)
            else:
                self._choices_with_metadata[key] = metadata
        self._choices = normalized

    def build_attrs(self, base_attrs, extra_attrs=None):
        """Add data-metadata-select attribute for JavaScript initialization."""
        attrs = super().build_attrs(base_attrs, extra_attrs)
        attrs["data-metadata-select"] = "true"
        return attrs

    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        """Create an option with data attributes from metadata."""
        # Get the base option dict from parent
        option = super().create_option(name, value, label, selected, index, subindex, attrs)

        # Check if we have metadata for this choice
        metadata = self._get_option_metadata(value, index)
        if metadata:
            if option["attrs"] is None:
                option["attrs"] = {}
            for key, val in metadata.items():
                option["attrs"][f"data-{key}"] = str(val)

        return option

    def _get_option_metadata(self, value, index):
        """
        Extract metadata for a specific option value.

        Looks up metadata from the stored _choices_with_metadata dict.
        """
        return self._choices_with_metadata.get(str(value))
