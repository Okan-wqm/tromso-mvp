"""The same substance given to the same fish again (the vet's finding 10 of 02.01.2027: azamethiphos in one cage on 19., 26. and
31.12., and no question about it). Every repeat selects for what survived the last one: the lice, or the bacteria. luseforskriften § 9
asks for a medicine that is expected to work, on relevant sensitivity tests, and § 1 names resistance as what it is there to prevent.
No rule gives a number of days; how far back is asked about is the platform owner's (`core.platform.same_substance_days`).

Asked in the treatment's dialog, never refused: a second bath may be just what the vet ordered. Judged as stored, whoever records; a
course the person may not see is said without its days. Not asked of a vaccine (its second dose is the same substance) or a sedative,
nor of a chitin synthesis inhibitor in the feed, which has the law's own, longer rule (farm/health/chitin.py). Substances of one group
with another name (two pyrethroids) are not known to be alike: the medicine's record has no group."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta

from django.db.models import Q
from django.utils.translation import gettext as _, ngettext

from core import platform, sealing
from farm.models import StockMovement, Treatment
from farm.models.health import TreatmentMethod
from farm.models.stock import MovementKind
from farm.stock import read as stock_read
from farm.stock.dates import shown_date

from . import chitin, courses, effect, withdrawal


@dataclass(frozen=True)
class SameAgain:
    """A course within the days of earlier (or, recorded late, later) ones of the same substance for some of the same fish."""
    substance: str
    nearest: Treatment
    count: int
    days: int

    warning = ''                             # not a handling warning: nothing is stored but the log entry
    critical = True

    def key(self):
        return f'again:{self.nearest.pk}:{self.nearest.start_date}:{self.nearest.end_date}:{self.count}'

    def message(self):
        sealing.name(Treatment, [self.nearest.pk])        # words kept in the log are judged by the course they name
        if withdrawal.hidden_rows(Treatment, [self.nearest.pk]):
            said = _('%(substance)s was given to some of these fish in the last %(days)s days. The days are not shown: you may not see '
                     'the fish of all its units.') % {'substance': self.substance, 'days': self.days}
        else:
            first, last = shown_date(self.nearest.start_date), shown_date(self.nearest.end_date)
            said = ngettext(
                '%(substance)s was given to some of these fish %(count)s time within %(days)s days of this course: %(medicine)s in '
                '%(units)s, %(dates)s.',
                '%(substance)s was given to some of these fish %(count)s times within %(days)s days of this course, the nearest %(medicine)s '
                'in %(units)s, %(dates)s.', self.count) % {
                'substance': self.substance, 'count': self.count, 'days': self.days, 'medicine': self.nearest.medicine,
                'units': ', '.join(sorted(unit.code for unit in self.nearest.units.all())),
                'dates': first if first == last else f'{first}–{last}'}
            said = f'{said} {effect.said(self.nearest) or _("Nobody has said how it worked.")}'
        return f'{said} ' + _('Each time selects for the lice or bacteria that survived the last: is it what the vet wants, knowing how '
                              'the last one worked?')


def _same(medicine):
    """The medicines of the same substance, this one among them."""
    return Q(medicine__active_substance__iexact=medicine.active_substance.strip()) | (
        Q(medicine__lice_report_code=medicine.lice_report_code) if medicine.lice_report_code else Q(medicine=medicine))


def _gap(course, first, last):
    """The days between two courses, 0 for two that share a day."""
    return max((first - course.end_date).days, (course.start_date - last).days, 0)


def _reached(course, batch_ids, moves):
    """{(unit id, batch id)}: where the fish of these batches that were on a course can be: where it was given, and every unit fish of
    the batch were moved on to from there since."""
    there = set()
    for batch_id in batch_ids:
        units = set(courses.places(course))
        for day, left, came in moves[batch_id]:
            if left in units and day >= course.start_date:
                units.add(came)
        there |= {(unit_id, batch_id) for unit_id in units}
    return there


def _moves(batch_ids, since):
    """{batch id: [(day, the unit left, the unit come to)]} of the live moves of these batches, the first first."""
    ends = defaultdict(dict)
    for operation, pair, kind, unit_id, batch_id, day in (StockMovement.objects.filter(
            kind__in=(MovementKind.TRANSFER_OUT, MovementKind.TRANSFER_IN), batch__in=batch_ids, operation__is_deleted=False,
            operation__date__gte=since).order_by('operation__date', 'operation__created_at', 'pk')
            .values_list('operation', 'pair', 'kind', 'unit', 'batch', 'operation__date')):
        ends[(operation, pair, batch_id, day)][kind] = unit_id
    found = defaultdict(list)
    for (_operation, _pair, batch_id, day), pair in ends.items():
        found[batch_id].append((day, pair.get(MovementKind.TRANSFER_OUT), pair.get(MovementKind.TRANSFER_IN)))
    return found


def asked(units, first, last, medicine, without=None):
    """[SameAgain] of a course of `medicine` in `units` from `first` to `last`, or nothing. `without`: the id of a treatment this one is
    entered in place of, which counts no more."""
    if medicine is None or first is None or not units or medicine.kind in effect.GIVES_NOTHING or (
            medicine.lice_report_code in chitin.SUBSTANCES and medicine.administration == TreatmentMethod.IN_FEED):
        return []
    last, days = max(first, last or first), platform.same_substance_days()
    with sealing.system('the courses of the same substance the fish have had: every one counts'):
        rows = list(Treatment.objects.filter(_same(medicine), before_batch__isnull=True, end_date__gte=first - timedelta(days=days),
                                             start_date__lte=last + timedelta(days=days)).exclude(pk=without)
                    .select_related('medicine').prefetch_related(*courses.PLACES, 'effects').order_by('start_date', 'pk'))
        if not rows:
            return []
        spans, unit_ids = stock_read.Spans(), [unit.pk for unit in units]
        here = spans.between(unit_ids, first, last)
        met = withdrawal.met_by(spans, rows)
        moves = _moves(here, min(row.start_date for row in rows)) if here else {}
        found = []
        for row in rows:
            shared = met[row.pk] & here
            there = _reached(row, shared, moves)
            if any((unit_id, batch_id) in there for unit_id in unit_ids for batch_id in shared):
                found.append(row)
    if not found:
        return []
    nearest = min(reversed(found), key=lambda row: _gap(row, first, last))
    return [SameAgain(medicine.active_substance.strip() or str(medicine), nearest, len(found), days)]
