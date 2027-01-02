"""The one write path of the feeding records (feeding-records §4.3). Recording and voiding a feeding go
through here, each in one transaction, with the stock's own rules where they are the same: the unit is
locked as the stock service locks it (so a feeding and a harvest of one unit take turns), the farm's
dates (farm/stock/dates.py), the form's token, and one void for every daily record
(farm.stock.services.voided).

A failure raises ValidationError (a dict of field to message: 'unit', 'date', 'feed', 'feeder', 'target',
'amount_kg', 'meals', 'time' (later than now; a fast's first day needs the last meal's time), 'water_ack', 'high_rate_ack', 'reason' or
NON_FIELD_ERRORS) and nothing is written. Several at once, a hall's round: `record_feeding_round`."""
import uuid
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal

from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.db import transaction
from django.db.models import prefetch_related_objects
from django.utils import timezone
from django.utils.translation import gettext as _

from core import access, audit, navigation, platform
from core.dates import on_clock_or_sooner
from core.models import AuditLog, EntryKey
from core.text import lower
from farm.handling import fasting
from farm.health import withdrawal
from farm.models import Feed, FeedingRecord, Tank
from farm.models.feeding import FeedTarget
from farm.models.site import zone_of
from farm.stock import unusual
from farm.stock.dates import check_date, earliest_today, local_today, shown_date, sites_of
from farm.stock.services import (
    ROUND_ROWS, AlreadyRecorded, lock_fish, refuse_withheld, voided, write_rows,
)
from farm.templatetags.feeding import amount
from farm.templatetags.stock import number

from . import meal_water, read
from .said import fed_said

# The fields the activity log shows for a feeding.
LOGGED = ['unit', 'date', 'time', 'feed', 'target', 'amount_kg', 'meals', 'feeder', 'notes']


@audit.in_english
def label(record):
    """How the activity log names a feeding: what, where, when, how much and which feed, so a search
    for the unit's or the feed's code finds it. In English, like every log row, whoever records it."""
    return (f'{_("Feeding")} · {record.unit.code} · {record.date.isoformat()} · '
            f'{record.amount_kg.normalize():f} kg · {record.feed.code}')


# Who may read the feedings, record one and void one (the pages and the readers ask the same); asked here too (the data-layering audit, L-6).
VIEW, RECORD, VOID = 'farm.view_feedingrecord', 'farm.add_feedingrecord', 'farm.delete_feedingrecord'


def _medicated_way_out(feeds):
    """Where medicated feed of before the window is written, said when a feeding of it is refused: as the treatment it was, which
    may be entered however late and holds the fish (farm.health.late); '' without medicated feed."""
    if not any(feed.feed_type == Feed.Type.MEDICATED for feed in feeds):
        return ''
    return _('Medicated feed given before then is recorded as the treatment it was, in feed (%(where)s): it may be entered however late, '
             'and its withdrawal holds the fish.') % {'where': navigation.trail('farm.view_treatment', _('Treatments'))}


def record_feeding(user, *, unit, day, feed, amount_kg, time=None, meals=None, feeder=None, notes='', ack=False,
                   target=FeedTarget.PRODUCTION, token=None, withdrawal_ack=None, replaces=None, answer=None, water_ack=None, held=None):
    """Feed given to `unit` on `day`, for its production fish or for the cleaner fish beside them (`target`, D-1).
    It needs fish of its target in the unit at the start or the end of that day (the stock ledger), a feed that is
    active, and, above the platform owner's limit (core.platform.feeding_ack_percent) of their biomass estimated at the start of the
    day (8-G2; capped by the ration, REVIEW-06-08 M5), the person's acknowledgement (stored on the record; owner decision Q-F5): a kilo typed for a gram is
    caught here, a hatchery's fry may well be fed more. On the first day
    of a fast that starts inside it, a feeding needs its time, the last meal's, from which the fast is counted (the
    owner's decision of 2026-12-06; here, so every way in obeys it: the dialog shows the refusal on its field).
    `replaces`: the voided record it is entered again in place of, once; on its day in its unit it keeps that one's
    place in the store's book (`placed_by`), and one written before farm 0063, its time the same, is drawn where it
    was, before its day's counts (its mark, `legacy`: R4-M1 of REVIEW-4).
    `answer` (farm.stock.unusual.Answer): what the person at a page says of the day it was opened on (`unusual.left_open`) and
    of the day's feedings it showed (`_not_as_shown`); None: nothing is asked. `water_ack`: what they say to water that says do not feed
    (`_past_water`); None: nobody is at a page, and nothing is asked. `held`: what a round does once for all its rows (`Held`)."""
    access.require(user, RECORD)
    with transaction.atomic():
        if held is None:
            # first, before anything of the day is read: "… holds no fish on …" and the fast's time of a day inside a cell
            # the person may not read are the cell's (core-fixes-6 A1)
            refuse_withheld(user, [unit.pk], dated=(FeedingRecord, day))
            unit, batch_ids = _lock_fish(unit, day)
        else:
            unit = held.units[unit.pk]
        if token is not None:
            done = EntryKey.record_of(token, FeedingRecord)
            if done is not None:
                raise AlreadyRecorded(done)
        if unit.is_deleted:
            raise ValidationError({'unit': _('%(unit)s is deleted.') % {'unit': unit.code}})
        check_date(day, [unit], also=_medicated_way_out([feed]))
        _check_time(unit, day, time)
        feed = Feed.all_objects.get(pk=feed.pk)
        if feed.is_deleted or feed.status != Feed.Status.ACTIVE:
            raise ValidationError({'feed': _('%(feed)s is %(status)s: a new feeding takes an active feed.') % {
                'feed': feed, 'status': _('deleted') if feed.is_deleted else lower(feed.get_status_display())}})
        of_day = read.book_on(unit, day) if held is None else held.books[unit.pk]
        book = of_day.of(target)
        if not book.has_fish:
            text = (_('%(unit)s holds no cleaner fish on %(date)s.') if target == FeedTarget.CLEANER_FISH
                    else _('%(unit)s holds no fish on %(date)s.'))
            raise ValidationError({'target' if of_day.has_fish else 'date': text % {
                'unit': unit.code, 'date': shown_date(day)}})
        placed_by, legacy = None, False
        if replaces is not None:
            voided = FeedingRecord.all_objects.select_for_update(of=('self',)).filter(pk=replaces.pk).first()
            if (voided is None or not voided.is_deleted
                    or FeedingRecord._base_manager.filter(replaces=voided).exists()):
                raise ValidationError({NON_FIELD_ERRORS: _('Only a voided feeding is entered again in its place, '
                                                           'once.')})
            # the voided record is written too (it is entered again, once): never one the person may not read
            refuse_withheld(user, [voided.unit_id], [(FeedingRecord, [voided.pk])])
            if voided.date == day and voided.unit_id == unit.pk:
                placed_by, legacy = voided.placed_by or voided.created_at, voided.legacy and voided.time == time
            replaces = voided
        # the first day of a fast needs the last meal's time, after the fish and the feed are known (review 4, N6)
        if time is None and (needed := fasting.time_needed(unit, day, target)) is not None:
            raise ValidationError({'time': needed})
        past_water = _past_water(user, unit, day, water_ack, None if held is None else held.waters)
        asked = [] if answer is None else [*unusual.left_open(day, answer.opened, local_today(unit)),
                                           *_not_as_shown(unit, day, target, answer.shown)]
        _answered(asked, '' if answer is None else answer.ack)
        passed = asked if answer is None else [*answer.passed, *asked]
        record = FeedingRecord(unit=unit, date=day, time=time, feed=feed, target=target, amount_kg=amount_kg,
                               meals=meals, feeder=feeder, notes=notes, created_by=user, updated_by=user)
        record.full_clean()

        def write():
            saved = FeedingRecord(unit=unit, date=day, time=time, feed=feed, target=target, amount_kg=amount_kg,
                                  meals=meals, feeder=feeder, notes=notes, created_by=user, updated_by=user,
                                  replaces=replaces, placed_by=placed_by, legacy=legacy, water_ack=bool(past_water))
            saved.save()
            if held is None:
                refuse_withheld(user, [unit.pk], [(FeedingRecord, [saved.pk])])
            # Q-F5 reads the estimate of the day: only once the guard of the record just written has passed (REVIEW-2
            # H1: a feeding dated inside a confidential cell the person may not read, in a unit open today, is refused
            # there, never asked first with the cell's biomass of that day); a round has asked it of its units and day before all else
            if _high_rate(user, unit, day, target, book, ack, None if held is None else held.limits[unit.pk, target]):
                saved.high_rate_ack = True
                saved.save(update_fields=['high_rate_ack'])
            if token is not None:
                EntryKey.note(token, saved)
            with audit.source_language():
                names = [*LOGGED, *(['high_rate_ack'] if saved.high_rate_ack else [])]
                changes = audit.snapshot(saved, names)
                if past_water:
                    changes[str(FeedingRecord._meta.get_field('water_ack').verbose_name)] = ' '.join(past_water.stops)
                if passed:
                    changes[str(_('Unusual figures confirmed'))] = ' '.join(say() for say in passed)
                audit.record_create(user, saved, changes, label=label(saved),
                                    severity=AuditLog.Severity.CRITICAL if passed or past_water else AuditLog.Severity.NORMAL)
            return saved

        if held is not None:
            return write()          # inside the round's own guard

        # A medicated feeding no in-feed treatment covers holds the fish (withdrawal rule 6): through the guard.
        return withdrawal.guarded(user, batch_ids, local_today(unit), write, seen=withdrawal_ack)


def _check_time(unit, day, at):
    """A feeding is entered once it is given: its time today is not later than now on the clock of the unit's site (8-G5: a
    meal entered for 23:59 at noon counted as given, and the fish's fast from it). In the hour the clocks go back a time is
    there twice: its first pass is asked, so a true feeding is never refused."""
    if at is not None and on_clock_or_sooner(datetime.combine(day, at), zone_of(unit.production_department.site)
                                             ) > timezone.now():
        raise ValidationError({'time': _('The time cannot be in the future.')})


def _past_water(user, unit, day, ack, waters=None):
    """The unit's water (meal_water.MealWater) that says do not feed and that the person goes on past (`ack`: its `keys`, as the page
    showed them), or None: it says nothing of the kind, the feeding is of a day gone by, or nobody is at a page (`ack` None). Asked
    first, before every other question, while the tick does not answer all of it. `waters`: read by the round for all its rows."""
    if ack is None or day != local_today(unit):
        return None
    water = (waters if waters is not None else meal_water.of([unit], user)).get(unit.pk)
    if water is None or not water.keys:
        return None
    if not set(water.keys) <= set(ack.split(',')):
        raise ValidationError({'water_ack': water.stops})
    return water


def _not_as_shown(unit, day, target, shown):
    """[the question] of a page whose feedings of the day for these fish, as the person may read them, are not those it showed
    (`shown`: their ids, Answer.shown): somebody recorded or voided one since, so the same meal is not entered by two people; []
    when they are, or when the page showed none (None)."""
    if shown is None:
        return []
    records = read.recorded_on([unit.pk], day).get((unit.pk, target), [])
    if {str(record.pk) for record in records} == shown:
        return []
    site = unit.production_department.site
    return [lambda: _('What is recorded as fed in %(unit)s on %(date)s is no longer what this page showed you. Recorded now: '
                       '%(now)s. Enter only feed that is not among them.') % {
        'unit': unit.code, 'date': shown_date(day), 'now': '; '.join(fed_said(record, site) for record in records) or _('nothing')}]


def _answered(asked, ack):
    """Refuses while `ack` is not the fingerprint of the questions `asked` (farm.stock.unusual), which the refusal carries."""
    if asked and ack != (shown := unusual.fingerprint(asked)):
        refusal = ValidationError({'unusual_ack': [say() for say in asked]})
        refusal.unusual = shown
        raise refusal


def _high_rate(user, unit, day, target, book, ack, limits=None):
    """Q-F5: whether the day's feedings of the target in the unit, the one just saved included (the unit is locked, so
    two feedings of one day take turns; audit F-081), are above the platform owner's limit (%) of the biomass estimated at the start
    of the day (8-G2: the book does not grow between weighings), the estimate whose growth never goes above the ration
    (REVIEW-06-08 M5: read.threshold_of, as the system and of the fish at the start of the day); asked when they are and
    the person has not ticked it (`ack`). `book`: the target's fish of the day (fold.Day). The question's count of
    feeding days fed outside the table is the person's (REVIEW-2 M1 and M2: read.counts_shown).

    Fish whose feeding table gives them a ration that day are asked about at the farm's multiple of it too (core.platform.
    ration_ack_factor): 10 % of a large fish's weight is twelve to twenty of its days' feed, and a 5.9 typed 59 passed under it.
    Without a ration the share of the biomass is all there is to go by. `limits`: (the Threshold, the DayRation) when the caller
    read them (a round, for all its rows at once)."""
    day_kg = FeedingRecord.objects.filter(unit=unit, date=day, target=target).aggregate(total=read.given())['total']
    limit, factor = platform.feeding_ack_percent(), platform.ration_ack_factor()
    threshold, ration = limits if limits is not None else _limits({(unit.pk, target): book}, day)[unit.pk, target]
    biomass_kg = threshold.biomass_kg
    rate = 100 * (day_kg or 0) / biomass_kg
    above = ration is not None and (day_kg or 0) > ration.kg * factor
    if rate <= limit and not above:
        return False
    if ack:
        return True
    if above:
        above = _('%(kilos)s kg fed on %(date)s, this feeding included, is more than %(factor)s times the %(ration)s kg a day the '
                  'feeding table gives the fish in %(unit)s (%(temperature)s). Check the amount, its decimal point and the unit. If so '
                  'much was given, stop feeding, take up what is left and measure the oxygen and the ammonia. Tick the box below to '
                  'record it anyway.') % {
            'kilos': amount(day_kg), 'date': shown_date(day), 'factor': number(factor, 1), 'ration': amount(ration.kg),
            'unit': unit.code, 'temperature': ration.at}
        if rate <= limit:
            raise ValidationError({'high_rate_ack': above})
    # the estimate's own measured point, never "the last weighing" of fish never weighed (read.anchor_of)
    asked = (_(
        '%(kilos)s kg fed on %(date)s, this feeding included, is %(rate)s %% of the %(biomass)s kg estimated in '
        '%(unit)s at the start of that day (%(anchor)s and the growth since); more than %(limit)s %% a day is unusual. '
        'Tick the box below to record it anyway.') if threshold.anchor else _(
        '%(kilos)s kg fed on %(date)s, this feeding included, is %(rate)s %% of the %(biomass)s kg in %(unit)s at the '
        'start of that day; more than %(limit)s %% a day is unusual. Tick the box below to record it anyway.')) % {
        'kilos': amount(day_kg), 'rate': number(rate, 1), 'anchor': threshold.anchor, 'biomass': number(biomass_kg, 1),
        'unit': unit.code, 'date': shown_date(day), 'limit': limit}
    # the estimate's days fed outside the table, as every page that shows it says them (REVIEW-1 of core-fixes-4, L3)
    outside = threshold.outside_said_to(user)
    asked = f'{asked} {outside}.' if outside else asked
    raise ValidationError({'high_rate_ack': [above, asked] if above else asked})


def _limits(fish, day):
    """{(unit id, target): (Threshold, DayRation or None)} of `fish` ({(unit id, target): fold.Day of those fish}) on a day: what the
    question of a high rate is asked against. A walk for each target, whatever the units."""
    found = {}
    for target in {target for _unit_id, target in fish}:
        books = {unit_id: book for (unit_id, of), book in fish.items() if of == target}
        found.update({(unit_id, target): each for unit_id, each in read.thresholds_of(books, day).items()})
    rations = read.day_rations(found, day)
    return {key: (each, rations[key]) for key, each in found.items()}


@dataclass(frozen=True)
class FedRow:
    """A row of a feeding round: what `record_feeding` is told of one unit's fish of one target."""
    unit: Tank
    target: str
    feed: Feed
    amount_kg: Decimal
    notes: str = ''
    ack: bool = False
    answer: unusual.Answer | None = None
    withdrawal_ack: str | None = None
    water_ack: str | None = None


@dataclass(frozen=True)
class Held:
    """What a round does once for all its rows, so that `record_feeding` does it again for none of them: its units and its day,
    and then the rows written, asked of the guard of confidential work (`refuse_withheld`), their fish locked, in the one order,
    those fish on the day (`books`: fold.Day), what the question of a high rate is asked against (`limits`: `_limits`) and what
    the units' water says to who feeds them (`waters`: meal_water.of).
    A row written with it stands inside the round's own medicine-withdrawal guard."""
    units: dict
    books: dict
    limits: dict
    waters: dict


def feeding_key(token, unit, target):
    """The key of one row of a feeding round, as a mortality round's (farm.stock.services.death_key)."""
    return uuid.uuid5(token, f'feeding:{unit.pk}:{target}')


def record_feeding_round(user, *, day, rows, time=None, meals=None, token=None, opened=None, ack=''):
    """What was fed in several units on one day (`rows`: [FedRow], a unit's fish of a target once), a feeding each, together or
    not at all; returns the records. Each is `record_feeding`'s own, with its checks, its questions and their answers, so a round
    says and keeps what the same records made one by one do; `time` (of the last meal) and `meals` are every row's. Every batch
    and unit is locked first, in the one order of every stock and feeding write (`lock_fish`): two rounds, or a round and a
    transfer, take turns. `opened`: the day the page was opened on, asked about once for the round when it is still dated that
    day later; `ack`: the answer.

    Once for the round and not once a row: the guard of confidential work, the locks, the books and the estimates (`Held`), and the
    medicine-withdrawal guard: feed without a medicine holds and frees no fish. With medicated feed among the rows each is written in a guard of its own, so
    its question stands on its row."""
    access.require(user, RECORD)
    if not rows:
        raise ValidationError({NON_FIELD_ERRORS: _('Enter the feed given on at least one row.')})
    if len(rows) > ROUND_ROWS:
        raise ValidationError({NON_FIELD_ERRORS: _('A round takes at most %(rows)d rows.') % {'rows': ROUND_ROWS}})
    if len({(row.unit.pk, row.target) for row in rows}) != len(rows):
        raise ValidationError({NON_FIELD_ERRORS: _('Each unit can be listed once.')})
    ids = {row.unit.pk for row in rows}
    keyed = [(row, feeding_key(token, row.unit, row.target) if token is not None else None) for row in rows]
    with transaction.atomic():
        refuse_withheld(user, ids, dated=(FeedingRecord, day))          # first, as record_feeding does
        units, batch_ids = lock_fish(ids, day)
        prefetch_related_objects(list(units.values()), 'production_department__site')
        for _row, key in keyed:
            done = EntryKey.record_of(key, FeedingRecord) if key is not None else None
            if done is not None:
                raise AlreadyRecorded(done)
        # the round's own day and time: said once, not on every row
        check_date(day, units.values(), also=_medicated_way_out(row.feed for row in rows))
        for unit in units.values():
            _check_time(unit, day, time)
        today = earliest_today(units.values())
        passed = unusual.left_open(day, opened, today)
        _answered(passed, ack)

        def write(held=None):
            def fed(each):
                row, key = each
                answer = replace(row.answer or unusual.Answer(), passed=tuple(passed))
                return record_feeding(user, unit=row.unit, day=day, feed=row.feed, amount_kg=row.amount_kg, time=time, meals=meals,
                                      notes=row.notes, ack=row.ack, target=row.target, token=key,
                                      withdrawal_ack=row.withdrawal_ack, answer=answer, water_ack=row.water_ack, held=held)
            written = write_rows(keyed, fed)
            if held is not None:
                # the rows written, as record_feeding asks of its own; the guard above, asked first, is the same rule of their day
                refuse_withheld(user, ids, [(FeedingRecord, [record.pk for record in written])])
            return written

        if not any(row.withdrawal_ack or row.feed.feed_type == Feed.Type.MEDICATED for row in rows):
            books = read.books_on(ids, day)
            limits = _limits({(row.unit.pk, row.target): fish for row in rows
                              if (fish := books[row.unit.pk].of(row.target)).has_fish}, day)
            waters = meal_water.of({unit for row in rows if row.water_ack is not None and day == local_today(unit := units[row.unit.pk])}, user)
            try:
                return withdrawal.guarded(user, batch_ids, today, lambda: write(Held(units, books, limits, waters)))
            except withdrawal.WithdrawalChanged:            # the feed was made medicated since the page was drawn
                pass
        return write()


def void_feeding(user, record, reason, withdrawal_ack=None):
    """The undo, as for a stock operation: the record stops counting, with its reason, within the
    backdating window. It moves no fish; a medicated feeding's void can free fish its withdrawal holds, so it goes
    through the withdrawal guard."""
    access.require(user, VOID)
    with transaction.atomic():
        found = FeedingRecord.all_objects.select_related('unit').get(pk=record.pk)
        refuse_withheld(user, [found.unit_id], [(FeedingRecord, [found.pk])])
        _unit, batch_ids = _lock_fish(found.unit, found.date)

        def write():
            current = (FeedingRecord.all_objects.select_for_update(of=('self',))
                       .select_related('unit__production_department__site', 'feed').get(pk=record.pk))
            voided(user, current, reason, sites_of([current.unit]), label(current))
            return current

        return withdrawal.guarded(user, batch_ids, local_today(found.unit), write, seen=withdrawal_ack)


def _lock_fish(unit, day):
    """Locks the batches with fish in the unit on the feeding's day, then the unit, as a stock operation locks them
    (batches, then units), so a feeding and a harvest of the same fish take turns; returns (the unit, the batch ids):
    the fish a medicated feeding holds, which the withdrawal guard works the withdrawals of."""
    units, batch_ids = lock_fish([unit.pk], day)
    return units[unit.pk], batch_ids
