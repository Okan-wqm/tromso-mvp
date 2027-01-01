"""What a feeding protocol and a temperature profile share: a table for one species that is assigned to fish, and its
assignment rows (owner decision 16 of 2026-11-26: the same three targets, the same "most specific wins" rule, the same
constraints). One rule each, written once here:

- `Assignable`: a draft is built and changed freely; an active one takes assignments; a retired one keeps its past
  assignments and takes no new ones. Once it is assigned its table and the fields that shape what it gives are fixed
  (owner decision Q3): what it gave for past days never changes, and a change is made on a copy (Duplicate).
- `TargetedAssignment`: a row in force for a unit, a whole batch or a batch in one unit, from a day and optionally until
  a day (both included). One row per target; the database keeps one row in force per unit, per batch and per batch in
  a unit on any day (`assignment_constraints`: exclusion constraints among live rows); on read the most specific row
  wins (farm/feeding/resolve.py, the one resolver). Rows are history: before its first day a row may be changed or
  deleted; from its first day only its last day and notes change. A unit or a batch keeps its rows when it is deleted
  or voided (DO_NOTHING), and the database refuses a hard delete."""
import uuid
from datetime import timedelta

from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import RangeOperators
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q, Value
from django.utils import formats, timezone
from django.utils.text import get_text_list
from django.utils.translation import gettext, gettext_lazy as _

from core import sealing
from core.dates import day_name
from core.models import AuditedModel
from core.ranges import DateRange

from .site import zone_of


class ProtocolStatus(models.TextChoices):
    DRAFT = 'draft', _('Draft')
    ACTIVE = 'active', _('Active')
    RETIRED = 'retired', _('Retired')


class BetweenBands(models.TextChoices):
    """How a value of a table is read for fish between two of its weights (farm/feeding/growth.py, `between`)."""
    SMOOTH = 'smooth', _('Smooth between bands')
    STEP = 'step', _('Step at the band edge')


class Scope(models.TextChoices):
    """What an assignment row covers, from the most specific to the least: the order the rows are read in."""
    BATCH_IN_UNIT = 'batch_in_unit', _('Batch in unit')
    UNIT = 'unit', _('Unit')
    BATCH = 'batch', _('Whole batch')


class Assignable:
    """The status rules of a table that is assigned to fish (a feeding protocol, a temperature profile). A subclass
    names `FIXED` (its fields fixed once assigned) and the messages that name it, and says `has_table()`."""

    FIXED = ()
    NEEDS_TABLE = ''          # "Fill in its feeding table first: …"
    FIXED_MESSAGE = ''        # "Fixed: the protocol is assigned. Duplicate it to change it."

    def has_table(self):
        raise NotImplementedError

    def is_assigned(self):
        """Whether an assignment names it: from then on its table and its FIXED fields are fixed."""
        return self._assigned()

    def _assigned(self, *conditions, running=False):
        """Whether a live assignment (meeting `conditions`) names it, read as the system: the rules it guards keep what
        was given to fish wherever they are, a trial's cell too, so a person from whom a trial's assignment is hidden
        cannot rewrite the table it feeds by, take it back to draft or retire it (feed-plan REVIEW-4). The refusals say
        neither where nor how many. `running`: only a row that runs today or later on its own place's clock counts
        (`TargetedAssignment.runs_today_or_later`, 6-G5), each row read in the same system reading."""
        if self.pk is None:
            return False
        with sealing.system('the rule that fixes an assigned table: its assignments, wherever they are'):
            rows = self.assignments.filter(*conditions)
            if not running:
                return rows.exists()
            return any(row.runs_today_or_later() for row in rows.select_related('unit__production_department__site'))

    def clean(self):
        """The rules of its status and of an assigned table, each with its message on the field to change."""
        super().clean()
        errors = {}
        stored = None if self._state.adding else type(self).all_objects.filter(pk=self.pk).first()
        if self.status == ProtocolStatus.ACTIVE and (stored is None or not self.has_table()):
            errors['status'] = str(self.NEEDS_TABLE)
        if stored is not None and self.is_assigned():
            for name in self.FIXED:
                if getattr(self, name) != getattr(stored, name):
                    errors[name] = str(self.FIXED_MESSAGE)
            if self.status == ProtocolStatus.DRAFT:
                errors['status'] = gettext('It is assigned: it cannot go back to draft.')
        if self.status == ProtocolStatus.RETIRED and stored is not None and stored.status != ProtocolStatus.RETIRED:
            # each row on its own place's clock (6-G5): a site's day may be a day behind or ahead of the company's
            near = timezone.localdate(timezone=zone_of(None)) - timedelta(days=2)
            if self._assigned(Q(valid_until__isnull=True) | Q(valid_until__gte=near), running=True):
                errors['status'] = gettext('It is assigned for today or later: end those assignments first.')
        if errors:
            raise ValidationError(errors)


# What a row says in the place of a day that is withheld from the reader (core.sealing.withheld_days): never the day, nor why.
WITHHELD_DAYS = {'valid_from': _('first day not shown'), 'valid_until': _('last day not shown')}


def _period():
    return DateRange(F('valid_from'), F('valid_until'), Value('[]'))


def assignment_constraints(table, unit_taken, batch_taken, pair_taken):
    """The constraints of an assignment table: a target, a period, and one live row in force per unit, per batch and
    per batch in a unit on any day (each with the message that names what is assigned)."""
    return [
        models.CheckConstraint(condition=Q(unit__isnull=False) | Q(batch__isnull=False), name=f'chk_{table}_target',
                               violation_error_message=_('Choose a unit, a batch, or both.')),
        models.CheckConstraint(condition=Q(valid_until__isnull=True) | Q(valid_until__gte=F('valid_from')),
                               name=f'chk_{table}_period',
                               violation_error_message=_('The last day comes on or after the first day.')),
        ExclusionConstraint(
            name=f'excl_{table}_unit',
            expressions=[(F('unit'), RangeOperators.EQUAL), (_period(), RangeOperators.OVERLAPS)],
            condition=Q(batch__isnull=True, is_deleted=False), violation_error_message=unit_taken),
        ExclusionConstraint(
            name=f'excl_{table}_batch',
            expressions=[(F('batch'), RangeOperators.EQUAL), (_period(), RangeOperators.OVERLAPS)],
            condition=Q(unit__isnull=True, is_deleted=False), violation_error_message=batch_taken),
        ExclusionConstraint(
            name=f'excl_{table}_batch_in_unit',
            expressions=[(F('unit'), RangeOperators.EQUAL), (F('batch'), RangeOperators.EQUAL),
                         (_period(), RangeOperators.OVERLAPS)],
            condition=Q(unit__isnull=False, batch__isnull=False, is_deleted=False), violation_error_message=pair_taken),
    ]


class TargetedAssignment(AuditedModel):
    """A row in force for a unit, a whole batch or a batch in one unit (the module's rules). A subclass declares its
    `subject` foreign key under the name `SUBJECT` (protocol, profile), `unit` and `batch`, and the messages that name
    what it assigns."""

    Scope = Scope
    SUBJECT = ''
    ONLY_ACTIVE = ''          # "Only an active protocol can be assigned; this one is %(status)s."
    OTHER_SPECIES = ''        # "%(batch)s is %(species)s; the protocol is for %(protocol_species)s."
    UNIT_SPECIES = ''         # "%(unit)s holds %(species)s on %(date)s; the protocol is for %(protocol_species)s."
    STARTED = ''              # "It has started: set its last day instead. …"
    KEPT = ''                 # "The days before yesterday keep their protocol: …" (a started row's last day)

    valid_from = models.DateField(_('From'))
    valid_until = models.DateField(_('Until'), null=True, blank=True)
    # The rows one dialog wrote (several units at once), shown together.
    group_id = models.UUIDField(default=uuid.uuid4, editable=False)
    notes = models.CharField(_('Notes'), max_length=500, blank=True)

    class Meta:
        abstract = True

    @property
    def subject(self):
        return getattr(self, self.SUBJECT)

    @property
    def subject_id(self):
        return getattr(self, f'{self.SUBJECT}_id')

    def __str__(self):
        target = ' · '.join(part for part in (self.unit.code if self.unit_id else '',
                                               self.batch.code if self.batch_id else '') if part)
        return f'{self.subject} · {target} · {self.said("valid_from", day_name)}'

    @property
    def withheld(self):
        """The names of its days that are not for whoever is looking (core.sealing.withheld_days)."""
        return sealing.withheld_days(self)

    def said(self, field, words=None):
        """The row's `valid_from` or `valid_until` as whoever is looking may read it (`words` of the day; its usual date
        without): the words of WITHHELD_DAYS where the day is not for them, '' where there is none. THE one way a page, a
        message or a file says a day of a row."""
        day = getattr(self, field)
        if day is None:
            return ''
        if field in self.withheld:
            return str(WITHHELD_DAYS[field])
        return words(day) if words is not None else formats.date_format(day, 'DATE_FORMAT')

    @property
    def said_from(self):
        return self.said('valid_from')

    @property
    def said_until(self):
        return self.said('valid_until')

    @property
    def scope(self):
        if self.unit_id and self.batch_id:
            return Scope.BATCH_IN_UNIT
        return Scope.UNIT if self.unit_id else Scope.BATCH

    def covers(self, day):
        return self.valid_from <= day and (self.valid_until is None or day <= self.valid_until)

    def todays(self):
        """Today on the clock of each place the row feeds on (6-G4): its unit's site, else the sites of the units its
        batch is in now (farm.feeding.assignments.places); the company's without any."""
        from farm.feeding.assignments import places
        from farm.stock.dates import local_today
        found = places(self.unit if self.unit_id else None, self.batch if self.batch_id else None)
        return [local_today(unit) for unit in found] or [local_today()]

    def today(self):
        """Today for the row: on its unit's site's clock; for a whole batch on several sites, the latest of their days
        (it has started where the day is furthest on), so its started days are never edited on another clock."""
        return max(self.todays())

    def runs_today_or_later(self):
        """Whether the row still feeds today or later on one of its places' clocks: its last day is not before the
        earliest of their days (a protocol it names may not be retired then)."""
        return self.valid_until is None or self.valid_until >= min(self.todays())

    def started(self):
        return self.valid_from <= self.today()

    def validate_constraints(self, exclude=None):
        """The overlap with the rows in force is asked of every row, as the database's own constraint asks it: read as the
        person, a row hidden from them (a trial's own diet, booked ahead) was not found here and refused by the database
        after, in other words than a row they may read. The words name no day and no row."""
        with sealing.system('the overlap of assignments: one row in force per unit and day, wherever it is'):
            super().validate_constraints(exclude=exclude)

    def delete_blockers(self):
        return [str(self.STARTED)] if self.started() else []

    def clean(self):
        """The rules a row can check on its own: an active table for a new row or a new table, of the batch's species.
        What may change once it has started is the form's rule; the overlaps are the exclusion constraints'."""
        super().clean()
        errors = {}
        if self.valid_until is not None and self.valid_from is not None and self.valid_until < self.valid_from:
            errors['valid_until'] = gettext('The last day comes on or after the first day.')
        if self.subject_id:
            subject = self.subject
            stored = None if self._state.adding else type(self).all_objects.filter(pk=self.pk).first()
            changed = stored is None or stored.subject_id != self.subject_id
            if changed and subject.status != ProtocolStatus.ACTIVE:
                errors[self.SUBJECT] = str(self.ONLY_ACTIVE) % {
                    'status': str(subject.get_status_display()).lower()}
            elif self.batch_id and self.batch.species_id != subject.species_id:
                errors['batch'] = str(self.OTHER_SPECIES) % {
                    'batch': self.batch.code, 'species': self.batch.species, 'protocol_species': subject.species}
            elif stored is not None and (gained := self._gained(stored)) is not None and 'valid_until' not in errors:
                errors.update(self._reopened(subject, gained))
            if not errors and self.unit_id and not self.batch_id and self.valid_from is not None:
                other = self._other_species(subject, self._asked_days(stored, changed))
                if other is not None:
                    day, species = other
                    errors['unit'] = str(self.UNIT_SPECIES) % {
                        'unit': self.unit.code, 'species': get_text_list([str(each) for each in species], _('and')),
                        'date': formats.date_format(day, 'DATE_FORMAT'), 'protocol_species': subject.species}
        if errors:
            raise ValidationError(errors)

    def _gained(self, stored):
        """The first day a stored row gains by a later last day; None when it gains none."""
        if stored.valid_until is None or (self.valid_until is not None and self.valid_until <= stored.valid_until):
            return None
        return stored.valid_until + timedelta(days=1)

    def _reopened(self, subject, gained):
        """The refusals of a stored row that ended and is given a later last day (FED-7): the days it gains (from `gained`)
        are new days of its table as a new row's are, so they start inside the correction window, as `farm.forms.assignment
        .within_window` asks of a first day, and the table is active. A row that ended by a slip of yesterday is opened
        again; one that ended months ago is not (it changed the rations of days nobody may enter a feeding on any more, by a
        table that had been retired)."""
        from farm.feeding.assignments import places
        from farm.stock.dates import earliest, too_old
        errors = {}
        units = places(self.unit if self.unit_id else None, self.batch if self.batch_id else None)
        if gained < max((earliest(unit) for unit in units), default=earliest()):
            errors['valid_until'] = too_old(gettext('A row that ended more than %(days)d days ago is not opened again: assign '
                                                    'it anew from a later day.'))
        if subject.status != ProtocolStatus.ACTIVE:
            errors[self.SUBJECT] = str(self.ONLY_ACTIVE) % {'status': str(subject.get_status_display()).lower()}
        return errors

    def _covered_days(self, first_day, until):
        """The days a unit row from `first_day` until `until` is compared with the fish on: those it covers up to today,
        today's alone for a row that starts later."""
        today = self.today()
        first = min(first_day, today)
        last = today if until is None else max(first, min(until, today))
        return [first + timedelta(days=offset) for offset in range((last - first).days + 1)]

    def _asked_days(self, stored, changed):
        """The days a unit row is asked the fish of: every day it covers when it is new, or its table, unit or first day
        changed (REVIEW-1 L10: a row that has not started may start earlier, over fish of another species; one that starts
        later is compared with today's fish, which may have changed since it was made); else, its last day alone moved,
        those days it moved it onto: none for a row ended sooner (a started row that outlived its fish can still be
        ended)."""
        days = self._covered_days(self.valid_from, self.valid_until)
        if changed or stored.unit_id != self.unit_id or stored.valid_from != self.valid_from:
            return days
        before = set(self._covered_days(stored.valid_from, stored.valid_until))
        return [day for day in days if day not in before]

    def _other_species(self, subject, days):
        """(the first day, the species) on which a unit row's unit held fish none of which are of its table's species,
        among `days` (`_asked_days`); None when every such day has fish of the species, or none (6-G2: a unit's row is
        compared with the fish in it, as a batch's row with its batch; cleaner fish beside the production fish take a
        table of their own species, D-1; an empty unit takes a planned stocking's). The fish the person may read (the
        stock's sealed manager): a refusal never names what is hidden from them, and a unit whose fish data they may not
        read today (a trial's tank they hold the water of: stock.read.withheld) is asked nothing, its row refused whole
        when it is written (farm.feeding.assignments.write; REVIEW-1 L10)."""
        from farm.stock.read import Presence, batches_of, withheld
        if not days or withheld([self.unit]):
            return None
        presence = Presence.of_units([self.unit_id])
        held = {day: presence.batches_in(self.unit_id, day) for day in days}
        species = batches_of({batch_id for found in held.values() for batch_id in found})
        for day in days:
            kinds = {species[batch_id].species_id for batch_id in held[day]}
            if kinds and subject.species_id not in kinds:
                named = sorted({species[batch_id].species for batch_id in held[day]}, key=str)
                return day, named
        return None
