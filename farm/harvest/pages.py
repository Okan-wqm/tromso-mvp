"""Operations › Harvest › Harvests in the new look (behind `?ui=next`, core.ui.is_next): the harvests on the shared list
page (island `list-page`, core/listprops.py), read by farm.harvest.views.harvests exactly as for the classic page (the
same rows, the same page, the same filters) and worded with templates/farm/harvests.html's and _harvest_totals.html's
msgids, so core.pagesays holds the new page to the old one.

The classic page draws its totals per batch and per site under the table; the design draws them as two more views of the
page, "Per batch" and "Per site" (`?view=batch|site`, the filters kept), each a table of the same totals
(farm.harvest.read.totals over the same live rows). The classic page reads no `view`, so it is unchanged. The strip of the
Harvest group's pages (Harvested, Harvest plan, Production plans) stays the server's (farm/_harvest_tabs.html above
the island)."""
from urllib.parse import urlencode

from django.utils import formats
from django.utils.translation import gettext as _, gettext_lazy

from core import listprops as L
from core.people import recorder
from core.templatetags.dates import company_clock

from .. import words
from ..models.harvest import HarvestPurpose
from ..templatetags.harvest import signed_kilos, signed_percent
from ..templatetags.stock import fish, grams, kilos, signed, tonnes

DASH = '–'
VIEWS = ('', 'batch', 'site')
ROUND_SAID = gettext_lazy(
    'The live weight as weighed at the harvest, before bleeding and gutting')
BOOK_SAID = gettext_lazy(
    'What the stock book took out for these fish, at their batch’s average weight in the unit. The last fish of a unit take out '
    'what is left.')


def _views(request, view):
    """Harvests, Per batch, Per site: each keeping the filters the address holds."""
    kept = {key: value for key, value in request.GET.items() if key not in ('view', 'page')}

    def href(name):
        query = urlencode({**kept, **({'view': name} if name else {})})
        return f'?{query}' if query else request.path
    return L.tabs(str(words.HARVEST), [(href(''), str(words.HARVESTS), None, view == ''),
                                 (href('batch'), str(words.PER_BATCH), None, view == 'batch'),
                                 (href('site'), str(words.PER_SITE), None, view == 'site')])


def _harvest_row(row):
    harvest = row['harvest']
    operation, book, record = harvest.operation, harvest.book, harvest.record
    unit = harvest.unit
    notes = []
    if harvest.plan:
        notes.append(_('Planned for %(date)s') % {'date': formats.date_format(harvest.plan.date, 'DATE_FORMAT')})
    chips = []
    if harvest.case:
        chips.append(L.chip(*harvest.case.chip))
        notes += harvest.case.said
    if harvest.acknowledged:
        chips.append(L.chip('critical', str(words.HANDLING_WARNING_ACKNOWLEDGED)))
        notes += harvest.past
    if operation.listed_disease_ack:                    # LAW-3
        chips.append(L.chip('critical', str(words.MOVED_LISTED_DISEASE)))
        notes.append(_('Mattilsynet’s permission: %(permission)s') % {'permission': operation.mattilsynet_permission}
                     if operation.mattilsynet_permission else str(words.NO_PERMISSION_GIVEN))
    if operation.infection_ack:
        chips.append(L.chip('critical', str(words.MOVED_INFECTIOUS)))
    if operation.is_deleted:
        notes.append(_('voided by %(name)s: %(reason)s') % {
            'reason': operation.void_reason,
            'name': recorder(operation.deleted_by)})
    transport = record.transport.name if record and record.transport else DASH
    actions = [L.link(row['void_url'], str(words.VOID), 'x', danger=True, labelled=True)] if row['void_url'] else []
    if row['again_url']:
        actions.append(L.link(row['again_url'], _('Enter again'), 'repeat', labelled=True))
    if row['case_url']:
        actions.insert(0, L.link(row['case_url'], str(words.WHAT_WAS_DONE), 'alert', labelled=True))
    return L.row(operation.pk, {
        'date': L.cell(formats.date_format(operation.date, 'DATE_FORMAT'), sub=[L.named(
            str(words.RECORDED_BY), recorder(operation.created_by),
            formats.date_format(company_clock(operation.created_at), 'DATETIME_FORMAT'))], keep=0,
                       chips=[L.chip('neutral', str(words.VOIDED))] if operation.is_deleted else ()),
        'unit': L.cell(unit.code, strong=True, sub=[unit.production_department.name + (
            f' · {harvest.site.name}' if harvest.site else '')]),
        'batch': L.cell(harvest.batch.code, sub=[harvest.batch.species.shown_name]),
        'fish': L.cell(fish(harvest.fish)),
        'round': L.cell(kilos(harvest.weighed_kg), sub=[L.named(str(words.AVG_WEIGHT), grams(harvest.avg_weight_g))]),
        'book': L.cell(kilos(book.kg if book else None)),
        'difference': L.cell(signed_kilos(book.difference_kg), sub=[signed_percent(book.difference_pct)])
        if book else L.cell(DASH),
        'loss': L.cell(_('%(fish)s fish') % {'fish': signed(harvest.loss.count_delta)},
                       sub=[kilos(harvest.loss_book.kg)]) if harvest.loss else L.cell(DASH),
        # a harvest not for food (destroyed, ensilage: 11-G4) says so beside its facility, or that it went to none, and why
        'facility': L.cell(record.facility.name if record.facility else str(words.NO_FACILITY), sub=[
            *([record.facility.approval_number] if record.facility else []), *(
            [str(record.get_loss_reason_display())] if record.purpose != HarvestPurpose.FOOD else []),
            L.named(str(words.TRANSPORT), transport, record.vessel)], keep=1,
            chips=[L.chip('neutral', record.get_purpose_display())] if record.purpose != HarvestPurpose.FOOD else ())
        if record else L.cell(DASH),
        'notes': L.cell(operation.notes or None, sub=notes, chips=chips, cut=True),
    }, actions, voided=operation.is_deleted)


def _total_row(total):
    return L.row(f'total-{total.label}' + ('' if total.for_food else '-not-food'), {
        'label': L.cell(total.label, strong=True, sub=() if total.for_food else [str(words.NOT_FOR_FOOD)]),
        'harvests': L.cell(total.harvests), 'fish': L.cell(fish(total.fish)),
        'round': L.cell(kilos(total.weighed_kg)), 'average': L.cell(grams(total.avg_weight_g)),
        'book': L.cell(kilos(total.book_kg)),
        'difference': L.cell(signed_kilos(total.difference_kg), sub=[signed_percent(total.difference_pct)]),
    })


def harvests_props(request, context):
    """The props of Harvested from the view's `context` (the classic page's): the harvests, or (`?view=`) the totals per
    batch or per site of the same live rows."""
    params, choices = context['params'], context['choices']
    view = request.GET.get('view', '')
    view = view if view in VIEWS else ''
    grand = context['grand']
    said = context['count_line'] + (' · ' + _('%(weighed)s round weight, %(book)s in the book') % {
        'weighed': tonnes(grand.weighed_kg), 'book': tonnes(grand.book_kg)} if grand else '')
    if context['grand_not_food']:
        said += ' · ' + _('%(weighed)s not for food') % {'weighed': tonnes(context['grand_not_food'].weighed_kg)}
    said += ' · ' + context['period']
    totals = [L.column('harvests', str(words.HARVESTS), numeric=True), L.column('fish', str(words.FISH), numeric=True),
              L.column('round', str(words.ROUND_WEIGHT), numeric=True, help=ROUND_SAID), L.column('average', str(words.AVG_WEIGHT), numeric=True),
              L.column('book', str(words.BOOK), numeric=True, help=BOOK_SAID), L.column('difference', str(words.DIFFERENCE), numeric=True)]
    if view:
        caption = str(words.PER_BATCH) if view == 'batch' else str(words.PER_SITE)
        columns = [L.column('label', caption), *totals]
        rows = [_total_row(total) for total in context['by_batch' if view == 'batch' else 'by_site']]
        page = None
    else:
        columns = [L.column('date', str(words.DATE)), L.column('unit', str(words.UNIT)), L.column('batch', str(words.BATCH)),
                   L.column('fish', str(words.FISH), numeric=True), L.column('round', str(words.ROUND_WEIGHT), numeric=True, help=ROUND_SAID),
                   L.column('book', str(words.BOOK), numeric=True, help=BOOK_SAID), L.column('difference', str(words.DIFFERENCE), numeric=True),
                   L.column('loss', str(words.UNACCOUNTED_LOSS), numeric=True),
                   L.column('facility', str(words.SLAUGHTER_FACILITY)), L.column('notes', str(words.NOTES), folded=True)]
        rows = [_harvest_row(row) for row in context['rows']]
        page = context['page']
    filters = [
        L.choice('site', str(words.SITE), params['site'], [('', str(words.ALL_SITES)), *((s.pk, s.name) for s in choices['site'])]),
        L.choice('department', str(words.PRODUCTION_DEPARTMENT), params['department'],
                 [('', str(words.ALL_PRODUCTION_DEPARTMENTS)), *((d.pk, d.name) for d in choices['department'])]),
        L.choice('unit', str(words.UNIT), params['unit'],
                 [('', str(words.ALL_UNITS)), *((u.pk, f'{u.code} · {u.name}') for u in choices['unit'])]),
        L.choice('batch', str(words.BATCH), params['batch'], [('', str(words.ALL_BATCHES)), *(
            (b.pk, b.code + (f' · {b.name}' if b.name else '')) for b in choices['batch'])]),
        L.choice('species', str(words.SPECIES_SINGULAR), params['species'],
                 [('', str(words.ALL_SPECIES)), *((s.pk, s.shown_name) for s in choices['species'])]),
        L.choice('facility', str(words.SLAUGHTER_FACILITY), params['facility'],
                 [('', str(words.ALL_SLAUGHTER_FACILITIES)), *((f.pk, f.name) for f in choices['facility'])]),
        L.choice('food', _('Where the fish go'), params['food'], [('', _('For food or not')), *choices['food']]),
        L.day('from', str(words.FROM), params['from']), L.day('to', str(words.TO), params['to']),
        L.check('all', str(words.ALL_YEARS), params['all']),
        L.check('voided', str(words.SHOW_VOIDED), params['voided']),
    ]
    if context['all_years_url']:
        empty = {'title': str(words.NO_HARVEST_IN_TWELVE_MONTHS), 'text': None,
                 'link': {'href': context['all_years_url'], 'label': str(words.SHOW_ALL_YEARS)}, 'add': None}
    elif context['filtered']:
        empty = {'title': str(words.NO_HARVEST_MATCHES_THESE_FILTERS), 'text': None,
                 'link': {'href': context['clear_url'], 'label': str(words.CLEAR_FILTERS)}, 'add': None}
    else:
        empty = {'title': str(words.NO_HARVEST_RECORDED_YET), 'text': str(words.A_HARVEST_IS_RECORDED_FROM_ITS_UNIT), 'link': None, 'add': None}
    return L.page_props(request, label=context['title'], tabs=_views(request, view), columns=columns, rows=rows,
                        filters=filters, keep=[('view', view)] if view else (), lines=[said], empty=empty, page=page,
                        sorting=None if view else context['sorting'],
                        count=None if view else (page.paginator.count, context['there_are']), pager_query=context['pager_query'])
