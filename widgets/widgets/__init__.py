"""
Custom widget classes for the widgets app.
"""

from .chained import ChainedSelect
from .formset_manager import formset_manager_script_tag
from .metadata_select import OptionMetadataSelect

__all__ = [
    "ChainedSelect",
    "formset_manager_script_tag",
    "OptionMetadataSelect",
]
