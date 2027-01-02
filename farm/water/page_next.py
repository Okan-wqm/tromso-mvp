"""Operations › Water chemistry's Latest, Waiting for a sample and History in the new look (farm.water.views.water_page behind `?ui=next`): the
table on the shared list page (island `list-page`, frontend/islands/ui/ListPage.tsx, words of core/listprops.py) from the
context the view read for the classic page (templates/farm/water.html), in its words: the same rows, the same values
judged on read (farm/water/read.py), the same filters as one GET form with the same names and values. The tabs, the
"How it is worked out" (what a value is judged by, what raises an alarm) and a history's heading are the island's and the server's
(templates/farm/water_next.html).

A value is said as Production units says it (farm.stock.units_next.value_cell): its figure, in its status's chip when it
is critical, a warning, cannot be evaluated or is stale (never drawn as an OK one), what was measured when it is stored
converted, the unit's own older value a status keeps, how it was worked out and why it could not be, and on Latest where
it came from and how old it is. A point's status is its chip in the classic words ("Warning, no recent data")."""
from django.utils import formats
from django.utils.translation import gettext as _, ngettext

from core import listprops as L, ui
from core.people import recorder
from core.templatetags.dates import site_clock

from .. import words
from ..models.water_point import owner_key
from ..stock.units_next import POINT_CHIP, point_said, value_cell
from ..templatetags.water import sample_clock

ALERT_ROWS = ('critical', 'warning')


def judged():
    """How a value of Latest and History is judged and what one outside its limits does, at the table's foot (core.listprops.explained);
    when the alarms were last checked only while they are (alarms/watch.py): that they are not stands at the page's top."""
    from alarms import watch
    now, raises = watch.state(), _('A warning or a critical value raises an alarm (Company › Alarms).')
    if now.checked:
        raises += ' ' + _('The alarms were last checked %(at)s.') % {'at': formats.date_format(site_clock(now.last_pass_at), 'DATETIME_FORMAT')}
    return L.hows([
        (_('How a value is judged'), _('Against the water limits as they are now, for the fish in the unit that day. A sample of a loop is '
                                       'judged for every unit of the loop.')),
        (_('A unit without fish'), _('Its values are shown with no limit.')),
        (_('Where a value was taken'), _('Each says its sampling point. The water of a unit is that of its middle point.')),
        (_('What raises an alarm'), raises)])


def _columns(parameters):
    return [L.column(parameter.code, parameter.short, numeric=True) for parameter in parameters]


def _sites(context):
    site = context['site']
    return L.choice('site', _('Site'), site.pk if site else '',
                    [('', _('All sites')), *((each.pk, each.name) for each in context['sites'])])


def _status(context):
    return L.choice('status', _('Status'), context['chosen_status'], [('', _('All statuses')), *context['statuses']])


def _not_judged(water):
    """What the point's status does not cover, each with its reason; where nothing is judged the status says why itself."""
    return [] if water.why_no_limit else water.why_not_judged


def latest_props(request, context):
    """Latest: a row per point (a unit's middle point, a loop, another point sampled lately), its status and its latest
    values, each with its origin and age; its history (Tank › Water for a unit, the history page for the others)."""
    rows = []
    for at, row in enumerate(context['rows']):
        owner, point, water = row['owner'], row['point'], row['water']
        place = owner.site.name if row['loop'] else ', '.join(
            name for name in (owner.production_department.name,
                              owner.production_department.site.name if owner.production_department.site else '') if name)
        said = point_said(water)
        cells = {
            'point': L.cell(owner.code, href=row['history_url'], strong=True,
                            sub=[point.name_and_kind if point else _('No middle point'), place]),
            'status': L.cell(chip=L.chip(POINT_CHIP.get(water.status, 'neutral'), said),
                             sub=[water.why_no_limit, *water.why_unevaluated, *water.why_silent, *water.why_calculated, *water.why_borrowed,
                                  *_not_judged(water), *water.why_unshown]),
            **{parameter.code: value_cell(reading, whole=True)
               for parameter, reading in zip(context['columns'], row['cells'])},
        }
        # A row without a point is a unit's (no middle point): its typed key, never a bare id beside the points' ids.
        key = point.pk if point is not None else '-'.join(map(str, owner_key(owner)))
        rows.append(L.row(f'{at}-{key}', cells,
                          [L.link(row['history_url'], _('History'), 'history')],
                          status=water.status if water.status in ALERT_ROWS else None))
    return {
        'csrfToken': '', 'tabs': None,
        'toolbar': L.bar(request, _('Water chemistry'), [_sites(context), _status(context)]),
        **L.over(_sensors_failed(request, context)), 'lines': [], 'how': L.explained([], judged()),
        'table': L.table(_('Latest water values, scrolls sideways'), [
            L.column('point', _('Sampling point')), L.column('status', _('Status')), *_columns(context['columns'])], rows),
        'empty': {'title': _('No %(plural)s match these filters') % {'plural': _('sampling points')}, 'text': None,
                  'link': {'href': context['latest_url'], 'label': _('Clear filters')}, 'add': None}
        if context['chosen_status'] else {'title': _('No units yet'), 'text': _(
            'Water is sampled at the sampling points of the tanks, ponds and cages of Setup, of the loops of its systems '
            'and of its equipment.'), 'link': None, 'add': None},
        'pager': None,
    }


def waiting_props(request, context):
    """Waiting for a sample: a row per place that waits today (farm/water/due.py), what it waits for with when each was last
    measured there, and its way into the sample form."""
    rows = []
    for row in context['rows']:
        owner, point = row['owner'], row['point']
        place = owner.site.name if row['loop'] else f'{owner.production_department.name}, {owner.production_department.site.name}'
        rows.append(L.row('-'.join(map(str, owner_key(owner))), {
            'point': L.cell(owner.code, href=row['history_url'], strong=True,
                            sub=[point.name_and_kind if point else _('No sampling point'), place]),
            'waits': L.cell(row['asked'], sub=row['waits'], keep=0),        # when each was last measured: in the fold-out
        }, [L.link(row['record_url'], _('Record sample'), 'plus', labelled=True)] if row['record_url'] else []))
    return {
        'csrfToken': '', 'tabs': None,
        'toolbar': L.bar(request, _('Water chemistry'), [_sites(context)], keep=[('view', 'waiting')]),
        **L.over(_sensors_failed(request, context)), 'lines': [str(context['sampled_every'])],
        'table': L.table(_('Waiting for a sample'), [L.column('point', _('Sampling point')), L.column('waits', _('Waits for'))], rows),
        'empty': {'title': _('No unit waits for a sample today.'), 'text': None, 'link': None, 'add': None},
        'pager': None,
    }


def _sensors_failed(request, context):
    return [L.notice('sensors-failed', 'warning', _(
        'The live sensor values could not be read: the values below come from the water samples only.'),
        link=(ui.url_open(request.user, 'sensors:live'), _('Live sensor values')))] if context['sensors_failed'] else []


def history_props(request, context):
    """History: the samples of the span, newest first, a page at a time, each value judged on read; a voided sample
    struck through with who voided it and why; Void for a person who may."""
    owner, point = context['owner'], context['point']
    filters = [_sites(context), L.choice(
        'owner', _('Unit, system or equipment'), next((value for _label, options in context['owner_groups']
                                                       for value, _text, selected in options if selected), ''),
        [('', _('All units, systems and equipment'))],
        groups=[(label, [(value, text) for value, text, _selected in options]) for label, options in context['owner_groups']])]
    if owner is not None:
        filters.append(L.choice('point', _('Sampling point'), point.pk if point else '',
                                [('', _('All its points')), *((each.pk, each.name_and_kind)
                                                              for each in context['point_choices'])]))
    filters += [L.day('from', _('From'), context['start']), L.day('to', _('To'), context['end']),
                L.check('alerts', _('Only warnings and criticals'), context['alerts_only'])]
    rows = []
    for row in context['history']:
        sample = row.sample
        moment = formats.date_format(sample_clock(sample), 'DATETIME_FORMAT')
        voided = [_('voided by %(name)s: %(reason)s') % {
            'reason': sample.void_reason, 'name': recorder(sample.deleted_by)}] \
            if sample.is_deleted else []
        cells = {
            'measured': L.cell(moment, sub=[*voided, *row.why_calculated]),
            'point': L.cell(sample.point.owner.code, href=row.history_url, strong=True,
                            sub=[sample.point.name_and_kind]),
            'source': L.cell(sample.get_source_display(), sub=[sample.notes]),
            **{parameter.code: value_cell(reading, latest=False, whole=True)
               for parameter, reading in zip(context['columns'], row.cells)},
            'by': L.cell(recorder(sample.created_by)),
        }
        actions = [L.link(row.void_url, _('Void'), 'x', danger=True, labelled=True)] if getattr(row, 'void_url', '') else []
        if getattr(row, 'again_url', ''):
            actions.append(L.link(row.again_url, _('Enter again'), 'repeat', labelled=True))
        rows.append(L.row(sample.pk, cells, actions, voided=sample.is_deleted,
                          status=None if sample.is_deleted or row.status not in ALERT_ROWS else row.status))
    notices = []
    if context['clipped']:
        notices.append(L.notice('clipped', 'warning', ngettext(
            'A page shows at most %(days)s day: the first day was moved.',
            'A page shows at most %(days)s days: the first day was moved.', context['span']) % {'days': context['span']}))
    foot = [L.foot(line) for line in context['unshown']]
    if rows:
        foot.append(L.foot(context['file_holds'], (context['files']['csv'], _('Download the samples (CSV)')),
                           (context['files']['excel'], words.FOR_EXCEL)))
    return {
        'csrfToken': '', 'tabs': None,
        'toolbar': L.bar(request, _('Water chemistry'), filters, keep=[('view', 'history')]),
        **L.over(notices), 'lines': [], 'how': L.explained([], judged()), 'foot': foot,
        'table': L.table(_('Water samples, scrolls sideways'), [
            L.column('measured', _('Measured at')), L.column('point', _('Sampling point')), L.column('source', _('Source')),
            *_columns(context['columns']), L.column('by', _('By'))], rows),
        'empty': {'title': _('No samples match these filters.'), 'text': _('From %(start)s to %(end)s.') % {
            'start': formats.date_format(context['start'], 'DATE_FORMAT'),
            'end': formats.date_format(context['end'], 'DATE_FORMAT')}, 'link': None, 'add': None},
        'pager': L.pager(context['page'], context['pager_query']),
    }


def page_props(request, context):
    """The list page's props of the tab the view drew (`showing_history`, `showing_waiting`), from its context."""
    props = history_props if context['showing_history'] else waiting_props if context['showing_waiting'] else latest_props
    return props(request, context)

