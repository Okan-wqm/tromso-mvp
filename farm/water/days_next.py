"""Water chemistry › Temperature days used for withdrawal in the new look (`?ui=next`): the rows of farm/water/days_page.py on
the shared list page (island `list-page`, core/listprops.py), in the words of templates/farm/temperature_days.html."""
from django.template.defaultfilters import floatformat
from django.utils import formats
from django.utils.translation import gettext as _, gettext_lazy, pgettext

from core import listprops as L

from .. import words


def _row(row):
    day = row.day
    return L.row(day.pk, {
        'day': L.cell(formats.date_format(day.day, 'DATE_FORMAT'), strong=True),
        'place': L.cell(row.place, sub=[_('Channel %(number)s') % {'number': day.channel_no}]),
        'mean': L.cell(f'{floatformat(day.mean_c, 2)} °C'),
        'counts': L.cell(chip=L.chip('ok', pgettext('a temperature day', 'Counts')) if day.counts else L.chip('warning', _('Does not count')),
                         sub=[row.not_counted]),
        'measured': L.cell(row.measured, sub=[_('%(count)s good readings') % {'count': formats.number_format(day.readings)}]),
        'made': L.cell(row.made, sub=[row.voided], chips=[L.chip('neutral', str(words.VOIDED))] if day.voided_at else ()),
    }, [L.link(row.again_url, words.WORK_OUT_AGAIN, 'repeat', labelled=True)] if row.again_url else (),
        voided=day.voided_at is not None)

CATCHING_UP = gettext_lazy('The temperature days are being caught up after a stop. Until then no medicine withdrawal counted in degree-days '
                    'frees any fish.')


def days_props(request, context):
    params, choices = context['params'], context['choices']
    columns = [L.column('day', _('Day')), L.column('place', _('Where')), L.column('mean', _('Mean'), numeric=True),
               L.column('counts', _('For the withdrawal')), L.column('measured', _('Measured')),
               L.column('made', _('How it was made'))]
    filters = [
        L.choice('unit', str(words.UNIT), params['unit'], [('', str(words.ALL_UNITS)), *choices['unit']]),
        L.choice('system', _('System'), params['system'], [('', _('All systems')), *choices['system']]),
        L.day('from', str(words.FROM), params['from']), L.day('to', str(words.TO), params['to']),
        L.check('voided', str(words.SHOW_VOIDED), params['voided']),
    ]
    notices = [L.notice('catching-up', 'warning', CATCHING_UP, items=context['catching_up'])] if context['catching_up'] else []
    foot = [L.foot(text, *([(context['history_url'], _('Water chemistry'))] if at == 0 else [])) for at, text in enumerate(context['closed'])]
    foot += [L.foot(line) for line in context['unshown']]
    if context['filtered']:
        empty = {'title': _('No temperature day matches these filters.'),
                 'text': _('The withdrawal is counted from the water samples, or from the species’ assumed temperature.'),
                 'link': {'href': context['clear_url'], 'label': str(words.CLEAR_FILTERS)}, 'add': None}
    else:
        empty = {'title': _('No temperature sensor’s day is closed yet.'),
                 'text': _('The withdrawal is counted from the water samples, or from the species’ assumed temperature.'),
                 'link': None, 'add': None}
    return L.page_props(request, label=context['title'], columns=columns, rows=[_row(row) for row in context['rows']],
                        filters=filters, notices=notices, foot=foot, lines=[context['count_line']], empty=empty, page=context['page'],
                        pager_query=context['pager_query'])
