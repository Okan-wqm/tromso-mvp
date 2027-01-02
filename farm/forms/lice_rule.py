"""Setup › Reference data › Sea-lice limits: the limits and samples of an area, as the regulation states them, and a site's
own."""
from django import forms
from django.utils.translation import gettext_lazy as _

from core.crud import TabbedForm

from ..models import LiceRule, Site
from .stock import DATE, DECIMAL, NOTES

LICE_RULE_TABS = [('rule', _('Rule'), ['kind', 'area', 'site', 'first_week', 'last_week', 'value', 'in_place', 'valid_from',
                                       'valid_to', 'reference'])]


class LiceRuleForm(TabbedForm):
    rare = ('valid_from', 'valid_to', 'reference')
    tabs = LICE_RULE_TABS

    class Meta:
        model = LiceRule
        fields = LICE_RULE_TABS[0][2]
        localized_fields = ['value']
        widgets = {'value': forms.TextInput(attrs={**DECIMAL, 'placeholder': _('e.g. 0.2')}), 'valid_from': DATE, 'valid_to': DATE,
                   'reference': NOTES}
        help_texts = {
            'kind': _('A limit: the site’s average of adult female lice per fish must stay below it. A sample: at least so many '
                      'fish are examined in each cage.'),
            'area': _('For the regulation’s own values. Leave it empty for a rule of one site.'),
            'site': _('For a site’s own rule: the farm’s stricter limit, a zone’s rules, or a decision of Mattilsynet.'),
            'first_week': _('ISO weeks, both included; 1 to 53 is the whole year.'),
            'in_place': _('Only for a decision of Mattilsynet or a zone’s rules: its value counts instead of the area’s, also when '
                          'it is higher. Left empty, it is the farm’s own, stricter value, said beside the area’s.'),
            'valid_from': _('Empty: it has always held.'),
            'valid_to': _('Empty: it holds until further notice.'),
            'reference': _('Where the value comes from: the paragraph, the decision’s number, or who in the farm set it.'),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['kind'].choices = [('', _('Select what it sets')), *LiceRule.Kind.choices]
        self.fields['area'].choices = [('', _('One site')), *LiceRule.Area.choices]
        self.fields['site'].queryset = Site.objects.filter(type=Site.Type.SEA_CAGE).order_by('name')
        self.fields['site'].empty_label = _('Every site of the area')
