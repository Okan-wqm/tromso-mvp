"""Operations › Production units › Stock records in the new look (`?ui=next`): the rows of farm/stock/records.py on the
shared list page (island `list-page`, core/listprops.py), in the words of templates/farm/stock_records.html."""
from django.utils import formats
from django.utils.translation import gettext as _

from core import listprops as L
from core.people import recorder
from core.templatetags.dates import site_clock

from .. import words
from ..templatetags.stock import grams, signed

DASH = '–'


def _row(row):
    operation, unit = row['operation'], row['unit']
    site = unit.production_department.site
    actions = [L.link(row['void_url'], str(words.VOID), 'x', danger=True, labelled=True)] if row['void_url'] else []
    if row['again_url']:
        actions.append(L.link(row['again_url'], _('Enter again'), 'repeat', labelled=True))
    case = row['case']
    if row['case_url']:
        actions.insert(0, L.link(row['case_url'], str(words.WHAT_WAS_DONE), 'alert', labelled=True))
    batches = row['batches']
    return L.row(operation.pk, {
        'date': L.cell(formats.date_format(operation.date, 'DATE_FORMAT'),
                       chips=[L.chip('neutral', str(words.VOIDED))] if operation.is_deleted else ()),
        'unit': L.cell(unit.code, strong=True, sub=[unit.production_department.name + (f' · {site.name}' if site else '')]),
        'batch': L.cell(', '.join(batch.code for batch, _origin in batches),
                        sub=[text for batch, origin in batches for text in (batch.species.shown_name, origin)]),
        'operation': L.cell(operation.kind_label(), strong=True, sub=[*(case.said if case else []), *row['more'], *row['past']],
                            chips=[*([L.chip(*case.chip)] if case else []), *(L.chip('critical', said) for said in row['accepted'])]),
        'fish': L.cell(signed(row['fish'])), 'average': L.cell(grams(row['average'])),
        'reason': L.cell(', '.join(row['reasons']) or DASH),
        'by': L.cell(recorder(operation.created_by),
                     sub=[formats.date_format(site_clock(operation.created_at, site), 'DATETIME_FORMAT')]),
        'notes': L.cell(operation.notes or None, sub=[row['voided_by']], cut=True),
    }, actions, voided=operation.is_deleted)


def records_props(request, context):
    params, choices = context['params'], context['choices']
    columns = [L.column('date', str(words.DATE)), L.column('unit', str(words.UNIT)), L.column('batch', str(words.BATCH)),
               L.column('operation', _('Operation')), L.column('fish', str(words.FISH), numeric=True),
               L.column('average', str(words.AVG_WEIGHT), numeric=True), L.column('reason', _('Reason')),
               L.column('by', str(words.RECORDED_BY)), L.column('notes', str(words.NOTES))]
    filters = [
        *(L.choice(name, str(label), params[name], [('', str(every)), *choices[name]]) for name, label, every in (
            ('site', words.SITE, words.ALL_SITES), ('unit', words.UNIT, words.ALL_UNITS),
            ('batch', words.BATCH, words.ALL_BATCHES), ('kind', _('Operation'), _('All operations')),
            ('supplier', _('Supplier'), _('All suppliers')), ('strain', _('Strain'), _('All strains')))),
        L.day('from', str(words.FROM), params['from']), L.day('to', str(words.TO), params['to']),
        L.check('inside', str(words.INSIDE_A_WITHDRAWAL), params['inside']),
        L.check('voided', str(words.SHOW_VOIDED), params['voided']),
    ]
    if context['filtered']:
        empty = {'title': _('No stock record matches these filters.'), 'text': None,
                 'link': {'href': context['clear_url'], 'label': str(words.CLEAR_FILTERS)}, 'add': None}
    else:
        empty = {'title': _('No stock record yet.'), 'text': _('Fish are recorded from their unit on Production units.'),
                 'link': None, 'add': None}
    foot = [L.foot(_('Every line of these records is in the file:'), (context['files']['csv'], _('Download the records (CSV)')),
                   (context['files']['excel'], words.FOR_EXCEL))] if context['rows'] else ()
    return L.page_props(request, label=context['title'], columns=columns, rows=[_row(row) for row in context['rows']],
                        tabs=L.tabs(_('Fish'), [(href, label, None, current) for href, label, current in context['tabs']]),
                        filters=filters, foot=foot, sorting=context['sorting'],
                        count=(context['page'].paginator.count, context['there_are'], context['count_line']), empty=empty, page=context['page'],
                        pager_query=context['pager_query'])
