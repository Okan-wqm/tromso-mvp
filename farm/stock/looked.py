"""The daily round of the units: whether somebody looked for dead fish, and who when (akvakulturdriftsforskriften § 12: daily
supervision; § 16: mortality is checked every day). Somebody looked on a day when dead fish are recorded for it in the unit, or when
"none dead" is (farm.models.UnitRound): the mortality round's 0 and its "none dead in the rows left empty", and a 0 in the unit's own
dialog. Every reader of it asks here: the round's page, Production units and the drawer, the overviews and the Control centre
(`missing`, and `forgotten` of the day before), and the month's report to the authority (`unseen`)."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta
from typing import NamedTuple

from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.db import transaction
from django.db.models import Q, Sum
from django.utils import formats, timezone
from django.utils.translation import gettext as _, ngettext

from core import access, audit, platform
from core.people import recorder
from core.templatetags.dates import site_clock

from ..models import StockMovement, Tank, UnitRound
from ..models.site import zone_of
from ..templatetags.stock import fish
from . import read, unusual
from .dates import check_date, earliest_today, local_today, shown_date, sites_of

FIELDS = ['unit', 'date']


# ---- the record ----------------------------------------------------------------------------------------
class Recorded(NamedTuple):
    """What came of saying that none were dead in some units: the new UnitRounds, those that were there already, and the units with
    dead fish of that day in the ledger, which were looked at as those were counted."""
    new: list = []
    there: list = []
    died: list = []


def record_none_dead(user, units, day, answer=None):
    """Keeps that `user` looked in each of `units` on `day` and found none dead (`Recorded`). One that is there stands, with who looked first: sending the same round twice, or two people on one round, leaves one
    record. Inside the caller's transaction when there is one (a round's deaths with it, together or not at all). `answer`: what the
    person's dialog says with it (unusual.Answer): one left open since an earlier day and still dated that day is asked about, as a
    stock operation's is."""
    from .services import RECORD, locked, refuse_withheld
    access.require(user, RECORD)
    ids = {unit.pk for unit in units}
    with transaction.atomic():
        refuse_withheld(user, ids, dated=(UnitRound, day))
        units = locked(Tank, ids)                  # two people on one round take turns: the second finds the first's record
        check_date(day, units.values())
        asked = unusual.left_open(day, answer.opened, earliest_today(units.values())) if answer is not None else []
        if asked and answer.ack != unusual.fingerprint(asked):
            error = ValidationError({'unusual_ack': [say() for say in asked]})
            error.unusual = unusual.fingerprint(asked)
            raise error
        morning, evening = _fish(ids, day)
        empty = sorted(unit.code for unit in units.values() if not (morning.get(unit.pk) or evening.get(unit.pk)))
        if empty:
            raise ValidationError({NON_FIELD_ERRORS: _('No fish were in %(units)s on %(date)s: nothing to look at there.') % {
                'units': ', '.join(empty), 'date': shown_date(day)}})
        there = {row.unit_id: row for row in UnitRound.objects.filter(unit__in=ids, date=day).select_related('created_by')}
        died = {unit_id for unit_id in _died(ids, day) if unit_id not in there}
        new = []
        for unit in sorted(units.values(), key=lambda each: each.code):
            if unit.pk in there or unit.pk in died:
                continue
            row = UnitRound(unit=unit, date=day, created_by=user, updated_by=user)
            row.save()
            with audit.source_language():
                audit.record_create(user, row, audit.snapshot(row, FIELDS), label=str(row))
            new.append(row)
        return Recorded(new, list(there.values()), [unit for unit in units.values() if unit.pk in died])


def record_round(user, *, day, rows, none_dead, token=None, answer=None):
    """A mortality round whole: the dead of `rows` (services.record_mortality_round) and "none dead" in the units `none_dead`,
    together or not at all: (the operations, the `Recorded`). The units of both are locked at once, in the one order of every stock
    write, so that two rounds with each other's units, dead in the one and none in the other, take turns. `answer`: as
    `record_none_dead`; None when the rows ask it themselves."""
    from . import services
    none_dead = list(none_dead)
    with transaction.atomic():
        if rows and none_dead:
            access.require(user, services.RECORD)
            ids = {row.unit.pk for row in rows} | {unit.pk for unit in none_dead}
            services.refuse_withheld(user, ids, dated=(StockMovement, day))
            services.lock_fish(ids, day, also={row.batch.pk for row in rows})
        operations = services.record_mortality_round(user, day=day, token=token, rows=rows) if rows or not none_dead else []
        return operations, record_none_dead(user, none_dead, day, answer) if none_dead else Recorded()


def void(user, row, reason):
    """The undo of a wrong one, with its reason: the day is then again one on which nobody is known to have looked."""
    from .services import VOID, refuse_withheld, voided
    access.require(user, VOID)
    with transaction.atomic():
        refuse_withheld(user, [row.unit_id], [(UnitRound, [row.pk])])
        row = UnitRound.all_objects.select_for_update(of=('self',)).select_related('unit__production_department__site').get(pk=row.pk)
        voided(user, row, reason, sites_of([row.unit]), str(row))
        return row


# ---- what is known -------------------------------------------------------------------------------------
def rounds(units, first, last):
    """{(unit id, day): UnitRound} of the days from `first` to `last`, as the person looking may read them."""
    return {(row.unit_id, row.date): row for row in UnitRound.objects.filter(
        unit__in=[unit.pk for unit in units], date__gte=first, date__lte=last).select_related('created_by', 'unit__production_department__site')}


def said(row, dead=0):
    """"looked, none dead · ola 07:40", with the date when it was entered on another day; `dead`: the fish recorded dead there the
    same day, at another look."""
    at = site_clock(row.created_at, row.unit.production_department.site)
    none = _('looked, none dead · %(name)s %(moment)s') % {
        'name': recorder(row.created_by), 'moment': formats.date_format(at, 'TIME_FORMAT' if at.date() == row.date else 'DATETIME_FORMAT')}
    return none if not dead else _('%(round)s; at another look the same day: %(fish)s dead') % {'round': none, 'fish': fish(dead)}


def _fish(unit_ids, day):
    """({unit id: the fish in it as `day` began}, {unit id: as it ended}), the units of `unit_ids` that hold or held fish: the
    fish there now, less what came and left since (so that only the days since are summed, whatever the ledger's age)."""
    now = {row['unit_id']: row['fish'] for row in read.present('unit_id', unit_id__in=unit_ids)}
    evening, morning = dict(now), dict(now)
    for row in read.live_lines().filter(unit__in=unit_ids, operation__date__gte=day).order_by().values('unit_id').annotate(
            since=Sum('count_delta'), later=Sum('count_delta', filter=Q(operation__date__gt=day))):
        morning[row['unit_id']] = now.get(row['unit_id'], 0) - row['since']
        evening[row['unit_id']] = now.get(row['unit_id'], 0) - (row['later'] or 0)
    return morning, evening


@dataclass(frozen=True)
class Missing:
    """A site's units with fish in which nobody is known to have looked on `day`, the site's today or the day before it."""
    site: object
    units: tuple
    day: object


def _hour(site):
    return timezone.localtime(timezone=zone_of(site)).hour


def _due(site):
    """Whether the hour by which a day's round is done (Platform settings) has come on the site's clock."""
    return _hour(site) >= platform.round_by_hour()


def _still_named(site):
    """Whether the hour until which yesterday's forgotten round is named (Platform settings) is still to come there."""
    return _hour(site) < platform.round_named_until_hour()


def missing(units=None, early=False):
    """[Missing] of the live units (or of `units`) with fish since before today where no look is recorded today, by site, once the
    hour set for it has come (`early`: also before it), as the person looking may read their fish. Fish that came today were looked
    at as they came."""
    return _unlooked(units, 0, lambda site: early or _due(site))


def forgotten(units=None):
    """[Missing] of yesterday, as `missing` of today: a round nobody recorded is named the next day too, until it is recorded or the
    hour set for it has come. After that it is a dash in the unit's days and a line of the month's report (`unseen`)."""
    return _unlooked(units, 1, _still_named)


def _unlooked(units, back, when):
    """[Missing] of the day `back` days before today, of the sites for which `when(site)` holds."""
    units = list(Tank.objects.select_related('production_department__site') if units is None else units)
    units = [unit for unit in units if when(unit.production_department.site)]
    by_day, day_of = defaultdict(set), {}
    for unit in units:
        day_of[unit.pk] = local_today(unit) - timedelta(days=back)
        by_day[day_of[unit.pk]].add(unit.pk)
    waiting = set()
    for day, ids in by_day.items():
        morning, evening = _fish(ids, day)
        held = {unit_id for unit_id, fish in evening.items() if fish > 0 and morning[unit_id] > 0}
        waiting |= held - _looked(held, day)
    if waiting:
        waiting -= set(read.withheld([unit for unit in units if unit.pk in waiting]))
    of_site = defaultdict(list)
    for unit in units:
        if unit.pk in waiting:
            of_site[unit.production_department.site].append(unit)
    return [Missing(site, tuple(sorted(found, key=lambda unit: unit.code)), day_of[found[0].pk])
            for site, found in sorted(of_site.items(), key=lambda item: item[0].name if item[0] else '')]


def _died(unit_ids, day):
    """The units among `unit_ids` with dead fish recorded for `day`."""
    return set(read.live_lines().filter(read.DIED, unit__in=unit_ids, operation__date=day).order_by().values_list('unit_id', flat=True))


def _looked(unit_ids, day):
    """The units among `unit_ids` in which somebody looked on `day`."""
    return {*UnitRound.objects.filter(unit__in=unit_ids, date=day).values_list('unit_id', flat=True), *_died(unit_ids, day)}


def unseen(held):
    """{unit id: [day]} of the days of `held` ({day: the ids of the units with fish}) on which nobody is known to have looked there:
    a day with no death in a report is then "nobody looked", not "none died"."""
    if not held:
        return {}
    first, last = min(held), max(held)
    ids = {unit_id for units in held.values() for unit_id in units}
    looked = {*UnitRound.objects.filter(unit__in=ids, date__gte=first, date__lte=last).values_list('unit_id', 'date'),
              *StockMovement.objects.filter(read.DIED, unit__in=ids, operation__is_deleted=False, operation__date__gte=first,
                                            operation__date__lte=last).order_by().values_list('unit_id', 'operation__date')}
    found = defaultdict(list)
    for day in sorted(held):
        for unit_id in held[day]:
            if (unit_id, day) not in looked:
                found[unit_id].append(day)
    return dict(found)


def recorded_said(new, there, died):
    """What the flash says of a `Recorded`: the units looked at with none dead, those said already, by whom, and those whose dead
    fish of the day are in the ledger."""
    lines = []
    if new:
        lines.append(ngettext('Looked, none dead: %(units)s.', 'Looked, none dead in %(count)s units: %(units)s.', len(new)) % {
            'count': len(new), 'units': ', '.join(row.unit.code for row in new)})
    if there:
        lines.append(_('Recorded already: %(rows)s.') % {'rows': '; '.join(
            f'{row.unit.code} · {said(row)}' for row in sorted(there, key=lambda each: each.unit.code))})
    if died:
        lines.append(_('Dead fish are recorded for that day in %(units)s: “none dead” is not kept beside them.') % {
            'units': ', '.join(sorted(unit.code for unit in died))})
    return ' '.join(lines)
