"""Form controls for Tellurium Games.

Fields and mixins use Django's normal form binding and validation. Widgets expose
their browser behavior through Django Media and configuration on the form controls
so the same components work across the project's forms.
"""

# Chained Select exports (primary widget functionality)
from .fields.chained import ChainedChoiceField, ChainedModelChoiceField
from .fields.create_or_select import CreateOrSelectField
from .mixins.chained import ChainedSelectMixin
from .mixins.conditional import ConditionalFieldsMixin
from .mixins.create_or_select import CreateOrSelectMixin
from .views import chained_select_options
from .widgets.chained import ChainedSelect
from .widgets.create_or_select import CreateOrSelectWidget

# FilterableList exports
from .widgets.filterable import filterable_list_script_tag
from .widgets.metadata_select import OptionMetadataSelect

__all__ = [
    # Chained Select Widgets
    "ChainedSelect",
    "CreateOrSelectWidget",
    "OptionMetadataSelect",
    # Fields
    "ChainedChoiceField",
    "ChainedModelChoiceField",
    "CreateOrSelectField",
    # Mixins
    "ChainedSelectMixin",
    "ConditionalFieldsMixin",
    "CreateOrSelectMixin",
    # Views
    "chained_select_options",
    # FilterableList
    "filterable_list_script_tag",
]
