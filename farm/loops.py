"""Which system a unit was in, and which system a system was nested in, at a moment (FAC-1, FAC-V1): the one reader and the
one writer of the kept periods (farm/models/loop_period.py).

`Tank.system` and `System.parent` say what holds now. A unit without water of its own reads its system's, so every
reader of a past moment asks here what held THEN: a move changes no day before it.

A change of the link is
- **a move now**: the database writes it, by the triggers of migration 0081, whatever changed the link (the form, a
  delete that takes a unit out of its system, a queryset update, SQL): the open period ends at that moment, the next
  begins;
- **a move on an earlier moment** (`move(at=)`), or **a correction** of what was entered wrongly (`move(correct=True)`: the
  open period is given the other system from its start): written here, before the link is. The two change days gone by, so
  a unit's go through the withdrawal guard as any other such write does (the gate refuses them outside it,
  farm/withdrawal_gate.py; a system's parent gives no withdrawal its water, farm/water/degree_days.py);
- **put back** by a restore (`put_back`): the period the delete closed goes on as though it had not been deleted.

Periods are read as the system: whose loop a unit was in is asked to know which water to read, and that water (the
systems, their points) is then read as the person asking."""
from collections import defaultdict
from datetime import datetime
from typing import NamedTuple
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.db.models import Q
from django.utils import formats, timezone
from django.utils.translation import gettext as _

from core import sealing

from .models import System, SystemParentPeriod, Tank, UnitSystemPeriod

PERIODS = {Tank: UnitSystemPeriod, System: SystemParentPeriod}
READ_AS_SYSTEM = 'the systems a unit or a system was in over time: which water to read; the water is read as the person'


class Stay(NamedTuple):
    """From `since` (None: always) up to but not including `until` (None: still), in the system `within` (its id; None:
    in none)."""
    since: datetime | None
    until: datetime | None
    within: UUID | None

    def holds(self, moment):
        return (self.since is None or self.since <= moment) and (self.until is None or moment < self.until)

    def meets(self, first, last):
        """Whether some of it lies between the moments `first` and `last`, both counted (None: no bound)."""
        return ((last is None or self.since is None or self.since <= last)
                and (first is None or self.until is None or first < self.until))


class Move(NamedTuple):
    """How a changed link was entered (the form's: farm/forms/loop.py), for the save that writes it (`write`): into `to` at
    the moment `at`, or, `correct`, from the start of the period it is in."""
    to: UUID | None
    at: datetime | None = None
    correct: bool = False


ALWAYS_OUT = [Stay(None, None, None)]


# ---- reading ---------------------------------------------------------------------------------------------
def _read(model, *conditions, since=None):
    """{id: [Stay]}, oldest first, of the periods of `model` that meet the conditions and did not end by `since`."""
    periods, found = PERIODS[model], defaultdict(list)
    if since is not None:
        conditions = (*conditions, Q(valid_to__isnull=True) | Q(valid_to__gt=since))
    with sealing.system(READ_AS_SYSTEM):
        for owner, *stay in periods.objects.filter(*conditions).order_by(
                f'{periods.OWNER}_id', 'valid_from').values_list(
                f'{periods.OWNER}_id', 'valid_from', 'valid_to', f'{periods.WITHIN}_id'):
            found[owner].append(Stay(*stay))
    for stays in found.values():
        stays.sort(key=lambda stay: (stay.since is not None, stay.since or stay.until))   # "always" first
    return found


def stays_of(model, ids=None, since=None):
    """{id: [Stay]}: what the units (`model` Tank) or the systems (`model` System) given were in, oldest first, from
    `since` on (None: all of it; the first stay may have begun before). `ids` None: every one of them. One query."""
    condition = () if ids is None else (Q(**{f'{PERIODS[model].OWNER}__in': list(ids)}),)
    found = _read(model, *condition, since=since)
    return dict(found) if ids is None else {pk: found.get(pk, ALWAYS_OUT) for pk in ids}


def stays_in(system_ids, since=None, until=None):
    """{unit id: [Stay]}: the stays in one of the systems, of every unit ever in them, that lie between `since` and
    `until` for some of their time (None: no bound). One query, none for no system."""
    system_ids = [pk for pk in system_ids if pk is not None]
    if not system_ids:
        return {}
    begun = () if until is None else (Q(valid_from__isnull=True) | Q(valid_from__lte=until),)
    return dict(_read(Tank, Q(system__in=system_ids), *begun, since=since))


def units_ever_in(system_ids, since=None, until=None):
    """The ids of the units in one of the systems at some moment between `since` and `until` (None: no bound), the units
    in them now among them."""
    return set(stays_in(system_ids, since, until))


CHANGED = """SELECT EXISTS (SELECT FROM unit_system_periods WHERE unit_id = ANY(%(units)s::uuid[]) AND valid_to > %(since)s)
    OR EXISTS (SELECT FROM water_sampling_points WHERE inactive_since > %(since)s
               AND (unit_id = ANY(%(units)s::uuid[]) OR system_id IS NOT NULL))
    OR (%(nested)s AND EXISTS (SELECT FROM system_parent_periods WHERE valid_to > %(since)s))"""


def changed_since(unit_ids, since=None, nested=False):
    """Whether what the units' water is read from changed after `since` (None: ever): a unit's system, a sampling point
    made inactive, or, when `nested`, a system's parent. One query: while nothing has, a read of the past is the read of
    now (farm/water/read.py `tiers_over`), and the three queries of the stays, the systems' parents and the points they had
    are not sent.

    Each reader asks it after it has read the units, and the answer is not kept for the page's next reader: a unit moved in
    between would then have its days gone by read from the loop it came into, the very fault the periods close (FAC-1).
    It is three index look-ups, whatever the number of units."""
    with connection.cursor() as cursor:
        cursor.execute(CHANGED, {'units': [str(pk) for pk in unit_ids], 'nested': nested,
                                 'since': since if since is not None else '-infinity'})
        return cursor.fetchone()[0]


def moved_since(unit_ids, system_ids, since):
    """Whether one of the units moved after `since`, or any unit came into one of the systems or left it: while none did,
    who was in them on a day since then is who is in them now (farm/water/read.py `PastWaters`). One query."""
    about = Q(unit__in=list(unit_ids)) | Q(system__in=list(system_ids))
    with sealing.system(READ_AS_SYSTEM):
        return UnitSystemPeriod.objects.filter(about, Q(valid_from__gt=since) | Q(valid_to__gt=since)).exists()


# ---- writing ---------------------------------------------------------------------------------------------
def current(record, lock=False):
    """The open period of a unit or a system: what it is in now, since when. None for one not stored yet."""
    periods = PERIODS[type(record)]
    with sealing.system(READ_AS_SYSTEM):
        found = periods.objects.filter(**{periods.OWNER: record.pk}, valid_to__isnull=True)
        return (found.select_for_update() if lock else found).first()


def _before(period):
    """The period that ended as `period` began, or None."""
    if period.valid_from is None:
        return None
    with sealing.system(READ_AS_SYSTEM):
        return type(period).objects.filter(**{period.OWNER: getattr(period, f'{period.OWNER}_id')},
                                           valid_to=period.valid_from).first()


def refusal(record, at, zone):
    """'' or why the unit or system `record` cannot have been moved out of what it is in at the moment `at`, said on the
    clock `zone`: the form's check and the write's."""
    if at > timezone.now():
        return _('A move cannot lie in the future.')
    period = current(record)
    if period is not None and period.valid_from is not None and at <= period.valid_from:
        return _('It has been where it is since %(moment)s, so a move is after that. If it never was there, choose '
                 '“It was entered wrongly” instead.') % {
            'moment': formats.date_format(timezone.localtime(period.valid_from, zone), 'DATETIME_FORMAT')}
    return ''


def write(record, zone):
    """What the save of a unit or a system whose link changed writes before it (Tank.save, System.save): its `loop_move`,
    when one was entered for what it is now given; else nothing, a move now is the database's."""
    entered, to = record.loop_move, getattr(record, f'{PERIODS[type(record)].WITHIN}_id')
    if entered is not None and entered.to == to:
        move(record, to, zone, at=entered.at, correct=entered.correct)


def move(record, within_id, zone, *, at=None, correct=False):
    """Writes that the stored unit or system `record` is in `within_id` (None: in none) from the moment `at`, or, with
    `correct`, from the start of the period it is in now; before its link is saved, in the same transaction. With neither,
    nothing: the database writes a move now with the link. ValidationError for a moment it cannot have moved at, said on the
    clock `zone` of its site."""
    if at is None and not correct:
        return
    periods = PERIODS[type(record)]
    link = f'{periods.WITHIN}_id'
    with transaction.atomic():
        period = current(record, lock=True)
        if period is None or getattr(period, link) == within_id:
            return
        if not correct:
            said = refusal(record, at, zone)
            if said:
                raise ValidationError(said)
            period.valid_to = at
            period.save(update_fields=['valid_to'])
            periods.objects.create(**{f'{periods.OWNER}_id': record.pk, link: within_id}, valid_from=at)
            return
        before = _before(period)
        if before is not None and getattr(before, link) == within_id:        # it never left: one stay again
            _go_on(before, period)
        else:
            setattr(period, link, within_id)
            period.save(update_fields=[periods.WITHIN])


def _go_on(before, period):
    """The period `before` goes on for as long as `period`, which began as it ended and goes."""
    until = period.valid_to
    period.delete()
    before.valid_to = until
    before.save(update_fields=['valid_to'])


def put_back(unit, system):
    """The stored `unit` goes into the system that its delete took it out of, and the stay that ended then goes on, as though
    it had not been deleted: the days between are read as the days before (the restore puts back what the delete took,
    core/softdelete.py). A unit moved since keeps its stays: what did not end last is not gone on with."""
    with transaction.atomic():
        period = current(unit, lock=True)
        if period is not None and period.system_id is None:
            before = _before(period)
            if before is not None and before.system_id == system.pk:
                _go_on(before, period)
        Tank._base_manager.filter(pk=unit.pk).update(system=system)
