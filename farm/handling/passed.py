"""What a person went on past, said again from the rows that keep it (the cross check's XCK-7): THE words of a
HandlingAcknowledgement (a fast too short, a medicine withdrawal in force, fish combined with held fish) and of a
WithdrawalAcknowledgement (what a write did to a withdrawal), from the figures stored when they went on, never worked out
again. Read by everything that lists the record they were given for (a unit's drawer, Stock records, Harvested, Treatments)
and by Operations › Health › Warnings gone past (farm/handling/gone_past.py). Never edited: evidence is only read.

The words are said for whoever is looking: a feeding, a course or a batch of confidential work they may not read is not
named. A page asks once for all its rows (`facts`): a query for the batches, the feedings and the courses, whatever the
number of rows."""
from django.utils import formats
from django.utils.translation import gettext as _

from core.text import lower
from farm.feeding import read as feeding_read
from farm.health import read as health_read
from farm.health.withdrawal import WITHHELD
from farm.models.handling import AcknowledgedWarning, WithdrawalAcknowledgement, WithdrawalWarning
from farm.models.withdrawal_case import WithdrawalCase
from farm.stock import read as stock_read

from . import check
from .withdrawal import harvest_from, leave_from


# The rows that say what became of a withdrawal: gone past by a person, or found (farm/health/cases.py).
CHANGED = (WithdrawalAcknowledgement, WithdrawalCase)


def _key(source):
    """(`treatment` or `feeding`, its id) of a stored withdrawal source ("treatment:<id>"); ('', '') of none."""
    name, _colon, pk = source.partition(':')
    return name, pk


class _Named:
    """The records some rows name, as whoever is looking may read them: one query a kind."""

    def __init__(self, rows):
        sources = [_key(source_of(row)) for row in rows]
        fed = {row.feeding_id for row in rows if getattr(row, 'feeding_id', None)}
        self.batches = stock_read.batches_of({row.batch_id for row in rows if row.batch_id})
        self.courses = health_read.named({pk for name, pk in sources if name == 'treatment'})
        self.feedings = feeding_read.named(fed | {pk for name, pk in sources if name == 'feeding'})

    def batch(self, pk):
        found = self.batches.get(pk)
        return found.code if found is not None else _('a restricted batch')

    def of(self, source):
        """The course or the medicated feeding a stored source names, when whoever is looking may read it."""
        name, pk = _key(source)
        return {'treatment': self.courses, 'feeding': self.feedings}.get(name, {}).get(pk)

    def given(self, source):
        """What the withdrawal is of: its medicine or its medicated feed; of one the person may not read the words every
        withdrawal has for that (farm.health.withdrawal.WITHHELD)."""
        found = self.of(source)
        if found is None:
            return str(WITHHELD) if source else ''
        return _('Given: %(medicine)s') % {'medicine': found.feed.name if _key(source)[0] == 'feeding' else found.what}


def source_of(row):
    return row.source if isinstance(row, CHANGED) else row.withdrawal_source


def unit_of(row, units=None):
    """The unit a handling's warning was about, for its clock: the operation's first line's or the treatment's first;
    `units`: {the record's id: its unit}, when the caller has them."""
    if units is not None:
        return units.get(row.treatment_id or row.operation_id)
    if row.treatment_id:
        return next(iter(row.treatment.units.all()), None)
    lines = sorted(row.operation.movements.all(), key=lambda line: line.pk)
    return lines[0].unit if lines else None


def _fed_unread(row, named):
    """Whether the fast gone past counted from a feeding that whoever is looking may not read: its day, its hour and how long
    before the handling it was are the cell's."""
    fed = getattr(row, 'feeding_id', None)
    return fed is not None and str(fed) not in named.feedings


def _fast(row, named, units):
    fed = named.feedings.get(str(row.feeding_id)) if row.feeding_id else None
    asked = check.asks_text(row.required_hours, row.required_degree_days)
    unit, day = unit_of(row, units), row.treatment.start_date if row.treatment_id else row.operation.date
    if unit is None or _fed_unread(row, named):
        return _('The fish were last fed inside confidential work that is not shared with you: the %(kind)s rule '
                 'asks for %(asked)s.') % {'kind': lower(check.HandlingKind(row.kind).label), 'asked': asked}
    return check.fast_text(row.kind, unit, day, feeding_read.LastFed(row.last_fed_at, fed) if fed is not None else None,
                           row.last_fed_at, (row.fasted_hours, row.required_hours),
                           (row.fasted_degree_days, row.required_degree_days))


def _dated_before(row, named):
    """Whether a harvest or a live delivery is dated before the withdrawal it was asked about began: as kept with it, and for a row of
    before that was kept, by the first day of the course or the feeding (one whoever is looking may read)."""
    source = named.of(row.withdrawal_source)
    began = getattr(source, 'start_date', None) or getattr(source, 'date', None)
    return row.dated_before or (began is not None and row.operation.date < began)


def _held(row, named):
    """A withdrawal gone past with a handling: of a harvest or a live delivery in the words of the question; else (a
    transfer, a grading, a stocking) that it combined the fish with held fish."""
    if row.operation_id and row.operation.kind in check.WITHDRAWAL_OPERATIONS and _dated_before(row, named):
        text = check.dated_before_text(named.batch(row.batch_id) if row.batch_id else _('the batch'), row.withdrawal_until,
                                       row.withdrawal_approximate, row.operation.date, row.kind)
    elif row.operation_id and row.operation.kind in check.WITHDRAWAL_OPERATIONS and row.batch_id in named.batches:
        text = check.unsuitable_text(named.batches[row.batch_id].code, row.withdrawal_until, row.withdrawal_approximate,
                                     row.kind)
    elif row.operation_id and row.operation.kind in check.WITHDRAWAL_OPERATIONS:
        text = _('Harvested or delivered inside a medicine withdrawal: %(end)s.') % {
            'end': check.end_text(row.withdrawal_until, row.withdrawal_approximate, row.kind)}
    else:
        text = _('Combined with fish in a medicine withdrawal, which %(batch)s now waits for too: %(end)s.') % {
            'batch': named.batch(row.batch_id) if row.batch_id else _('the batch'),
            'end': harvest_from(row.withdrawal_until, row.withdrawal_approximate)}
    return f'{text} {named.given(row.withdrawal_source)}'.strip()


def _changed(row, named):
    """What a write did to a withdrawal (the withdrawal guard), with the end that was shown."""
    params = {'batch': named.batch(row.batch_id), 'end': harvest_from(row.until, row.approximate)}
    if row.warning == WithdrawalWarning.HARVESTED:
        text = _('The harvest of %(date)s lies inside the medicine withdrawal of %(batch)s: %(end)s.') % {
            **params, 'date': formats.date_format(row.harvest.date, 'DATE_FORMAT')}
    elif row.warning == WithdrawalWarning.DELIVERED:
        text = _('The live delivery of %(date)s lies inside the medicine withdrawal of %(batch)s: %(end)s.') % {
            **params, 'date': formats.date_format(row.harvest.date, 'DATE_FORMAT'),
            'end': leave_from(row.until, row.approximate)}
    elif row.warning == WithdrawalWarning.HELD:
        text = _('Fish of %(batch)s that had been let go are held again by a medicine withdrawal: %(end)s.') % params
    elif row.until is None:
        text = _('Fish of %(batch)s were held by a medicine withdrawal whose end was not known: the change gave it an end, or '
                 'ended it.') % params
    else:
        text = _('The medicine withdrawal that held fish of %(batch)s was ended or made shorter: before the change it said '
                 '%(end)s.') % params
    return f'{text} {named.given(row.source)}'.strip()


def told(rows, units=None):
    """[(sentence, source, unread)] for each acknowledgement of `rows` (both kinds), in their order: what the person went on past,
    with the values stored then, the key of the course or feeding that held the fish ('' of one whoever is looking may not
    read), and whether its fast counted from a feeding they may not read (`_fed_unread`). The rows' records are read by the caller (`operation__movements` with their units, `treatment__units`, `harvest`;
    `units`: as `unit_of`), so a page pays three queries for all of them."""
    rows = list(rows)
    if not rows:
        return []
    named = _Named(rows)
    return [(_changed(row, named) if isinstance(row, CHANGED)
             else _held(row, named) if row.warning == AcknowledgedWarning.WITHDRAWAL else _fast(row, named, units),
             source_of(row) if named.of(source_of(row)) is not None else '', _fed_unread(row, named)) for row in rows]


def facts(rows, units=None):
    """[sentence] for each acknowledgement of `rows`: `told`, the words alone."""
    return [said for said, _source, _unread in told(rows, units)]


def facts_by(rows, record_id, units=None):
    """{record id: [sentence]} of handling acknowledgements, `record_id` naming the column (`operation_id`,
    `treatment_id`); `units`: as `unit_of`."""
    rows, found = list(rows), {}
    for row, said in zip(rows, facts(rows, units)):
        found.setdefault(getattr(row, record_id), []).append(said)
    return found
