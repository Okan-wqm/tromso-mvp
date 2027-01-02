from django.utils.formats import number_format
from django.utils.translation import gettext_lazy as _

from core.crud import Resource
from core.models import AuditLog

from ..forms.freshness import longer_fresh
from ..forms.water import WaterFreshnessForm
from ..models import WaterFreshness


class WaterFreshnessResource(Resource):
    """Setup › Reference data › Water value age limits: per water parameter, how long a value says something about the water now
    (farm/water/freshness.py) how often it is sampled (farm/water/due.py) and how far from the last one, and under what, a value is
    asked about (farm/water/unusual.py): one row each, seeded, changed only (cross review F10)."""

    model = WaterFreshness
    form_class = WaterFreshnessForm
    name, plural = _('water freshness'), _('water freshness')
    url_prefix = 'water-freshness'
    actions = ('change',)
    list_template = 'farm/water_freshness_list.html'
    icon = 'timer'

    @classmethod
    def change_severity(cls, before, obj):
        """A longer freshness is critical (the person was asked: WaterFreshnessForm): a unit whose rounds stop then shows its
        last value as current for that much longer, and "no fresh oxygen" comes that much later (9-G3)."""
        longer = longer_fresh(obj.fresh_hours * 3600, before.fresh_hours * 3600)
        return AuditLog.Severity.CRITICAL if longer else super().change_severity(before, obj)

    # The list in the new look (core/listprops.py), in the classic list's words (farm/water_freshness_list.html).
    search_placeholder = _('Search')
    empty_text = _('One row per water parameter is made by the platform; it is changed, never added or deleted.')

    @classmethod
    def list_rows(cls, view, objects, context):
        from core import listprops as L
        return {
            'columns': [L.column('parameter', _('Parameter')), L.column('hours', _('Fresh for (hours)'), numeric=True),
                        L.column('days', _('Sampled every (days)'), numeric=True),
                        L.column('change', _('Ask about a change of more than'), numeric=True),
                        L.column('below', _('Ask about a value below'), numeric=True)],
            'rows': [L.row(row.pk, {
                'parameter': L.title(view, context, row, row.get_parameter_display()),
                'hours': L.cell(str(row.fresh_hours)),
                'days': L.cell('' if row.sample_days is None else str(row.sample_days)),
                'change': L.cell('' if row.ask_change is None else number_format(row.ask_change.normalize())),
                'below': L.cell('' if row.ask_below is None else number_format(row.ask_below.normalize())),
            }, L.edit_delete(view, context, row, str(row))) for row in objects],
        }
