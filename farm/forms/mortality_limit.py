"""Setup › Reference data › Mortality limits: from which share of the fish their deaths are raised and critical."""
from django.utils.translation import gettext_lazy as _

from core.crud import TabbedForm

from ..models import MortalityLimit
from .stock import NOTES

MORTALITY_LIMIT_TABS = [('limit', _('Limit'), ['target', 'from_weight_g', 'day_warning', 'day_critical', 'week_warning',
                                               'week_critical', 'least_dead', 'reference'])]


class MortalityLimitForm(TabbedForm):
    tabs = MORTALITY_LIMIT_TABS

    class Meta:
        model = MortalityLimit
        fields = MORTALITY_LIMIT_TABS[0][2]
        widgets = {'reference': NOTES}
        help_texts = {
            'from_weight_g': _('The limit holds from this average weight up, until the next limit of these fish; the lowest one '
                               'holds for lighter fish too.'),
            'day_warning': _('The dead of one day, as a share of the fish in the unit that day. More than this is raised.'),
            'week_warning': _('The dead of today and the six days before it, as a share of the fish in the unit in those days.'),
            'least_dead': _('Fewer dead fish than this are never said to be raised: one fish of a small tank is a large share of '
                            'it.'),
            'reference': _('Where the numbers come from, or who in the farm set them.'),
        }
