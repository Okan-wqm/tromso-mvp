from django.utils.translation import gettext_lazy as _

from core import listprops as L
from core.crud import Resource

from ..forms.mortality_limit import MortalityLimitForm
from ..models import MortalityLimit
from ..templatetags.stock import fish, share

INTRO = _('From which share of the fish in a unit their deaths are raised, and from which they are critical, by their average '
          'weight. Judged from the stock records as they stand: a death entered late, corrected or voided changes it. Shown on '
          'the overviews, on Production units and in the unit’s panel, raised as an alarm, and asked about when a count takes a '
          'unit to critical.')


class MortalityLimitResource(Resource):
    """Setup › Reference data › Mortality limits (farm/stock/raised.py)."""

    model = MortalityLimit
    form_class = MortalityLimitForm
    name, plural = _('mortality limit'), _('mortality limits')
    url_prefix = 'mortality-limits'
    search_fields = ['reference']
    list_template = 'farm/mortality_limit_list.html'
    icon = 'alert'
    search_placeholder = _('Search by source')
    empty_text = _('No limit is on file: no rise in deaths is said anywhere until one is.')

    @classmethod
    def filter_list(cls, request, objects):
        return objects, {'intro': INTRO}

    @classmethod
    def list_rows(cls, view, objects, context):
        return {
            'columns': [L.column('fish', _('Fish')), L.column('from', _('From (g)'), numeric=True),
                        L.column('day', _('On a day: raised, critical'), numeric=True),
                        L.column('week', _('In 7 days: raised, critical'), numeric=True),
                        L.column('least', _('From (dead fish)'), numeric=True), L.column('source', _('Source'))],
            'notices': [L.notice('intro', 'info', INTRO)],
            'rows': [L.row(limit.pk, {
                'fish': L.title(view, context, limit, limit.get_target_display()),
                'from': L.cell(limit.from_said),
                'day': L.cell(f'{share(limit.day_warning)} · {share(limit.day_critical)}'),
                'week': L.cell(f'{share(limit.week_warning)} · {share(limit.week_critical)}'),
                'least': L.cell(fish(limit.least_dead)),
                'source': L.cell(limit.shown_reference or '–'),
            }, L.edit_delete(view, context, limit, str(limit))) for limit in objects],
        }
