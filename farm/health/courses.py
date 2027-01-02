"""A course whose fish are moved in the middle of it (the vet's finding 11 of 02.01.2027: fish on florfenicol until 06.01. moved to
another unit on 02.01.; nobody was asked who feeds them on, and the new unit's health part said "No treatment in this unit").

The move asks whether the course goes on in the unit the fish come to, and who goes on with it (`asked`, from the stock's one write
path); the answer is a `TreatmentMove`, written once. THE one place that says where a course was given (`places`): its own units from
its first day, and a unit it goes on in from the day of the move; the withdrawal, the medicated feed it covers and the health part of
a unit read it here. Where it does not go on, the fish had it for fewer days than prescribed, which the withdrawal counts as another
length than the product text's (farm/health/product_text.py).

A move nobody was asked about (recorded before this, or by a way with no person at it) is still shown in the unit the fish came to,
with that it is not said whether the course goes on there (`brought`, worked out from the stock lines)."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta

from django.db.models import F, Q
from django.utils.translation import gettext as _

from core import audit, sealing
from farm.models import StockMovement, Treatment, TreatmentMove
from farm.models.stock import MovementKind, OperationKind
from farm.stock.dates import shown_date

MOVES = (OperationKind.TRANSFER, OperationKind.GRADING)
GOES_ON, ENDS = 'goes_on', 'ends'
PLACES = ('units', 'moves__operation', 'moves__unit')          # what `places` reads, for a prefetch


def places(treatment):
    """{unit id: the first day the course was given there}, a deleted unit left out as one of its own is (its deletion waits for the
    fish held today). `PLACES` prefetched by who reads many."""
    found = {unit.pk: treatment.start_date for unit in treatment.units.all()}
    for move in live_moves(treatment):
        if move.goes_on and not move.unit.is_deleted:
            found[move.unit_id] = min(found.get(move.unit_id, move.operation.date), move.operation.date)
    return found


def live_moves(treatment):
    """What was said of a stored course at the moves that still count: not voided, and in the middle of it (a course whose last day was
    changed to before the move had nothing left to go on)."""
    return [] if treatment._state.adding else [move for move in treatment.moves.all() if not move.operation.is_deleted
                                               and treatment.start_date <= move.operation.date < treatment.end_date]


def given_in(unit_ids):
    """The condition of the treatments given in any of these units, one that goes on there too (distinct by its reader)."""
    unit_ids = list(unit_ids)
    return Q(pk__in=Treatment.units.through.objects.filter(tank__in=unit_ids).values('treatment')) | Q(
        pk__in=TreatmentMove.objects.filter(unit__in=unit_ids, goes_on=True, operation__is_deleted=False).values('treatment'))


@dataclass(frozen=True)
class Answer:
    """What the person at the move says: whether the course goes on where the fish come to (None: not answered), and by whom."""
    goes_on: object = None
    by: str = ''


@dataclass(frozen=True)
class Crossing:
    """A course with days still to come whose fish are moved into `unit` on `day`."""
    treatment: Treatment
    unit: object
    day: object

    def message(self):
        return _('The course of %(medicine)s these fish are on runs to %(end)s. Does it go on in %(unit)s, and who goes on with it?') % {
            'medicine': self.treatment.what, 'end': shown_date(self.treatment.end_date), 'unit': self.unit.code}


def asked(kind, day, entries, units):
    """[Crossing] of a move's lines: each course running in the unit the fish leave, past the day of the move, for each unit they come
    to that is not on it already. Read by the writer of the move, as stored."""
    if kind not in MOVES:
        return []
    left = {entry.unit.pk for entry in entries if entry.kind == MovementKind.TRANSFER_OUT}
    reached = {entry.unit.pk: units[entry.unit.pk] for entry in entries if entry.kind == MovementKind.TRANSFER_IN}
    with sealing.system('the courses of the fish that are moved: each asks whether it goes on'):
        running = list(Treatment.objects.filter(given_in(left), start_date__lte=day, end_date__gt=day, before_batch__isnull=True)
                       .select_related('medicine').prefetch_related(*PLACES).order_by('start_date', 'pk'))
        found = []
        for treatment in running:
            given = places(treatment)
            if any(given[unit_id] <= day for unit_id in left & given.keys()):
                found += [Crossing(treatment, unit, day) for unit_id, unit in sorted(reached.items(), key=lambda each: each[1].code)
                          if given.get(unit_id, day + timedelta(days=1)) > day]
    return found


def write(user, operation, crossings, answer):
    """The answer of a move's person for every course it crosses; inside the withdrawal guard (it is what a withdrawal is worked out
    from). Returns {label: value} for the log entry of the move."""
    for crossing in crossings:
        _written(user, crossing.treatment, operation, crossing.unit, answer.goes_on, answer.by.strip() if answer.goes_on else '')
    return {str(_('Course under way')): audit.sealed(lambda: ' '.join(said(crossing.treatment, crossing.unit, answer)
                                                                      for crossing in crossings))} if crossings else {}


def _written(user, treatment, operation, unit, goes_on, by):
    move = TreatmentMove(treatment=treatment, operation=operation, unit=unit, goes_on=goes_on, carried_on_by=by, created_by=user)
    move.full_clean()
    move.save()


def carry(user, replaced, treatment):
    """What was said of a course at its fish's moves goes with the one entered in its place, corrected: the fish are where they were
    moved to, whatever number was wrong. Not for a unit the new one was given in itself, nor a move outside its days. Inside the
    guard's write; read as the system (a move the person may not see keeps its answer too)."""
    with sealing.system('what was said of a course at its fish\'s moves goes with the one entered in its place'):
        own = {unit.pk for unit in treatment.units.all()}
        for move in replaced.moves.select_related('operation', 'unit'):
            if (not move.operation.is_deleted and move.unit_id not in own
                    and treatment.start_date <= move.operation.date < treatment.end_date):
                _written(user, treatment, move.operation, move.unit, move.goes_on, move.carried_on_by)


def told(operation):
    """[what was said of each course its move crossed] of a stock operation (`course_moves__treatment__medicine` prefetched by who
    reads many)."""
    return [said(move.treatment, move.unit, Answer(move.goes_on, move.carried_on_by)) for move in operation.course_moves.all()]


def moves_said(treatment):
    """[what was said at each move in the middle of a course], as the Treatments list says it, with the day of the move."""
    return [f'{shown_date(move.operation.date)}: {said(treatment, move.unit, Answer(move.goes_on, move.carried_on_by))}'
            for move in live_moves(treatment)]


def said(treatment, unit, answer):
    """The answer in words, naming the course."""
    sealing.name(Treatment, [treatment.pk])
    words = {'medicine': treatment.what, 'unit': unit.code, 'end': shown_date(treatment.end_date), 'name': answer.by.strip()}
    return (_('%(medicine)s goes on in %(unit)s until %(end)s, by %(name)s.') % words if answer.goes_on
            else _('%(medicine)s does not go on in %(unit)s: it was planned until %(end)s.') % words)


@dataclass(frozen=True)
class Brought:
    """A course in the unit its fish were moved to: the day they came, the units it was given in, what was said (`move`, or None)."""
    treatment: Treatment
    day: object
    move: object = None

    def said(self):
        params = {'units': ', '.join(sorted(unit.code for unit in self.treatment.units.all())), 'date': shown_date(self.day),
                  'end': shown_date(self.treatment.end_date)}
        if self.move is None:
            return _('Given in %(units)s; the fish came here on %(date)s. It runs to %(end)s: nobody has said whether it goes on '
                     'here.') % params
        if self.move.goes_on:
            return _('Given in %(units)s; the fish came here on %(date)s. It goes on here until %(end)s, by %(name)s.') % {
                **params, 'name': self.move.carried_on_by}
        return _('Given in %(units)s; the fish came here on %(date)s. It does not go on here: it was planned until %(end)s.') % params


def brought(units, since=None):
    """{unit id: [Brought]} of every unit given: the courses, among those the person looking may read, whose fish were moved into it
    before their last day, the newest first; a course of the unit's own is not one of them. `since`: {unit id: the first day a course
    may have ended on}; None: whenever. Worked out from the stock lines, so a move nobody was asked about is there too."""
    found = {unit.pk: [] for unit in units}
    if not found:
        return found
    ended = {} if since is None else {'end_date__gte': min(since.values())}
    courses = list(Treatment.objects.filter(before_batch__isnull=True, end_date__gt=F('start_date'), **ended)
                   .select_related('medicine').prefetch_related(*PLACES))
    running = defaultdict(list)
    for treatment in courses:
        for unit_id, first in places(treatment).items():
            running[unit_id].append((first, treatment))
    if not running:
        return found
    first = min(day for given in running.values() for day, _treatment in given)
    into = (StockMovement.objects.filter(unit__in=list(found), kind=MovementKind.TRANSFER_IN, operation__is_deleted=False,
                                         operation__date__gte=first).values_list('operation', 'pair', 'unit', 'operation__date'))
    into = {(operation, pair): (unit, day) for operation, pair, unit, day in into}
    out = StockMovement.objects.filter(operation__in={operation for operation, _pair in into}, unit__in=list(running),
                                       kind=MovementKind.TRANSFER_OUT).values_list('operation', 'pair', 'unit')
    seen = {}
    for operation, pair, left in out:
        unit_id, day = into.get((operation, pair), (None, None))
        for began, treatment in running[left] if unit_id is not None else ():
            own = {unit.pk for unit in treatment.units.all()}
            if began <= day < treatment.end_date and unit_id not in own and (
                    since is None or treatment.end_date >= since[unit_id]):
                move = next((move for move in live_moves(treatment) if move.operation_id == operation and move.unit_id == unit_id), None)
                kept = seen.get((unit_id, treatment.pk))
                if kept is None or (day, move is None) < (kept.day, kept.move is None):
                    seen[(unit_id, treatment.pk)] = Brought(treatment, day, move)
    for (unit_id, _treatment_id), each in seen.items():
        found[unit_id].append(each)
    for each in found.values():
        each.sort(key=lambda one: (one.treatment.start_date, one.treatment.created_at), reverse=True)
    return found
