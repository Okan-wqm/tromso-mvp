"""Operations › Health › Warnings gone past in the new look (`?ui=next`): the rows of farm/handling/gone_past.py on the shared
list page (island `list-page`, core/listprops.py), in the words of templates/farm/warnings_gone_past.html."""
from django.utils import formats
from django.utils.translation import gettext as _

from core import listprops as L
from core.templatetags.dates import company_clock

from .. import words


def _row(row):
    return L.row(f'{type(row.ack).__name__}-{row.ack.pk}', {
        'at': L.cell(formats.date_format(company_clock(row.at), 'DATETIME_FORMAT')),
        'by': L.cell(row.by),
        'warning': L.cell(chip=L.chip('critical', str(row.kind))),
        'said': L.cell(row.said, cut=False),
        'batches': L.cell(', '.join(row.batches) or None),
        'record': L.cell(row.record, href=row.record_url or None,
                         chips=[L.chip('neutral', str(words.VOIDED))] if row.voided else ()),
    })


def warnings_props(request, context):
    params, choices = context['params'], context['choices']
    columns = [L.column('at', _('When')), L.column('by', _('Who')), L.column('warning', _('Warning')),
               L.column('said', _('What they went on past')), L.column('batches', str(words.BATCH)),
               L.column('record', _('Given for'))]
    filters = [
        L.choice('batch', str(words.BATCH), params['batch'], [('', str(words.ALL_BATCHES)), *choices['batch']]),
        L.choice('kind', _('Warning'), params['kind'], [('', _('All warnings')), *choices['kind']]),
        L.day('from', str(words.FROM), params['from']), L.day('to', str(words.TO), params['to']),
    ]
    notices = [L.notice('elsewhere', 'neutral', _(
        'Fasts too short and medicine withdrawals. What else was accepted with a stock operation (more fish than allowed, '
        'sizes, water, fallow, a listed disease) is on Stock records.'),
        link=(context['records_url'], _('Stock records')) if context['records_url'] else None)]
    if context['rows']:
        notices.append(L.notice('file', 'neutral', _('Every warning chosen is in the file.'),
                                link=(context['files']['csv'], _('Download the warnings (CSV)')),
                                more=[(context['files']['excel'], str(words.FOR_EXCEL))]))
    if context['filtered']:
        empty = {'title': _('No warning matches these filters.'), 'text': None,
                 'link': {'href': context['clear_url'], 'label': str(words.CLEAR_FILTERS)}, 'add': None}
    else:
        empty = {'title': _('No warning gone past yet.'),
                 'text': _('A person who goes on despite a fast too short or a medicine withdrawal leaves a line here.'),
                 'link': None, 'add': None}
    return L.page_props(request, label=context['title'], columns=columns, rows=[_row(row) for row in context['rows']],
                        filters=filters, notices=notices, lines=[context['count_line']], empty=empty, page=context['page'],
                        pager_query=context['pager_query'])
