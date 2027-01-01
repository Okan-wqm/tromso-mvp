"""Operations › Health › Warnings gone past (the cross check's XCK-7): every warning of a fast too short or of a medicine
withdrawal a person went on past, newest first, with the values they were shown: what an inspector or a buyer asks why fish
were moved, harvested or treated in spite of. Two tables together, both evidence: the handling's (HandlingAcknowledgement:
a harvest, a move, a grading, a treatment) and the withdrawal guard's (WithdrawalAcknowledgement: a write that brought a
harvest inside a withdrawal, let fish go earlier or held them again). Filters in the address, 50 rows a page, every row
chosen as a file. Nothing here is edited or deleted: a voided record leaves its warnings, and the row says it is voided.

Read with Treatments: Read, through the two tables' seals; the record a warning was given for is named and linked for whoever
may read it, else it is said to be in confidential work. The words are farm.handling.passed's, one source for every page.
What else was accepted with a stock operation (more fish than allowed, sizes, the water's type, a fallow, a listed disease)
stands on Stock records with the operation."""
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from urllib.parse import urlencode

from django.contrib.auth.decorators import permission_required
from django.db.models import CharField, Prefetch, Q, Value
from django.db.models.functions import Coalesce
from django.urls import reverse
from django.utils.translation import gettext as _, ngettext

from core import csvfile, logwords, navigation
from core.crud import render_page
from core.dates import company_zone, read_day
from core.query import paged
from core.ui import is_next
from core.text import capfirst
from core.people import recorder

from ..feeding import read as feeding_read
from ..health import read as health_read, services
from ..models import HandlingAcknowledgement, Medicine, Tank, WithdrawalAcknowledgement
from ..models.handling import AcknowledgedWarning, WithdrawalWarning
from ..stock import read as stock_read
from ..stock.dates import shown_date
from ..water import read as water_read
from . import passed

PAGE_SIZE = 50
FILTERS = ('batch', 'kind', 'from', 'to')
FILES = ('csv', 'excel')
KINDS = {**dict(AcknowledgedWarning.choices), **dict(WithdrawalWarning.choices)}


@dataclass
class Row:
    """One warning gone past, as both looks and the file say it."""
    ack: object
    at: datetime
    by: str
    said: str                 # what they went on past, with the values shown then (farm.handling.passed)
    record: str               # the record it was given for, as whoever is looking may read it
    record_url: str = ''
    batches: tuple = ()       # the codes of the batches it was about
    voided: bool = False
    source: str = ''          # the key of the course or feeding that held the fish, when the person may read it
    unread: bool = False      # the fast counted from a feeding they may not read: neither its moment nor the hours fasted

    @property
    def kind(self):
        return self.ack.get_warning_display()


# ---- the two tables, read together -------------------------------------------------------------------------------------
def _handling():
    return HandlingAcknowledgement.objects.annotate(at=Coalesce('operation__created_at', 'treatment__created_at'))


def _treated(treatment_ids):
    """{treatment id: the ids of the batches in its units on its first day}: the fish its fast was asked about (the handling
    check's day)."""
    if not treatment_ids:
        return {}
    given = [(treatment.pk, treatment.start_date, [unit.pk for unit in treatment.units.all()])
             for treatment in health_read.named(treatment_ids).values()]
    present = stock_read.Presence.of_units({unit for _pk, _day, units in given for unit in units},
                                           since=min((day for _pk, day, _units in given), default=None))
    return {pk: {batch for unit in units for batch in present.batches_during(unit, day)} for pk, day, units in given}


def _of_batch(batch, among):
    """The handling warnings about a batch: a withdrawal's names it, a fast's is its record's: the operation's lines, or the
    fish the treatment was given to."""
    treatments = _treated(set(among.filter(batch=None, treatment__isnull=False).values_list('treatment_id', flat=True)))
    return Q(batch=batch) | Q(batch=None) & (
        Q(operation__in=stock_read.operations_of(batch))
        | Q(treatment_id__in=[pk for pk, batches in treatments.items() if batch.pk in batches]))


def _filtered(params, request):
    """(the handling warnings, the withdrawal's changes) the filters choose, and the filters' choices. A value that names
    nothing there is dropped (a stale link shows everything)."""
    handling, changes = _handling(), health_read.guard_warnings()
    batches = stock_read.every_batch()
    choices = {'batch': [(str(batch.pk), f'{batch.code} · {batch.called}' if batch.called else batch.code) for batch in batches],
               'kind': [(kind, str(label)) for kind, label in KINDS.items()]}
    for key, offered in choices.items():
        if params[key] not in {value for value, _label in offered}:
            params[key] = ''
    if params['kind']:
        handling, changes = handling.filter(warning=params['kind']), changes.filter(warning=params['kind'])
    for key, lookup, after in (('from', 'gte', 0), ('to', 'lt', 1)):
        day = read_day(params[key], request)
        params[key] = day or ''          # a date: the input shows it as the language writes it
        if day:                          # the days of the company's clock, as the page shows the moment
            moment = datetime.combine(day + timedelta(days=after), time.min, company_zone())
            handling, changes = handling.filter(**{f'at__{lookup}': moment}), changes.filter(
                **{f'created_at__{lookup}': moment})
    if params['batch']:
        batch = next(each for each in batches if str(each.pk) == params['batch'])
        handling, changes = handling.filter(_of_batch(batch, handling)), changes.filter(batch=batch)
    return handling, changes, choices


def _together(handling, changes):
    """The two as one list of (moment, table, id), newest first."""
    def of(rows, moment, table):
        return rows.order_by().annotate(table=Value(table, output_field=CharField())).values_list(moment, 'table', 'pk')
    return of(handling, 'at', 'handling').union(of(changes, 'created_at', 'change'), all=True).order_by('-at', '-table', '-pk')


# ---- the record a warning was given for ----------------------------------------------------------------------------------
def _days_url(name, first, last, **query):
    return f"{reverse(name)}?{urlencode({**query, 'from': first.isoformat(), 'to': last.isoformat(), 'voided': '1'})}"


def _operation(operation):
    lines = sorted(operation.movements.all(), key=lambda line: line.pk)
    unit = lines[0].unit if lines else None
    return (f'{operation.kind_label()} · {shown_date(operation.date)}' + (f' · {unit.code}' if unit else ''),
            _days_url('farm:stock_records', operation.date, operation.date, **({'unit': unit.pk} if unit else {})))


def _treatment(treatment):
    units = list(treatment.units.all())
    return (' · '.join(filter(None, [treatment.what, shown_date(treatment.start_date), ', '.join(u.code for u in units)])),
            _days_url('farm:treatments', treatment.start_date, treatment.end_date, **({'unit': units[0].pk} if units else {})))


def _feeding(record):
    return (f'{record.feed.name} · {shown_date(record.date)} · {record.unit.code}',
            _days_url('farm:feeding_records', record.date, record.date, unit=record.unit_id))


def _sample(sample):
    day = shown_date(sample.measured_at.astimezone(company_zone()).date())
    return f'{_("Water sample")} · {day} · {sample.point}', f'{reverse("farm:water")}?point={sample.point_id}'


def _medicine(medicine):
    return medicine.name, f'{reverse("farm:medicine_list")}?{urlencode({"q": medicine.name})}'


def _medicines(pks):
    return {str(each.pk): each for each in Medicine.all_objects.filter(pk__in=list(pks))}


@dataclass(frozen=True)
class Kind:
    """A kind of record a warning was given for."""
    read: object              # its area's reader: {str(id): the record}, as whoever is looking may read them
    said: object              # the record's words and address
    perm: str                 # the right its page asks for
    sealed: bool = True       # one of confidential work is hidden: what is not read is said to be that


# {how the log names a kind of record (audit.entity_type_of, as the guard stores it): the Kind}
RECORDS = {
    'stock operation': Kind(stock_read.operations_named, _operation, 'farm.view_stockoperation'),
    'treatment': Kind(health_read.named, _treatment, 'farm.view_treatment'),
    'feeding record': Kind(feeding_read.named, _feeding, 'farm.view_feedingrecord'),
    'water sample': Kind(water_read.samples_named, _sample, 'farm.view_watermeasurement'),
    'medicine': Kind(_medicines, _medicine, 'farm.view_medicine', sealed=False),
}


def _records_of(changes):
    """{(the kind of record, its id): the record} of the writes the guard asked about, as whoever is looking may read them:
    one query a kind."""
    found = {}
    for name, kind in RECORDS.items():
        ids = {row.record_id for row in changes if row.record_type == name}
        if ids:
            found.update({(name, pk): record for pk, record in kind.read(ids).items()})
    return found


def _named(name, record, user):
    words, url = RECORDS[name].said(record)
    return words, url if user.has_perm(RECORDS[name].perm) else ''


def _change_record(row, records, user):
    """The record a write changed: its own words and address when the person may read it; the name stored with the warning
    (its words said as the log says them) for a kind that holds no work of a cell; else that it is confidential."""
    record = records.get((row.record_type, row.record_id))
    if record is not None:
        return *_named(row.record_type, record, user), getattr(record, 'is_deleted', False)
    if row.record_type in RECORDS and RECORDS[row.record_type].sealed:
        return _('A record in confidential work that is not shared with you'), '', False
    return f'{capfirst(_(row.record_type))} · {logwords.name(row.record_type, row.record_label)}', '', False


# ---- the rows ------------------------------------------------------------------------------------------------------------
def rows_of(keys, user):
    """The `Row` of each (moment, table, id), in their order: a page or a part of the file."""
    keys = list(keys)
    handling = {row.pk: row for row in HandlingAcknowledgement.objects.filter(
        pk__in=[pk for _at, table, pk in keys if table == 'handling']).select_related(
            'operation__created_by', 'treatment__created_by', 'treatment__medicine').prefetch_related(
                stock_read.lines_with_units('operation__movements'),
                Prefetch('treatment__units', Tank.all_objects.select_related('production_department__site')))}
    changes = {row.pk: row for row in health_read.guard_warnings().filter(
        pk__in=[pk for _at, table, pk in keys if table == 'change']).select_related('created_by', 'harvest')}
    acks = [(handling if table == 'handling' else changes)[pk] for _at, table, pk in keys]
    records = _records_of(changes.values())
    reached = _treated({row.treatment_id for row in handling.values() if row.treatment_id and row.batch_id is None})
    about = ({row.batch_id for row in acks if row.batch_id} | {pk for found in reached.values() for pk in found}
             | {line.batch_id for row in handling.values() if row.operation_id for line in row.operation.movements.all()})
    codes = {pk: batch.code for pk, batch in stock_read.batches_of(about).items()}
    rows = []
    for (at, table, _pk), ack, (said, source, unread) in zip(keys, acks, passed.told(acks)):
        about = [ack.batch_id] if ack.batch_id else []
        if table == 'change':
            by, (record, url, voided) = ack.created_by, _change_record(ack, records, user)
        else:
            given = ack.operation or ack.treatment
            by, voided = given.created_by, given.is_deleted
            record, url = _named('stock operation' if ack.operation_id else 'treatment', given, user)
            about = about or (sorted({line.batch_id for line in ack.operation.movements.all()}, key=str)
                              if ack.operation_id else reached.get(ack.treatment_id, ()))
        rows.append(Row(ack, at, recorder(by), said, record, url,
                        tuple(sorted(codes[pk] for pk in about if pk in codes)), voided, source, unread))
    return rows


@permission_required(services.TREATMENTS['view'], raise_exception=True)
def warnings_gone_past(request):
    params = {key: request.GET.get(key, '').strip() for key in FILTERS}
    handling, changes, choices = _filtered(params, request)
    keys = _together(handling, changes)
    if request.GET.get('format') in FILES:
        return csvfile.answer([COLUMNS, *_file(keys, request.user)], 'warnings-gone-past', request.GET['format'] == 'excel')
    page = paged(keys, PAGE_SIZE, request.GET.get('page'))
    kept = {key: value for key, value in params.items() if value}
    url = reverse('farm:warnings_gone_past')
    place = navigation.place(services.TREATMENTS['view'])
    context = {
        'title': _('Warnings gone past'), 'eyebrow': f'{place.section.label} · {place.group.label}',
        'params': params, 'choices': choices, 'rows': rows_of(page.object_list, request.user), 'page': page,
        'pager_query': urlencode(kept), 'filtered': bool(kept), 'clear_url': url,
        'count_line': ngettext('%(count)d warning', '%(count)d warnings', page.paginator.count) % {
            'count': page.paginator.count},
        'records_url': reverse('farm:stock_records') if request.user.has_perm('farm.view_stockoperation') else '',
        'files': {form: f'{url}?{urlencode({**kept, "format": form})}' for form in FILES},
    }
    if is_next(request):
        from .gone_past_next import warnings_props
        return render_page(request, 'crud/list_next.html', {**context, 'group': context['eyebrow'],
                                                            'props': warnings_props(request, context)})
    return render_page(request, 'farm/warnings_gone_past.html', context)


# ---- the file ------------------------------------------------------------------------------------------------------------
# English column names, ISO dates, UTC moments, a decimal point. `shown`: the words stored when the person went on (in
# English, naming nothing of a confidential cell). Of a last feeding in a cell whoever asks may not read, its moment and what
# was fasted since stand empty, as the page's sentence leaves them out (FED-LATE-2); what the rule asked for stays.
COLUMNS = ('gone_past_at_utc', 'by', 'warning', 'batches', 'withdrawal_until', 'withdrawal_estimated', 'withdrawal_of', 'shown',
           'last_fed_at_utc', 'fasted_hours', 'required_hours', 'fasted_degree_days', 'required_degree_days', 'record',
           'record_voided')


def _moment(value):
    return value.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ') if value else ''


def _file(keys, user):
    names, keys = csvfile.Name, list(keys)
    for start in range(0, len(keys), 500):
        for row in rows_of(keys[start:start + 500], user):
            ack, change = row.ack, isinstance(row.ack, WithdrawalAcknowledgement)
            withdrawal = change or ack.warning == AcknowledgedWarning.WITHDRAWAL
            until = ack.until if change else ack.withdrawal_until
            fast = [''] * 5 if withdrawal else [
                '' if value is None else value for value in (
                    None if row.unread else _moment(ack.last_fed_at), None if row.unread else ack.fasted_hours, ack.required_hours,
                    None if row.unread else ack.fasted_degree_days, ack.required_degree_days)]
            yield (_moment(row.at), names(row.by), ack.warning, names(' '.join(row.batches)),
                   (until.isoformat() if until else 'unknown') if withdrawal else '',
                   ('yes' if (ack.approximate if change else ack.withdrawal_approximate) else 'no') if withdrawal else '',
                   row.source, names(ack.reason if change else ack.withdrawal_reason), *fast, names(row.record),
                   'yes' if row.voided else 'no')
