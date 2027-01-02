from django.utils.translation import gettext, gettext_lazy as _

from core import listprops as L
from core.crud import Resource

from ..forms.control_rule import HealthControlRuleForm
from ..models import HealthControlRule
from ..templatetags.stock import fish

ABOUT = (
    (_('What is asked for'), _('How many health controls a site has in a year, by a veterinarian or fish-health biologist. It depends on its '
                               'production form and the most fish it held that year (akvakulturdriftsforskriften § 50, § 50a and § 62).')),
    (_('What is counted'), _('The health events of the kind “Vet or fish-health visit”.')),
)

class HealthControlRuleResource(Resource):
    """Setup › Reference data › Health controls (LAW-16): what a site's vet visits of the year are counted against."""

    model = HealthControlRule
    form_class = HealthControlRuleForm
    name, plural = _('health control rule'), _('health control rules')
    url_prefix = 'health-controls'
    search_fields = ['reference']
    list_template = 'farm/control_rule_list.html'
    icon = 'stethoscope'
    search_placeholder = _('Search by source')
    empty_text = _('No rule is on file: the year’s health controls are counted against nothing until one is.')

    @classmethod
    def filter_list(cls, request, objects):
        return objects, {'about': ABOUT}

    @classmethod
    def list_rows(cls, view, objects, context):
        return {
            'columns': [L.column('form', _('Production form')), L.column('from', _('From (fish)'), numeric=True),
                        L.column('year', _('Health controls a year'), numeric=True),
                        L.column('delivery', _('Before a live delivery')), L.column('source', _('Source'))],
            'how': L.hows(ABOUT, figures=False),
            'rows': [L.row(rule.pk, {
                'form': L.title(view, context, rule, rule.get_production_form_display()),
                'from': L.cell(fish(rule.from_fish)),
                'year': L.cell(rule.per_year),
                'delivery': L.cell(gettext('at most %(days)s days old') % {'days': rule.before_delivery_days}
                                   if rule.before_delivery_days else '–'),
                'source': L.cell(rule.reference or '–'),
            }, L.edit_delete(view, context, rule, str(rule))) for rule in objects],
        }
