"""Select the character sheet XP form by character model."""

from functools import singledispatch

from characters.forms.core.xp import XPForm
from characters.forms.mage.xp import MageXPForm
from characters.models.mage.mage import Mage


@singledispatch
def xp_form_class(character):
    """Return the XP form class for a character or its nearest registered base."""
    return XPForm


@xp_form_class.register(Mage)
def _mage_xp_form_class(character):
    return MageXPForm
