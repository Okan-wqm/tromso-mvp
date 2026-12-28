"""The one write path of the feeding records (feeding-records §4.3). Recording and voiding a feeding go
through here, each in one transaction, with the stock's own rules where they are the same: the unit is
locked as the stock service locks it (so a feeding and a harvest of one unit take turns), the farm's
dates (farm/stock/dates.py), the form's token, and one void for every daily record
(farm.stock.services.voided).

A failure raises ValidationError (a dict of field to message: 'unit', 'date', 'feed', 'feeder', 'target',
'amount_kg', 'meals', 'time' (later than now; a fast's first day needs the last meal's time), 'high_rate_ack', 'reason' or
NON_FIELD_ERRORS) and nothing is written."""
from datetime import datetime

from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _, gettext_lazy

from core import access, audit, platform
from core.dates import on_clock_or_sooner
from core.models import EntryKey
from farm.handling import fasting
from farm.health import withdrawal
from farm.models import Feed, FeedingRecord
from farm.models.feeding import FeedTarget
from farm.models.site import zone_of
from farm.stock.dates import check_date, local_today, shown_date, sites_of
from farm.stock.services import AlreadyRecorded, lock_fish, refuse_withheld, voided
from farm.templatetags.feeding import amount
from farm.templatetags.stock import number

from . import read

# The fields the activity log shows for a feeding.
LOGGED = ['unit', 'date', 'time', 'feed', 'target', 'amount_kg', 'meals', 'feeder', 'notes']


def label(record):
    """How the activity log names a feeding: what, where, when, how much and which feed, so a search
    for the unit's or the feed's code finds it. In English, like every log row, whoever records it."""
    return (f'{audit.english(gettext_lazy("Feeding"))} · {record.unit.code} · {record.date.isoformat()} · '
            f'{record.amount_kg.normalize():f} kg · {record.feed.code}')


# Who may read the feedings, record one and void one (the pages and the readers ask the same); asked here too (the data-layering audit, L-6).
VIEW, RECORD, VOID = 'farm.view_feedingrecord', 'farm.add_feedingrecord', 'farm.delete_feedingrecord'


def record_feeding(user, *, unit, day, feed, amount_kg, time=None, meals=None, feeder=None, notes='', ack=False,
                   target=FeedTarget.PRODUCTION, token=None, withdrawal_ack=None, replaces=None):
    """Feed given to `unit` on `day`, for its production fish or for the cleaner fish beside them (`target`, D-1).
    It needs fish of its target in the unit at the start or the end of that day (the stock ledger), a feed that is
    active, and, above the platform owner's limit (core.platform.feeding_ack_percent) of their biomass estimated at the start of the
    day (8-G2; capped by the ration, REVIEW-06-08 M5), the person's acknowledgement (stored on the record; owner decision Q-F5): a kilo typed for a gram is
    caught here, a hatchery's fry may well be fed more. On the first day
    of a fast that starts inside it, a feeding needs its time, the last meal's, from which the fast is counted (the
    owner's decision of 2026-12-06; here, so every way in obeys it: the dialog shows the refusal on its field).
    `replaces`: the voided record it is entered again in place of, once; on its day in its unit it keeps that one's
    place in the store's book (`placed_by`), and one written before farm 0063, its time the same, is drawn where it
    was, before its day's counts (its mark, `legacy`: R4-M1 of REVIEW-4)."""
    access.require(user, RECORD)
    with transaction.atomic():
        # first, before anything of the day is read: "… holds no fish on …" and the fast's time of a day inside a cell
        # the person may not read are the cell's (core-fixes-6 A1)
        refuse_withheld(user, [unit.pk], dated=(FeedingRecord, day))
        unit, batch_ids = _lock_fish(unit, day)
        if token is not None:
            done = EntryKey.record_of(token, FeedingRecord)
            if done is not None:
                raise AlreadyRecorded(done)
        if unit.is_deleted:
            raise ValidationError({'unit': _('%(unit)s is deleted.') % {'unit': unit.code}})
        check_date(day, [unit])
        _check_time(unit, day, time)
        feed = Feed.all_objects.get(pk=feed.pk)
        if feed.is_deleted or feed.status != Feed.Status.ACTIVE:
            raise ValidationError({'feed': _('%(feed)s is %(status)s: a new feeding takes an active feed.') % {
                'feed': feed, 'status': _('deleted') if feed.is_deleted else str(feed.get_status_display()).lower()}})
        book = read.book_on(unit, day).of(target)
        if not book.has_fish:
            text = (_('%(unit)s holds no cleaner fish on %(date)s.') if target == FeedTarget.CLEANER_FISH
                    else _('%(unit)s holds no fish on %(date)s.'))
            raise ValidationError({'target' if read.book_on(unit, day).has_fish else 'date': text % {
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
        record = FeedingRecord(unit=unit, date=day, time=time, feed=feed, target=target, amount_kg=amount_kg,
                               meals=meals, feeder=feeder, notes=notes, created_by=user, updated_by=user)
        record.full_clean()

        def write():
            saved = FeedingRecord(unit=unit, date=day, time=time, feed=feed, target=target, amount_kg=amount_kg,
                                  meals=meals, feeder=feeder, notes=notes, created_by=user, updated_by=user,
                                  replaces=replaces, placed_by=placed_by, legacy=legacy)
            saved.save()
            refuse_withheld(user, [unit.pk], [(FeedingRecord, [saved.pk])])
            # Q-F5 reads the estimate of the day: only once the guard of the record just written has passed (REVIEW-2
            # H1: a feeding dated inside a confidential cell the person may not read, in a unit open today, is refused
            # there, never asked first with the cell's biomass of that day)
            if _high_rate(user, unit, day, target, book, ack):
                saved.high_rate_ack = True
                saved.save(update_fields=['high_rate_ack'])
            if token is not None:
                EntryKey.note(token, saved)
            with audit.source_language():
                names = [*LOGGED, *(['high_rate_ack'] if saved.high_rate_ack else [])]
                audit.record_create(user, saved, audit.snapshot(saved, names), label=label(saved))
            return saved

        # A medicated feeding no in-feed treatment covers holds the fish (withdrawal rule 6): through the guard.
        return withdrawal.guarded(user, batch_ids, local_today(unit), write, seen=withdrawal_ack)


def _check_time(unit, day, at):
    """A feeding is entered once it is given: its time today is not later than now on the clock of the unit's site (8-G5: a
    meal entered for 23:59 at noon counted as given, and the fish's fast from it). In the hour the clocks go back a time is
    there twice: its first pass is asked, so a true feeding is never refused."""
    if at is not None and on_clock_or_sooner(datetime.combine(day, at), zone_of(unit.production_department.site)
                                             ) > timezone.now():
        raise ValidationError({'time': _('The time cannot be in the future.')})


def _high_rate(user, unit, day, target, book, ack):
    """Q-F5: whether the day's feedings of the target in the unit, the one just saved included (the unit is locked, so
    two feedings of one day take turns; audit F-081), are above the platform owner's limit (%) of the biomass estimated at the start
    of the day (8-G2: the book does not grow between weighings), the estimate whose growth never goes above the ration
    (REVIEW-06-08 M5: read.threshold_of, as the system and of the fish at the start of the day); asked when they are and
    the person has not ticked it (`ack`). `book`: the target's fish of the day (fold.Day). The question's count of
    feeding days fed outside the table is the person's (REVIEW-2 M1 and M2: read.counts_shown)."""
    day_kg = FeedingRecord.objects.filter(unit=unit, date=day, target=target).aggregate(total=read.given())['total']
    threshold = read.threshold_of(unit, day, book)
    biomass_kg = threshold.biomass_kg
    rate = 100 * (day_kg or 0) / biomass_kg
    limit = platform.feeding_ack_percent()
    if rate <= limit:
        return False
    if ack:
        return True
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
    raise ValidationError({'high_rate_ack': f'{asked} {outside}.' if outside else asked})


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
