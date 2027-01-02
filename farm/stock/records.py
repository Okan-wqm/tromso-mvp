"""Operations › Production units › Stock records: every stock operation there is, newest first (a unit's drawer lists its
last ones only, so an older one could be neither read nor voided: XCK-1). A read page, as Harvested and Feeding records
are: filters in the address, 50 rows a page, voided records on request, every line as a file (`?format=csv`, `excel`).

THE reading of an operation for a list (`with_related`, `entry`, `links`) is here; the drawer's history reads the same.
Read with view on the stock operations, sealed as the drawer: an operation is listed through the lines the person may
read, and one of a unit whose fish data is withheld from them offers no link. A record is put right as everywhere: void
it, and enter it again."""
from datetime import timezone
from itertools import chain
from urllib.parse import urlencode

from django.contrib.auth.decorators import permission_required
from django.db.models import Prefetch, Q
from django.urls import reverse
from django.utils.translation import gettext as _, gettext_lazy, ngettext

from core import csvfile, query, sealing
from core.crud import render_page
from core.dates import read_day
from core.ui import is_next

from ..handling import passed
from ..health import cases
from ..harvest import read as harvest_read
from ..models import Batch, EscapeRecord, OpeningBalance, Site, StockMovement, StockOperation, Supplier, Tank
from ..models.harvest import HarvestPurpose
from ..models.stock import MovementKind, OperationKind
from . import again, read, said, services
from .dates import earliest

PAGE_SIZE = 50
FILTERS = ('site', 'unit', 'batch', 'supplier', 'strain', 'kind', 'from', 'to', 'inside', 'voided')
FILES = ('csv', 'excel')
# The kinds as they are named wherever an operation is listed (StockOperation.kind_label): a stocking with an opening
# balance and a count adjustment with an escape record are kinds of their own.
KINDS = {**dict(OperationKind.choices), 'adjustment': gettext_lazy('Count correction'),
         'opening': gettext_lazy('Opening balance'), 'escape': gettext_lazy('Escape')}
OWN_RECORD = {'opening': (OperationKind.INPUT, OpeningBalance), 'escape': (OperationKind.ADJUSTMENT, EscapeRecord)}


# ---- an operation, read for a list -------------------------------------------------------------------------------------
def with_related(operations):
    """The operations (a queryset) with what a list says of each, their lines through the lines' sealed manager."""
    return (operations.select_related('created_by', 'deleted_by', 'harvest_record__facility', 'harvest_record__transport',
                                      'escape_record', 'delivery_record', 'opening_balance')
            .prefetch_related(Prefetch('movements', StockMovement.objects.select_related(
                'unit__production_department__site', 'batch__species', 'batch__supplier')), 'acknowledgements',
                'course_moves__treatment__medicine', 'course_moves__unit')
            .order_by('-date', '-created_at', '-pk'))


def of_lines(**where):
    """The operations with a line the person may read that fits `where`. Through the lines' sealed manager: an operation
    whose only such line is hidden (put there inside a trial's cell) is not listed."""
    return StockOperation.all_objects.filter(sealing.visible_exists(StockMovement, 'operation', **where))


def gone_past(operations):
    """{operation id: [sentence]}: the handling warnings the person went on past with each of `operations` (`with_related`),
    with the values they were shown (farm/handling/passed.py; XCK-7), read once for the list."""
    return passed.facts_by((row for operation in operations for row in operation.acknowledgements.all()), 'operation_id')


def entry(operation, unit=None, past=None, inside=None):
    """What a list says of an operation (farm/stock/said.py); `unit`: the one whose own history it is; `past`: the list's
    `gone_past`; `inside`: its withdrawal cases (farm.health.cases.of)."""
    lines = said.lines_of(operation)
    return {'operation': operation, 'lines': lines, 'said': [said.line_said(line, unit) for line in lines],
            'facts': said.facts(operation, lines), 'accepted': said.accepted(operation),
            'past': (past or {}).get(operation.pk, []), 'case': (inside or {}).get(operation.pk), 'recorded': said.recorded(operation)}


def links(user, operations, query, sealed=False, first=None):
    """{operation id: (its void's address, the address that enters it again)}, '' where there is none: the one is
    voided or its day may no longer be dated (`first(operation)`), the other for a voided one not entered again yet;
    neither without the right, nor on a unit whose data is withheld (`sealed`). `query`: what the dialogs go back with."""
    if sealed or not operations:
        return {}
    dated = [operation for operation in operations if operation.date >= first(operation)]
    entered = again.links(dated, query, user.has_perm(services.OPENING_PERM)) if user.has_perm(services.RECORD) else {}
    tail = f'?{urlencode(query)}' if query else ''
    can_void = user.has_perm(services.VOID)
    return {operation.pk: (reverse('farm:stock_void', args=[operation.pk]) + tail
                           if can_void and not operation.is_deleted else '', entered.get(operation.pk, ''))
            for operation in dated}


# ---- the page ----------------------------------------------------------------------------------------------------------
def _choices(params):
    """What the filters offer: the units, batches, sites, suppliers and strains of the lines the person may read, and the one
    chosen in `params` when it has no line (core.query.chosen)."""
    units = list(Tank.all_objects.filter(sealing.visible_exists(StockMovement, 'unit'))
                 .select_related('production_department__site').order_by('code'))
    batches = list(Batch.all_objects.filter(sealing.visible_exists(StockMovement, 'batch'))
                   .order_by('-input_date', '-code'))
    found = {'unit': units, 'batch': batches,
             'site': sorted({unit.production_department.site for unit in units} - {None}, key=lambda site: site.name),
             'supplier': Supplier.all_objects.filter(
                 pk__in={batch.supplier_id for batch in batches if batch.supplier_id}).order_by('name')}
    query.chosen(params, found, {'site': Site.all_objects, 'unit': Tank.all_objects, 'batch': Batch.all_objects,
                                 'supplier': Supplier.all_objects})
    return {'site': [(str(site.pk), site.name) for site in found['site']],
            'unit': [(str(unit.pk), f'{unit.code} · {unit.name}') for unit in found['unit']],
            'batch': [(str(batch.pk), f'{batch.code} · {batch.called}' if batch.called else batch.code) for batch in found['batch']],
            'supplier': [(str(supplier.pk), supplier.name) for supplier in found['supplier']],
            'strain': [(strain, strain) for strain in sorted({batch.strain for batch in batches if batch.strain})],
            'kind': [(kind, str(label)) for kind, label in KINDS.items()]}


def _of_kind(kind):
    if kind in OWN_RECORD:
        book, model = OWN_RECORD[kind]
        return Q(sealing.visible_exists(model, 'operation'), kind=book)
    found = Q(kind=kind)
    for book, model in OWN_RECORD.values():
        if kind == book:
            found &= ~Q(sealing.visible_exists(model, 'operation'))
    return found


SORTS = {'date': 'date', 'operation': 'kind'}


def _filtered(params, request):
    """The operations the filters choose, and the filters' choices. A value that names nothing is dropped."""
    choices = _choices(params)
    for key in ('strain', 'kind'):
        if params[key] not in dict(choices[key]):
            params[key] = ''
    lookups = {'site': 'unit__production_department__site', 'unit': 'unit', 'batch': 'batch', 'supplier': 'batch__supplier',
               'strain': 'batch__strain'}
    everything = of_lines() if params['voided'] == '1' else of_lines().filter(is_deleted=False)
    operations = of_lines(**{lookup: params[key] for key, lookup in lookups.items() if params[key]})
    if params['kind']:
        operations = operations.filter(_of_kind(params['kind']))
    params['inside'] = '1' if params['inside'] == '1' else ''
    if params['inside']:
        operations = operations.filter(pk__in=cases.found())
    if params['voided'] != '1':
        params['voided'] = ''
        operations = operations.filter(is_deleted=False)
    for key, lookup in (('from', 'date__gte'), ('to', 'date__lte')):
        day = read_day(params[key], request)
        params[key] = day or ''          # a date: the input shows it as the language writes it
        if day:
            operations = operations.filter(**{lookup: day})
    return operations, choices, everything


def _fish(operation, lines):
    """What the operation did to the fish of the unit it was recorded on (a stocking: of every unit it filled)."""
    if operation.kind != OperationKind.INPUT:
        lines = [line for line in lines if line.unit_id == lines[0].unit_id]
    return sum(line.count_delta for line in lines) or None


def _row(operation, past, inside):
    row = entry(operation, past=past, inside=inside)
    lines = row['lines']
    weights = {line.avg_weight_g for line in lines}
    batches = {line.batch_id: line.batch for line in lines}
    return {**row, 'unit': lines[0].unit,
            'batches': [(batch, said.origin(batch)) for batch in sorted(batches.values(), key=lambda batch: batch.code)],
            'fish': _fish(operation, lines),
            # one average for the row only when every line has the same: never a mean made up of several
            'average': next(iter(weights)) if len(weights) == 1 else None,
            'reasons': list(dict.fromkeys(str(line.reason_label()) for line in lines if line.reason)),
            # what the columns do not say: the lines of a record of several, else the kilos, the class and the book
            'more': [*(row['said'] if len(lines) > 1 else said.extras(lines[0])), *row['facts']],
            'voided_by': said.voided_by(operation)}


def rows_of(request, operations):
    """The page's rows, in the order given."""
    operations = [operation for operation in operations if operation.movements.all()]
    harvest_read.add_book(line for operation in operations for line in operation.movements.all())
    past, inside = gone_past(operations), cases.of(operation.pk for operation in operations)
    rows = [_row(operation, past, inside) for operation in operations]
    units = {row['operation'].pk: row['unit'] for row in rows}
    withheld = read.withheld({line.unit_id: line.unit for row in rows for line in row['lines']}.values())
    open_ones = [row['operation'] for row in rows if not {line.unit_id for line in row['lines']} & withheld]
    found = links(request.user, open_ones, {'next': request.get_full_path()},
                  first=lambda operation: earliest(units[operation.pk]))
    for row in rows:
        row['void_url'], row['again_url'] = found.get(row['operation'].pk, ('', ''))
        row['case_url'] = cases.url(request.user, row['case'], request.get_full_path())
    return rows


def tabs(current):
    """Production units and Stock records, the two pages of the fish: [(address, label, whether it is this one)]."""
    return [(reverse('farm:production_units'), _('Production'), current == 'units'),
            (reverse('farm:stock_records'), _('Stock records'), current == 'records')]


@permission_required(services.VIEW, raise_exception=True)
def stock_records(request):
    from .views import _context
    params = {key: request.GET.get(key, '').strip() for key in FILTERS}
    operations, choices, everything = _filtered(params, request)
    if request.GET.get('format') in FILES:
        return csvfile.answer(chain([COLUMNS], _file(operations, params)), 'stock-records', request.GET['format'] == 'excel', long=True)
    sorting = query.Sorting(request, SORTS)
    page = query.paged(sorting.applied(with_related(operations)), PAGE_SIZE, request.GET.get('page'))
    kept = {key: value for key, value in params.items() if value}
    url = reverse('farm:stock_records')
    context = {
        **_context(), 'title': _('Stock records'), 'params': params, 'choices': choices, 'tabs': tabs('records'),
        'rows': rows_of(request, page.object_list), 'page': page, 'pager_query': urlencode(kept | sorting.kept),
        'sorting': sorting, 'there_are': everything.count(),
        'count_line': ngettext('%(count)d record', '%(count)d records', page.paginator.count) % {
            'count': page.paginator.count},
        'filtered': bool(kept.keys() - {'voided'}), 'clear_url': url,
        'files': {form: f'{url}?{urlencode({**kept, "format": form})}' for form in FILES},
    }
    if is_next(request):
        from .records_next import records_props
        return render_page(request, 'crud/list_next.html', {**context, 'group': context['eyebrow'],
                                                            'props': records_props(request, context)})
    return render_page(request, 'farm/stock_records.html', context)


# ---- the file ------------------------------------------------------------------------------------------------------------
# A row per line of an operation; English column names, ISO dates, UTC moments, a decimal point.
COLUMNS = ('record', 'date', 'operation', 'line', 'site', 'unit', 'batch', 'species', 'supplier', 'supplier_batch_number',
           'strain', 'fish', 'average_g', 'weighed_kg', 'sample_fish', 'sample_kg', 'size_class', 'reason', 'to', 'notes',
           'accepted', 'recorded_by', 'recorded_at_utc', 'voided_by', 'voided_at_utc', 'void_reason', 'replaces', 'inside_a_withdrawal',
           'cull_method', 'cull_medicine', 'culled_by', 'escape_suspected', 'escape_cause')


# What a line of the file is read from, in one statement: a farm of ten years has 290,000 lines, and each of them read as
# the objects a page's row is made of took 2.7 ms (the ten-year speed work).
FILE_FIELDS = (
    'operation_id', 'operation__date', 'operation__kind', 'operation__opening_balance', 'operation__escape_record', 'kind',
    'unit__production_department__site__name', 'unit__code', 'batch__code', 'batch__species__common_name',
    'batch__supplier__name', 'batch__supplier_batch_ref', 'batch__strain', 'count_delta', 'avg_weight_g',
    'measured_weight_kg', 'sample_count', 'sample_weight_kg', 'size_class', 'reason',
    'operation__delivery_record__destination', 'operation__harvest_record__facility__name',
    'operation__harvest_record__purpose', 'operation__harvest_record__loss_reason', 'operation__notes', 'operation__created_by__username', 'operation__created_at',
    'operation__is_deleted', 'operation__deleted_by__username', 'operation__deleted_at', 'operation__void_reason', 'operation__replaces_id',
    'operation__cull_method', 'operation__cull_medicine__name', 'operation__culled_by', 'operation__escape_record__suspected',
    'operation__escape_record__cause',
    *(f'operation__{name}' for name in said.ACCEPTED))


def _moment(value):
    return value.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ') if value else ''


def _plain(value):
    return '' if value is None else value


def _file(operations, params):
    """The file's rows: every line the person may read of `operations`, in the page's order, the lines of one as entered.
    The days and the voided of `params` are said of the lines' operation too: the database then begins at those days, not at
    every line there is."""
    names, inside = csvfile.Name, cases.file_words()
    said_of = {'operation__date__gte': params['from'], 'operation__date__lte': params['to'],
               'operation__is_deleted': None if params['voided'] else False}
    lines = (StockMovement.objects.filter(operation__in=operations.order_by())
             .filter(**{lookup: value for lookup, value in said_of.items() if value not in ('', None)})
             .order_by('-operation__date', '-operation__created_at', '-operation__pk', 'pk'))
    for (operation, day, kind, opening, escape, line, site, unit, batch, species, supplier, supplier_batch, strain, fish,
         average, weighed, sample_fish, sample_kilos, size, reason, destination, facility, purpose, loss_reason, notes, recorder, recorded,
         voided, voider, voided_at, void_reason, replaces, method, medicine, killer, suspected, cause, *accepted) in lines.values_list(*FILE_FIELDS).iterator(chunk_size=csvfile.PART):
        # fish destroyed or sent to ensilage: said, with a facility and without one, never an empty cell (HRV-LATE-1)
        to = (destination if destination is not None else '' if purpose is None else facility if purpose == HarvestPurpose.FOOD
              else f'{facility or "no facility"} ({purpose})')
        # a suspected escape nobody has counted is no number, not 0 fish
        fish = '' if line == MovementKind.WEIGHING or line == MovementKind.ADJUSTMENT and not fish else fish
        yield (str(operation), day.isoformat(), 'opening' if opening else 'escape' if escape else kind, line,
               names(site or ''), names(unit), names(batch), names(species), names(supplier or ''), names(supplier_batch),
               names(strain), fish, _plain(average), _plain(weighed),
               _plain(sample_fish), _plain(sample_kilos), names(size), reason or loss_reason or '', names(to), names(notes),
               ' '.join(name for name, ticked in zip(said.ACCEPTED, accepted) if ticked), names(recorder or 'system'),
               _moment(recorded), names(voider or 'system') if voided else '', _moment(voided_at) if voided else '',
               names(void_reason), str(replaces or ''), names(inside.get(operation, '')), method or ('not recorded' if kind == OperationKind.CULL else ''), names(medicine or ''), names(killer),
               '' if suspected is None else 'yes' if suspected else 'no', names(cause or ''))
