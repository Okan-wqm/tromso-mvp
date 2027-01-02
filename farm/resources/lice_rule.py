from django.utils.translation import gettext, gettext_lazy as _

from core import listprops as L
from core.crud import NONE, Resource, filter_by, offered

from ..forms.lice_rule import LiceRuleForm
from ..models import LiceRule, Site
from ..templatetags.health import lice_rule_asks, lice_rule_held, lice_rule_weeks

ABOUT = (
    (_('What is set'), _('The average of adult female lice per fish a site must stay below, and how many fish are examined in each cage, week '
                         'by week.')),
    (_('Which rule holds'), _('The area’s, from the regulation (lakselusforskriften § 8 and Vedlegg 1): the strictest of those that hold that '
                              'week. A site’s own decision (a zone’s rules, a permission of Mattilsynet) stands in its place.')),
    (_('The farm’s own stricter value'), _('Said beside the regulation’s.')),
)

class LiceRuleResource(Resource):
    """Setup › Reference data › Sea-lice limits (LAW-14, F8): what a site's sea-lice counts are judged by."""

    model = LiceRule
    form_class = LiceRuleForm
    name, plural = _('sea-lice limit'), _('sea-lice limits')
    url_prefix = 'lice-limits'
    search_fields = ['site__name', 'reference']
    list_template = 'farm/lice_rule_list.html'
    icon = 'bug'
    search_placeholder = _('Search by site or source')
    empty_text = _('No limit is on file: no sea-lice count is judged until one is.')

    @classmethod
    def queryset(cls):
        return super().queryset().select_related('site')

    @classmethod
    def filter_list(cls, request, objects):
        objects, chosen_kind = filter_by(request, objects, 'kind', LiceRule.Kind.choices, 'kind')
        sites = offered(request, 'site', Site.objects.filter(lice_rules__is_deleted=False).distinct().order_by('name'))
        objects, chosen_site = filter_by(request, objects, 'site', sites, 'site', allow_none=True)
        return objects, {'kinds': LiceRule.Kind.choices, 'chosen_kind': chosen_kind, 'sites': sites, 'chosen_site': chosen_site,
                         'none_value': NONE, 'about': ABOUT}

    @classmethod
    def list_filters(cls, view, context):
        return [
            L.choice('kind', _('What it sets'), context['chosen_kind'], [('', _('Limits and samples')), *context['kinds']]),
            L.choice('site', _('Site'), context['chosen_site'],
                     [('', _('Areas and sites')), (context['none_value'], _('The areas’ rules')),
                      *((site.pk, site.name) for site in context['sites'])]),
        ]

    @classmethod
    def list_rows(cls, view, objects, context):
        return {
            'columns': [L.column('kind', _('What it sets')), L.column('place', _('Area or site')), L.column('weeks', _('Weeks')),
                        L.column('asks', _('Value')), L.column('source', _('Source or decision'))],
            'how': L.hows(ABOUT, figures=False),
            'rows': [L.row(rule.pk, {
                'kind': L.title(view, context, rule, rule.get_kind_display()),
                'place': L.cell(rule.site.name if rule.site else rule.get_area_display()),
                'weeks': L.cell(lice_rule_weeks(rule), sub=[lice_rule_held(rule)]),
                'asks': L.cell(lice_rule_asks(rule), cut=False, sub=[gettext('in place of the area’s value')] if rule.in_place else ()),
                'source': L.cell(rule.reference or '–'),
            }, L.edit_delete(view, context, rule, str(rule))) for rule in objects],
        }
