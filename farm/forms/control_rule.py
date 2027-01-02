"""Setup › Reference data › Health controls: how many a year a site has, by its production form and its fish."""
from django.utils.translation import gettext_lazy as _

from core.crud import TabbedForm

from ..models import HealthControlRule
from .stock import NOTES

CONTROL_RULE_TABS = [('rule', _('Rule'), ['production_form', 'from_fish', 'per_year', 'before_delivery_days', 'reference'])]


class HealthControlRuleForm(TabbedForm):
    rare = ('before_delivery_days', 'reference')
    tabs = CONTROL_RULE_TABS

    class Meta:
        model = HealthControlRule
        fields = CONTROL_RULE_TABS[0][2]
        widgets = {'reference': NOTES}
        help_texts = {
            'production_form': _('As set on the site (Company › Sites).'),
            'from_fish': _('The rule holds from this number of fish on the site, until the next rule of the form.'),
            'per_year': _('Of a site with fish all year. With fish part of the year, the number is reduced in proportion.'),
            'before_delivery_days': _('Before fish leave the site alive, the last health control is no older than this. Empty: '
                                      'nothing is asked.'),
            'reference': _('The paragraph the numbers come from, or who in the farm set them.'),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        field = HealthControlRule._meta.get_field('production_form')
        self.fields['production_form'].choices = [('', _('Select the production form')), *field.choices]
