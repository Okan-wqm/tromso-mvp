"""The one write path of the stock (stock-db §6.4). Every operation is one function here, and each
goes through `_commit`, the only code that writes StockOperation and StockMovement rows and the only
code that changes a unit's status for stock reasons. In one transaction it:

1. locks the batches, then the units, each in primary-key order (the same order everywhere, so two
   writers never deadlock, and two writers of the same unit or batch take turns); a harvest locks every batch in
   its unit, not only the one it names (`_locked_for`: a medicine withdrawal is the unit's); then the production
   departments and the sites of every unit it touches (`_places_locked`), so a site's close and an arrival onto
   it take turns, and a unit's status saved after (Tank._lock_place) takes no place lock above one it holds;
2. refuses a form sent twice (its token), and checks what needs no folding: the date (not in the
   future, at most the correction window back, in the farm's own time zone; not before the batch was
   stocked), live units and batches, units that may take fish (owner decision Q5), species that may
   be stocked;
3. writes the operation and its lines;
4. folds every batch the operation touches, and every batch that was ever in its units, from the
   first line, and checks the whole timeline, not only today: no share ever below 0 fish, a weighing
   only where there are fish, no fish left where a later grading weighed them all or a later harvest
   emptied the unit (fold.unsettled), one species per unit (owner decision Q1; on a sea site cleaner fish may join
   its production species, D-1), and every feeding recorded in its units from its date on still finds fish
   of its target there at the start or the end of its day (the feeding records, farm/feeding), as every
   treatment on its first day and every sea-lice count (production fish) on its day (the health records,
   farm/health). A backdated operation is placed where it belongs and accepted only if every later day
   stays valid;
5. asks two questions (`_questions`), each answered by a box of its own, stored on the operation: the capacity of
   the units, by their production fish (cleaner fish are not in it, D-2): above the max biomass only with the
   person's acknowledgement (owner decision Q4); and their sizes: lots of one species further apart in weight than
   the species' size limit (Species.max_weight_ratio, Setup › Species; none: no check; farm/stock/sizes.py, which
   keeps a grading's size classes of one batch apart) only with an acknowledgement of their own (the owner,
   2026-11-09: fish of very different weights of the same species must not be in the same tank). They are asked of
   the units the operation brings fish into, as it leaves them, and of every later day: the timeline with the
   operation is folded against the timeline without it, and a unit over its capacity, or a mix, that appears on a
   day from the operation's date on because of it is asked about too (a backdated stocking before a later one). A
   void asks exactly the same of the fish it brings back, at the voided operation's own moment (7-G10: `entering` is
   the one source of the fish a change brings into a unit), its answer kept in its log entry;
6. moves the unit statuses that follow the fish (a unit going from empty to stocked, or back), and
   writes the activity log.

A failure raises ValidationError (a dict of field to message, the field names below) and nothing is
written. A void is the undo: steps 1, 4 and 6 with the operation left out; it fails, naming the
operation (or the feeding) that depends on it, when later operations need its fish. `voided` is the
one void of the farm's daily records, a stock operation's and a feeding's.

Fields the errors are reported on: 'date', 'count', 'unit', 'batch', 'species', 'provenance', 'notes',
'avg_weight_g', 'measured_weight_kg', 'destinations', 'over_capacity_ack', 'size_mix_ack', 'water_type_ack', 'unusual_ack',
'handling_ack', 'facility', 'transport', 'vessel', 'plan_item', 'health_event', 'cause', 'destination', 'reason', 'replaces' and NON_FIELD_ERRORS.

A harvest, a transfer and a grading run the handling check (farm/handling/check.py) after the locks: a
medicine withdrawal in force (a harvest only) or too short a fast is a warning, and the person goes on by acknowledging the
warnings they were shown (stored, one row each, and the operation's log entry is critical; owner decision:
warn, never block). A harvest names where the fish went (HarvestRecord); a harvest or transfer recorded from
a plan links it, in the same transaction. A mortality or a cull may name the health event its fish died or
were culled under (a live event of the unit's site that covers the unit and is not dated after the
operation).

Operations: a stocking (a new batch into one or several units), an opening balance (a stocking of fish the farm already
had when it started using the platform: the platform owner's, its batch's stocking date the real one beyond the correction
window, OpeningBalance), a mortality, a cull, a weighing, a
transfer (out of one unit into one or several: a split is a transfer into several), a grading (a
transfer whose fish are weighed per size class, the fish that stay weighed too), a harvest, a delivery of live
fish out of the company (with who received them, DeliveryRecord), an escape (a count adjustment with its cause,
EscapeRecord) and a count correction (a count adjustment of the reason count_correction, fewer or more fish than the
book with the reason the person gives: REVIEW-06-08 M3); each is voidable."""
import contextlib
import uuid
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, ROUND_UP, Decimal
from functools import partial

from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.template.defaultfilters import floatformat
from django.utils.translation import gettext as _, gettext_lazy, gettext_noop

from core import access, atomic, audit, platform, sealing
from core.already import AlreadyRecorded
from core.codes import next_code
from core.confirmed import ChangedMeanwhile, changed_meanwhile, unchanged
from core.models import AuditLog, EntryKey
from core.text import lower
from farm import words
from farm.feeding import read as feeding_read
from farm.feeding.fold import walk
from farm.feeding.projection import outside_said
from farm.handling import check, fasting
from farm.health import arrival, courses, followed, read as health_read, withdrawal
from farm.models import (
    Batch, DeliveryRecord, EscapeRecord, FeedingRecord, HandlingPlanItem, HarvestRecord, HealthEvent, LiceCount,
    OpeningBalance, ProductionDepartment, Site, Species, StockMovement, StockOperation, System, Tank, Treatment,
)
from farm.models.handling import KIND_OF_OPERATION, AcknowledgedWarning
from farm.models.harvest import FULFILLED_BY, NOT_FOR_FOOD, HarvestPurpose, needs_facility
from farm.models.stock import (
    ARRIVAL_STATUSES, CLEANER_CULL_REASONS, MOVING_OPERATIONS, PLACING_OPERATIONS, PRODUCTION_CULL_REASONS,
    PROVENANCE_OF_ORIGIN, REASONS, WITH_MEDICINE, AdjustmentReason, CullMethod, CullReason, MedicineBefore, MovementKind, OperationKind,
    TransferReason, WeightSource,
)
from farm.models.tank import NEEDS_NO_FISH, on_a_site
from farm.templatetags.stock import number, times

from . import at_sea, loops, raised, read, unusual
# The farm's dates are one rule for every daily record; services.local_today and the others stay here.
from .dates import (  # noqa: F401
    check_date, earliest, earliest_today, local_today, opening_way_out, shown_date, site_earliest, sites_of, too_old,
)
from .fold import StockError, fold, unsettled, unsettled_of
from .sizes import Lots, size_mixes

Status = Tank.Status
GRAMS = Decimal('0.0001')
# A batch may be stocked with a species the farm grows or tries out (the Species tab's rule).
STOCKABLE_SPECIES = (Species.Status.ACTIVE, Species.Status.EXPERIMENTAL)
# What emptying a unit makes of its status (stock-db §6.6); a status not listed stays.
EMPTIED = {Status.ACTIVE: Status.FALLOW, Status.HARVESTING: Status.CLEANING, Status.QUARANTINE: Status.CLEANING}
# The batch fields the activity log shows for a new batch.
BATCH_FIELDS = ['code', 'name', 'species', 'input_stage', 'origin', 'provenance', 'supplier', 'supplier_batch_ref',
                'strain', 'year_class', 'medicine_before', 'input_date', 'expected_harvest_date', 'notes']
# ... and those put right on the batch itself (`correct_batch`, which also answers `medicine_before`); the others are the stocking's own.
CORRECTED_FIELDS = ['name', 'supplier', 'supplier_batch_ref', 'strain', 'provenance', 'year_class', 'expected_harvest_date',
                    'notes']


@dataclass
class Entry:
    """A line to write. `batch` is None on the lines of a new batch's input until _commit creates it."""
    unit: Tank
    batch: Batch
    kind: str
    count_delta: int
    avg_weight_g: Decimal = None
    measured_weight_kg: Decimal = None
    pair: int = None
    reason: str = ''
    size_class: str = ''
    sample_count: int = None
    sample_weight_kg: Decimal = None
    weight_source: object = None      # a weighing's (farm.WeightSource); None: a sample weighed by hand


@dataclass
class NewBatch:
    fields: dict = field(default_factory=dict)
    input_date: object = None          # the stocking date when it is not the operation's (an opening balance)
    given: dict = field(default_factory=dict)       # medicine before the fish came (farm.health.arrival.write)


# ---- the one write path --------------------------------------------------------------------------
def locked(model, pks, no_key=False):
    """The rows, locked for this transaction in primary-key order, deleted ones included (a feeding
    locks its unit the same way, so a feeding and a stock operation of one unit take turns). `no_key`: FOR NO KEY
    UPDATE, which an UPDATE of the row's columns waits for and a row that only names it (its foreign-key check, FOR
    KEY SHARE) does not. Taken as stored, whoever writes: read through the sealed managers as the person, a batch hidden
    from them (fish moved out of a trial's cell, a batch a withdrawal reaches there) was not locked, and their write and
    a write of the trial's team on those fish did not take turns (REVIEW-1 of core-fixes-6a, its fix-round check)."""
    with sealing.system('the locks: the rows a write takes in turn, as stored'):
        return model.all_objects.select_for_update(of=('self',), no_key=no_key).filter(pk__in=pks).order_by(
            'pk').in_bulk()


def lock_fish(unit_ids, first=None, also=()):
    """Locks the fish a write about `unit_ids` from the day `first` on (None: of any day) can reach, in the order a
    stock operation locks them (batches, in one statement in primary-key order, then units), and returns ({unit id:
    unit}, the ids of the batches in the units): the fish the withdrawal guard works the withdrawals of (fish that
    were in a unit at any moment of a day, as the withdrawal asks: Presence.during_between, review F-03). `also`:
    batches locked with them whether or not they are found there (an operation's own); a function that says them is asked
    again under the units' locks, as where the fish are is.

    **What is locked is every batch whose medicine withdrawal the write can change** (flow fault S-03; `_reach`): a
    withdrawal holds the fish that shared a unit with held fish wherever they went, so a move of held fish into T-02
    changes the withdrawal of a batch that was in T-02 and is harvested from T-03 at that moment. Both writes take
    that batch's lock, in the same order, so they take turns and the later one sees the earlier (review of S-03, F-2;
    `farm/tests/test_withdrawal_locks.py`, two real transactions). It is bounded by the time a hold is in force and
    by the day of the write, never by the farm's history (F-3).

    Which batches those are is read before the units are locked and read again after: one that came into reach in
    between is locked too (cross-review 2, 7). That late lock is the one taken
    after a unit's: the operation that brought the batch has committed (it is read), so only an operation begun since,
    holding the batch and waiting for one of these units, can cross it; the database sees that deadlock and fails one of
    the two whole, nothing written, and the person sends it again (cross-review 3, 5).

    Which fish those are is read as stored, whoever writes: read as the person, the fish of a trial's tank or a batch
    hidden from them were neither locked nor asked of the withdrawal guard (the 6a fix-round check; core-fixes-6a-2)."""
    def present():
        with sealing.system('the fish a write reaches: locked and asked of the withdrawal guard as stored'):
            presence = read.Presence.of_units(unit_ids, since=first)
        return {batch_id for unit_id in unit_ids for batch_id in presence.batches.get(unit_id, ())
                if first is None or presence.during_between(unit_id, batch_id, first, date.max)}

    read.read_anew()
    others = also if callable(also) else lambda: also
    here = present() | set(others())
    batch_ids = _reach(unit_ids, here, first)
    locked(Batch, batch_ids)
    units = locked(Tank, set(unit_ids))
    again = present() | set(others())
    arrived = _reach(unit_ids, again, first) - batch_ids
    if arrived:
        locked(Batch, arrived)
    return units, here | again


def _reach(unit_ids, batch_ids, first):
    """`batch_ids` (the fish in `unit_ids` from `first` on, and an operation's own) and every batch whose withdrawal a
    write about them can change: the batches their fish can have reached since that day (read.Spans.downstream: a move
    joins the fish of its units, and what joined them since), and the batches the withdrawals of these fish hold
    (farm.health.withdrawal.held_with: a course, a sample or a medicine's row changes the end of every lot its
    withdrawal holds, wherever those fish are)."""
    found = read.Spans()
    return (set(batch_ids) | found.downstream(unit_ids, first)
            | withdrawal.held_with(batch_ids, first, found))


def _locked_for(kind, day, batch_ids, unit_ids):
    """Step 1: ({batch id: batch}, {unit id: unit}) of an operation, locked: the batches, then the units, each in
    primary-key order. Every operation locks the fish it can reach as a treatment locks its fish (`lock_fish`): the
    batches in its units from its day on (a harvest is held by the withdrawal of EVERY batch in its unit, whichever
    batch it names: farm/handling/check.py, flow fault S-02) and the batches whose withdrawal it can change (a move
    joins fish, S-03). So a harvest and a write that creates, lengthens or carries a withdrawal to any of them take
    turns, and the later one sees the earlier. Only the operation's own batches are returned to be written; `sharing`
    is the ids of every batch in its units from its day on (its own among them): the fish the withdrawal guard is
    asked of, so that a batch stocked or moved in beside held fish is seen (the new batch has no id yet)."""
    units, sharing = lock_fish(unit_ids, day, also=batch_ids)
    return locked(Batch, batch_ids), units, sharing


def _places_locked(units):
    """Step 1, last: the systems with a max biomass over the units the operation touches (two arrivals in two units of one
    loop are asked one after the other: XCK-2), their production departments, then the sites, locked in
    primary-key order (the LOCK ORDER of core.softdelete: the fish, then the place going up); returns {site id: site}
    as it stands now. A site's close waits for an arrival being recorded, and the arrival reads the site's status after
    any close that came first (review 1 of core-fixes-1, L5: read before the lock, a site closed meanwhile took the
    fish). A unit whose status follows its fish is saved afterwards (`_follow_status`; Tank._lock_place locks its place
    again): every place is held by then, so no lock is taken above one held (L2 of REVIEW-1 of core-fixes-3: a move that
    emptied its source locked that source's department after the destination's site, and two opposite moves could
    cross). FOR NO KEY UPDATE (H2-6, REVIEW-2 of core-fixes-3): a close, an edit or a delete of the place (an UPDATE of
    its columns) still waits, and a row that only names it (an alarm, a health event, a device) is written meanwhile."""
    locked(System, {system.pk for system in loops.limited(unit.pk for unit in units)}, no_key=True)
    departments = locked(ProductionDepartment, {unit.production_department_id for unit in units
                                                if unit.production_department_id}, no_key=True)
    return locked(Site, {department.site_id for department in departments.values() if department.site_id},
                  no_key=True)


@dataclass(frozen=True)
class Held:
    """What a round did once for all its rows, so that `_commit` does it again for none of them: its units asked of the guard of
    confidential work (`refuse_withheld`), its fish and its places locked, in the one order, and read, and what its dead are asked
    about by (raised.Asked). A row written with it stands inside the round's own medicine-withdrawal guard (`record_mortality_round`)."""
    batches: dict
    units: dict
    sites: dict
    rise: object = None

    def of(self, entries):
        """({batch id: batch}, {unit id: unit}) of these entries."""
        return ({entry.batch.pk: self.batches[entry.batch.pk] for entry in entries},
                {entry.unit.pk: self.units[entry.unit.pk] for entry in entries})


def refuse_withheld(user, units, written=(), message=None, dated=None, own=False):
    """THE guard of every stock, feeding, health and assignment write (`_commit`, `void`, farm.feeding.services,
    farm.feeding.assignments, farm.health.services; sealing-hotfix REVIEW-1 M-2, core-fixes-4 REVIEW-1 L10, core-fixes-6
    A1): `user` writes nothing into a unit whose fish data they may not read today (read.withheld: a tank in a
    confidential cell of which they hold the water or the systems, or nothing), no row dated where they could not read
    it (`dated`: (model, day) of the rows the write is about to make on `units`, a day or (first, last) for a model that
    spans days; sealing.hidden_places), and no row they could not read (`written`: [(model, ids)] of the rows just written
    or about to be voided), whatever a form offers; the unit is in work whose fish are its team's. Asked FIRST, before
    anything of the write's day is read: a write dated inside a past cell, on a unit open today, was answered from the
    system's book of that day ("Only 95 fish of …", "… holds no fish on …", the fast and the withdrawal of that day)
    before any guard (core-fixes-5's fix round, HIGH); now it is refused here, with nothing of that day. A span is asked
    up to each unit's today, and a day after it is not asked at all: a cell booked ahead is no write's to tell (the day
    itself is refused as in the future by the write's own date check; a span's rows are hidden by the seal once they lie
    in it). Read as `user` (their Reach, one statement: nothing more for a person from whom nothing is hidden). `message`:
    what the refusal says, the stock's and the feeding's unless given.

    `units`: the ids of the units the write names (a unit row is taken by its id), read HERE as stored: a list or a query
    made through a sealed manager as the person writing leaves out the very units in confidential work the guard is
    for, and the guard then passed (REVIEW-1 of core-fixes-6a, M1: a void of a course given before a trial on a unit in
    it today, a whole batch's assignment). A query, or a list of units, is refused outright (TypeError, whoever writes:
    a list made through a sealed manager would pass silently, the 6a fix-round check); the callers pass ids read as
    stored, or the ids of the units a write names.

    `own` (with `dated`): the model is also sealed with its parents (`via`: a plan's batch and destination), which the
    write chose among what its writer may see (a form's choices, read through the sealed managers): the day is asked of
    the row's own unit and day (sealing.hidden_places, `own`)."""
    if isinstance(units, models.QuerySet):
        raise TypeError('refuse_withheld takes unit ids: a query is read as the person and leaves out a hidden unit')
    units = list(units)
    if any(isinstance(unit, models.Model) for unit in units):
        raise TypeError('refuse_withheld takes unit ids: a list of units made as the person leaves out a hidden unit')
    ids = set(units)
    with sealing.as_viewer(user):
        if not any(sealing.reach().hidden.values()):
            return
    with sealing.system('the write guard: the units a write names, as stored'):
        units = list(Tank.all_objects.select_related('production_department__site').filter(pk__in=ids))
    with sealing.as_viewer(user):
        if read.withheld(units) or _hidden_day(units, dated, own) or any(sealing.hidden_among(model, ids)
                                                                          for model, ids in written):
            raise ValidationError({NON_FIELD_ERRORS: [message or GUARD]})


# What the guard says (refuse_withheld): nothing of the record's day, its fish or its work.
GUARD = gettext_lazy('A unit of this record is in confidential work whose fish data is not shared with you: you cannot record '
                     'or void its stock or its feeding.')


def _hidden_day(units, dated, own=False):
    """Whether a row of `dated` (model, day or (first, last)) on any of `units` would be hidden from the person looking
    (sealing.hidden_places; `own`: its own unit and day, refuse_withheld), a span cut at each unit's today."""
    if dated is None:
        return False
    model, day = dated
    places = []
    for unit in units:
        if isinstance(day, tuple):
            first, last = day
            today = local_today(unit)
            if first is not None and first > today:
                continue                                # wholly ahead: nothing of it is a fact yet
            places.append((unit.pk, (first, today if last is None or last > today else last)))
        elif day <= local_today(unit):
            places.append((unit.pk, day))                 # a day ahead: refused as in the future, never told a booking
    return bool(places) and bool(sealing.hidden_places(model, places, own=own))


def _already(token):
    if token is not None:
        done = EntryKey.record_of(token, StockOperation)
        if done is not None:
            raise AlreadyRecorded(done)


def _commit(user, kind, day, entries, *, notes='', ack=False, size_mix_ack=False, water_type_ack=False, fallow_ack=False,
            token=None, new_batch=None, handling_ack=None, harvest=None, plan_item=None, health_event=None, escape=None,
            delivery=None, withdrawal_ack=None, opening=None, large_count_ack=False, listed_disease_ack=False,
            mattilsynet_permission='', infection_ack=False, replaces=None, answer=None, held=None, course=None, cull=None):
    """Writes an operation and its lines (see the module's docstring); returns the operation. A harvest is
    checked for a medicine withdrawal, and a harvest, transfer or grading for the fast, first (`handling_ack` is the
    fingerprint of the warnings the person went on past); a harvest writes its record (`harvest`: its
    facility, transport and vessel); `plan_item` is the planned harvest or transport it fulfils; a mortality
    or cull may name its `health_event` and a cull how its fish were killed (`cull`: the operation's cull fields); an escape (a count adjustment) writes its `escape` record and a delivery
    its `delivery` record, the way a harvest writes its own; an opening balance (a stocking) its `opening` record.
    `ack` and `size_mix_ack` are the person's ticks of the two questions of step 5 (too many fish for the unit or its
    system, batches of different sizes), `water_type_ack` of the water a species is not marked for (`_other_water`) and
    `fallow_ack` of a site at sea stocked before its fallow is over (`_fallow_questions`): a tick not needed is not
    stored; `large_count_ack`, of a recount that finds more than the farm's share of the book
    (`_check_count_corrections`); `listed_disease_ack`, of fish taken into a site or out of one where a listed
    disease is suspected or confirmed (`_listed_disease`), with Mattilsynet's permission as the person gave it.
    `infection_ack`: of fish that leave a unit with an open infectious disease or come into one (`_infected`).
    `replaces`: the voided operation it is entered again in place of (`_entered_again`). `answer`: what the person at a
    dialog answered to the figures that look typed wrong (unusual.py: asked, never refused); None: no person, nothing
    asked. `course`: what they say of a course their move crosses (courses.Answer: whether it goes on where the fish come to,
    and by whom), asked of a person in the same way. `held`: what a round of many such records did once for all of them (`Held`). A count adjustment is an escape
    with its record or a count correction without one, never anything else (`_check_adjustment`)."""
    _check_adjustment(kind, entries, escape)
    with transaction.atomic():
        if held is None:
            # first, before anything of the day is read (core-fixes-6 A1)
            refuse_withheld(user, {entry.unit.pk for entry in entries}, dated=(StockMovement, day))
            batches, units, sharing = _locked_for(kind, day,
                                                  {entry.batch.pk for entry in entries if entry.batch is not None},
                                                  {entry.unit.pk for entry in entries})
            sites = _places_locked(units.values())
        else:
            (batches, units), sites = held.of(entries), held.sites
        _already(token)
        replaces, place = _entered_again(user, replaces, kind, day, opening=opening is not None, escape=escape is not None)
        _check_static(kind, day, entries, batches, units, new_batch, opening, sites)
        if health_event is not None:
            _check_event(health_event, day, units.values())
        diseased = _listed_disease(kind, day, entries, units, opening)
        with sealing.as_viewer(user):
            stopped = [health_read.movement_warning(event) for event in diseased]
        infected = _infected(user, kind, day, entries, units, opening, diseased)
        assessment = _handling(user, kind, day, entries, batches, units, handling_ack, plan_item, harvest)
        asked_first = {name: said for name, said, ticked in (('listed_disease_ack', stopped, listed_disease_ack),
                                                             ('infection_ack', [each.said for each in infected], infection_ack))
                       if said and not ticked}
        if asked_first:
            raise ValidationError(asked_first)

        def write(batches):
            before = read.unit_counts(list(units))
            looks_wrong = [] if answer is None else unusual.questions(
                kind, day, entries, answer, earliest_today(units.values()),
                species=new_batch.fields['species'] if new_batch is not None else None, by=user, place=place,
                rise=held.rise if held is not None else None)
            if new_batch is not None:
                stocked = new_batch.input_date or day
                batch = Batch(**new_batch.fields, code=next_code(Batch, f'B-{stocked.year}-'), input_date=stocked,
                              created_by=user, updated_by=user)
                batch.full_clean(exclude=['code'])
                batch.save()
                batches[batch.pk] = batch
                for entry in entries:
                    entry.batch = batch
            operation = StockOperation.objects.create(
                kind=kind, date=day, notes=notes, health_event=health_event, listed_disease_ack=bool(stopped),
                mattilsynet_permission=(mattilsynet_permission or '').strip() if stopped else '', infection_ack=bool(infected),
                replaces=replaces,
                place=place, created_by=user, updated_by=user, **(cull or {}))
            if opening is not None:             # before the questions: they read its fish from the day they were stocked
                if kind != OperationKind.INPUT:
                    raise ValueError('An opening balance is a stocking.')
                record = OpeningBalance(operation=operation, **opening)
                record.full_clean()
                record.save(force_insert=True)      # its key is the operation's: a plain save tries an UPDATE first
            if token is not None:
                EntryKey.note(token, operation)
            # every weighing line says how it was measured: by hand unless the entry names another source
            manual = WeightSource.manual() if any(entry.kind == MovementKind.WEIGHING and entry.weight_source is None
                                                  for entry in entries) else None
            # the status each unit is moved from by this operation (`_follow_status`), kept on its first line there
            fish_in = Counter()
            for entry in entries:
                fish_in[entry.unit.pk] += entry.count_delta
            left = {pk: (unit.status, unit.status_reason) for pk, unit in units.items()
                    if _moved_to(unit, before.get(pk, 0), before.get(pk, 0) + fish_in[pk]) is not None}
            stands = [left.pop(entry.unit.pk, ('', '')) for entry in entries]
            written = StockMovement.objects.bulk_create([
                StockMovement(operation=operation, batch=batches[entry.batch.pk], unit=units[entry.unit.pk],
                              kind=entry.kind, count_delta=entry.count_delta, avg_weight_g=entry.avg_weight_g,
                              measured_weight_kg=entry.measured_weight_kg, pair=entry.pair, reason=entry.reason,
                              size_class=entry.size_class, sample_count=entry.sample_count,
                              sample_weight_kg=entry.sample_weight_kg,
                              weight_source=(entry.weight_source or manual) if entry.kind == MovementKind.WEIGHING
                              else None, status_before=status, status_reason_before=reason)
                for entry, (status, reason) in zip(entries, stands)])
            refuse_withheld(user, list(units), [(StockMovement, [line.pk for line in written])])
            # A recount's own checks read the book of its day: only once the guard of rows dated inside a cell has passed
            # (REVIEW-2 H1), on the book without it
            large = _check_count_corrections(day, entries, large_count_ack, operation.pk, place)
            if new_batch is not None:
                # Logged once its lines exist: the entry is stamped with the works its lines lie in (core.audit.stamp; a
                # batch is sealed with its lines), so a batch stocked into a sealed tank never moves an outsider's token.
                with audit.source_language():
                    audit.record_create(user, batch, audit.snapshot(batch, BATCH_FIELDS))
                arrival.write(user, batch, list(units.values()), day, batch.medicine_before, **new_batch.given)
            over, mixed = _check_timeline(user, operation, batches, units, entries)
            waters = _other_water(kind, entries, batches, units)
            fallow = _fallow_questions(kind, operation, entries, units)
            crossed = courses.asked(kind, day, entries, units)
            said_of_course = course is not None and course.goes_on is not None
            shown = unusual.fingerprint(looks_wrong)
            asked = {name: messages for name, messages, ticked in (
                ('over_capacity_ack', _asked(over, user), ack), ('size_mix_ack', _asked(mixed, user), size_mix_ack),
                ('water_type_ack', waters, water_type_ack), ('fallow_ack', _asked(fallow, user), fallow_ack),
                ('course_goes_on', [each.message() for each in crossed], answer is None or said_of_course),
                ('unusual_ack', [say() for say in looks_wrong], answer is not None and answer.ack == shown))
                     if messages and not ticked}
            if asked:
                refusal = ValidationError(asked)
                refusal.unusual = shown              # what the box ticks: these questions and no other
                raise refusal
            operation.over_capacity_ack, operation.size_mix_ack = bool(over), bool(mixed)
            operation.water_type_ack, operation.fallow_ack = bool(waters), bool(fallow)
            if over or mixed or waters or fallow:
                operation.save(update_fields=['over_capacity_ack', 'size_mix_ack', 'water_type_ack', 'fallow_ack'])
            if (harvest is not None) != (kind == OperationKind.HARVEST):
                raise ValueError('A harvest, and only a harvest, writes a harvest record.')
            if harvest is not None:
                record = HarvestRecord(operation=operation, **harvest)
                record.full_clean()
                record.save(force_insert=True)
            escaped = kind == OperationKind.ADJUSTMENT and {entry.reason for entry in entries} == {AdjustmentReason.ESCAPE}
            for given, model, wanted in ((escape, EscapeRecord, escaped),
                                         (delivery, DeliveryRecord, kind == OperationKind.DELIVERY)):
                if (given is not None) != wanted:
                    raise ValueError(f'An operation of kind {kind} and its {model.__name__} go together.')
                if given is not None:
                    record = model(operation=operation, **given)
                    record.full_clean()
                    record.save(force_insert=True)
            if assessment is not None and assessment.warnings:
                check.acknowledge(operation, assessment)
            gone_on = courses.write(user, operation, crossed, course) if said_of_course else {}
            _log(user, AuditLog.Action.CREATE, operation, assessment, large_count=large, looks_wrong=looks_wrong,
                 diseased=diseased, infected=infected, passed=[*over, *mixed, *fallow], course=gone_on,
                 stopped=bool(gone_on) and not course.goes_on)
            if plan_item is not None:
                _fulfil(user, plan_item, operation, entries)
            _follow_status(user, units, before, operation)
            return operation

        if held is not None:
            return write(batches)
        # A stock operation moves fish into or out of a course's units and days, or voids them: through the withdrawal
        # guard (a harvest it records itself is asked about by its own handling check).
        return withdrawal.guarded(user, set(batches) | sharing, earliest_today(units.values()),
                                  lambda: write(batches), seen=withdrawal_ack,
                                  exclude_operation=lambda operation: operation.pk, combining=True)


def _listed_disease(kind, day, entries, units, opening=None):
    """The health events that stop this operation's fish (LAW-3; farm.health.read.stopping_movements): of a site its fish
    are taken out of (a harvest, whatever it is for, and a delivery; a move to another site) or into (a stocking; the
    same move). A move inside one site takes no fish out of it, and an opening balance is of fish already there."""
    if kind not in MOVING_OPERATIONS or opening is not None:
        return []
    left, reached = ({units[entry.unit.pk].production_department.site_id for entry in entries if sign * entry.count_delta > 0}
                     for sign in (-1, 1))
    sites = left | reached if kind in (OperationKind.INPUT, OperationKind.HARVEST, OperationKind.DELIVERY) else (
        left ^ reached)
    return health_read.stopping_movements(sites, day)


def _infected(user, kind, day, entries, units, opening=None, diseased=()):
    """What is asked of fish that leave a unit with an open infectious disease, or come into one (farm/health/followed.py): a move,
    inside one site too, a stocking, a harvest and a delivery. Not of an opening balance, whose fish are there already."""
    if kind not in MOVING_OPERATIONS or opening is not None:
        return []
    left, reached = ({entry.unit.pk: units[entry.unit.pk] for entry in entries if sign * entry.count_delta > 0} for sign in (-1, 1))
    return followed.asked(user, left, reached, day, stopped=diseased)


def _entered_again(user, replaces, kind, day, opening, escape):
    """(the voided operation `replaces` this one is entered again in place of, locked, or None; the place in the day's
    order it keeps, or None): THE way a stock operation is corrected without moving what was recorded after it that day
    (STK-3: a weighing typed 510 for 150 before half the fish were moved, voided and entered again after the move, left
    the moved fish at the weight before it). Only a voided operation of the same kind (an opening balance for one, an
    escape for an escape), once, and never one the person may not read. On its day it keeps that one's order of entry,
    in whatever unit it is now said to have happened (the wrong tank is a correction too); on another day it is a new
    entry."""
    if replaces is None:
        return None, None
    stored = (StockOperation.all_objects.select_for_update(of=('self',))
              .select_related('escape_record', 'opening_balance').filter(pk=replaces.pk).first())
    if (stored is None or not stored.is_deleted or stored.kind != kind or (stored.opening is not None) != opening
            or (stored.escape is not None) != escape
            or StockOperation._base_manager.filter(replaces=stored).exists()):
        raise ValidationError({'replaces': _('Only a voided operation of the same kind is entered again in its place, '
                                             'once.')})
    lines = _lines_as_stored(stored)
    refuse_withheld(user, {unit_id for _pk, unit_id in lines}, [(StockMovement, [pk for pk, _unit_id in lines])])
    return stored, place_kept(stored, day)


def _lines_as_stored(operation):
    with sealing.system('the stock: the lines of the operation entered again, as stored'):
        return list(StockMovement.objects.filter(operation=operation).order_by('pk').values_list('pk', 'unit_id'))


def place_kept(replaces, day):
    """The place in the order of `day` an operation entered instead of `replaces` keeps; None: it is a new entry (another
    day, or nothing replaced). What it finds in its unit is the book there, not the book of the day's end
    (read.share_on)."""
    if replaces is None or replaces.date != day:
        return None
    return replaces.place or _lines_as_stored(replaces)[0][0]


def _handling(user, kind, day, entries, batches, units, seen, plan_item=None, harvest=None):
    """The handling check of a harvest, transfer or grading (farm/handling/check.py), on the source unit and
    batch, after the locks: with warnings, the person must have seen exactly these (`seen`, their
    fingerprint) and gone on; otherwise they are asked (again). None for other operations. A medicine withdrawal is
    asked of the unit, of every batch in it, not of the source batch (the check's rule; `_locked_for` locks them), for
    the operations whose fish leave the farm and may be eaten: a harvest and a live delivery
    (check.WITHDRAWAL_OPERATIONS, the owner's decision 12). Recorded from a plan of that day with a time, the fast is
    counted to it (`plan_item`; farm.handling.fasting.at_of, REVIEW-06-08 L9), as the dialog counts it. A harvest
    for food (`harvest['purpose']`) inside a medicine withdrawal is refused, whatever is ticked (11-G4: `refuse_food`)."""
    handling = KIND_OF_OPERATION.get(kind)
    if handling is None:
        return None
    source = next(entry for entry in entries if entry.count_delta < 0)
    assessment = check.assess(handling, units[source.unit.pk], day, batches[source.batch.pk], with_earliest=False,
                              operation=kind, at=fasting.at_of(plan_item, day))
    if kind == OperationKind.HARVEST:
        refuse_food(assessment, (harvest or {}).get('purpose', HarvestPurpose.FOOD))
    check.require_acknowledged(assessment, seen, user=user)
    return assessment


def refuse_food(assessment, purpose):
    """THE rule of a harvest inside a medicine withdrawal (11-G4, HIGH, food safety; the coordinator's call of
    2026-12-12, the one exception to "never block a handling action on withdrawal or fasting"): a harvest whose fish go
    to food (`purpose`) is refused while a withdrawal block holds them, a known end or an unknown one, and no tick passes
    it; only a harvest not for food (destruction, ensilage: NOT_FOR_FOOD) goes ahead, asked, ticked, stored and logged
    as critical. The blocks are the handling check's, worked out as the system (the withdrawal registry's provider reads
    every unit), and the refusal says each held batch and its end in the words every page shows
    (check.withdrawal_text), never the treatment, the medicine or confidential work. Cleaner fish beside the production
    fish are a note, not a block (check.held_apart), and refuse nothing. With no withdrawal provider registered the
    withdrawal was not checked, and food is refused all the same (core-fixes-6a-2 B5: it failed open on the
    configuration). A withdrawal that holds the fish only today, of a harvest dated before it, is asked, not refused
    (check's `held_today`, B6)."""
    if purpose in NOT_FOR_FOOD:
        return
    if not assessment.withdrawal_checked:
        raise ValidationError({'purpose': FOOD_NOT_CHECKED})
    held = [warning.block for warning in assessment.warnings
            if warning.warning == AcknowledgedWarning.WITHDRAWAL and not warning.held_today]
    if held:
        raise ValidationError({'purpose': FOOD_REFUSED % {
            'withdrawals': ' '.join(check.withdrawal_text(block) for block in held)}})


FOOD_NOT_CHECKED = gettext_lazy('These fish cannot be harvested for food: the medicine withdrawal was not checked (the health '
                                'records are not in yet). Choose "Destroyed" or "Ensilage" as where the fish go, or '
                                'harvest them for food once it can be checked.')
FOOD_REFUSED = gettext_lazy('These fish cannot be harvested for food: %(withdrawals)s Choose "Destroyed" or "Ensilage" as '
                            'where the fish go, or harvest them for food once the withdrawal has ended.')


def _fulfil(user, item, operation, entries):
    """Links the planned harvest or transport this operation fulfils, in its transaction. Refused when the
    plan is deleted or cancelled, already recorded by an operation that counts, or for other fish."""
    item = (HandlingPlanItem.all_objects.select_for_update(of=('self',))
            .select_related('operation', 'unit', 'batch').get(pk=item.pk))
    source = next(entry for entry in entries if entry.count_delta < 0)
    problem = None
    if item.is_deleted:
        problem = _('This plan was deleted.')
    elif item.cancelled_reason:
        problem = _('This plan is cancelled.')
    elif item.done:
        problem = _('This plan is recorded already: void that operation first.')
    elif FULFILLED_BY[item.kind] != operation.kind:
        problem = _('A planned %(plan)s is recorded as a %(operation)s.') % {
            'plan': lower(item.get_kind_display()),
            'operation': lower(OperationKind(FULFILLED_BY[item.kind]).label)}
    elif (item.unit_id, item.batch_id) != (source.unit.pk, source.batch.pk):
        problem = _('This plan is for %(batch)s in %(unit)s.') % {'batch': item.batch.code, 'unit': item.unit.code}
    if problem:
        raise ValidationError({'plan_item': problem})
    with audit.source_language():
        item.operation = operation
        item.updated_by = user
        item.version += 1
        item.save()
        audit.record_update(user, item, {str(_('Recorded as')): None}, {str(_('Recorded as')): label(operation)})


def _check_adjustment(kind, entries, escape):
    """THE rule of a count adjustment's lines and records (REVIEW-1 of core-fixes-5, L2): an escape, every line of the
    reason escape, with its escape record; or a count correction, every line of the reason count_correction, without one
    (REVIEW-06-08 M3). Any other adjustment (another reason, reasons mixed) is refused here, whatever wrote it, as the
    stock check refuses it afterwards (farm.stock.integrity). A programming error, never a person's."""
    reasons = {entry.reason for entry in entries}
    corrections = AdjustmentReason.COUNT_CORRECTION in reasons
    if kind != OperationKind.ADJUSTMENT:
        if corrections:
            raise ValueError('A count correction is a count adjustment.')
        return
    if reasons == {AdjustmentReason.ESCAPE} and escape is not None:
        return
    if reasons == {AdjustmentReason.COUNT_CORRECTION} and escape is None:
        return
    raise ValueError(f'A count adjustment is an escape with its record or a count correction without one, not '
                     f'{sorted(reasons)} {"with" if escape is not None else "without"} a record.')


def _check_count_corrections(day, entries, ack, operation_id, place):
    """A count correction's own checks, on the book of its day (at its `place` in it, `place_kept`) without the operation
    (`operation_id`, written), and only after the guard of the rows just written (`refuse_withheld`): a recount dated inside
    a confidential cell the person may not read, in a unit open today, is refused there with nothing of that day, never
    answered from the book first
    with its fish (REVIEW-2 H1: "… more than 10 % of the 95 fish in the book", or "No fish of …", one request a day giving
    the cell's daily stock). Fish found are of a batch the unit holds on that day, never of one it does not; fish found
    above the farm's share of the book (core.platform.unusual_loss_percent) are asked again (`ack`, the person's tick; the log entry is then
    critical). Fish a recount finds were in the unit all along: its status and a Closed site do not stop them
    (`_check_static`, the coordinator's call of 2026-12-12). Returns whether the larger recount was ticked."""
    asked, limit = [], platform.unusual_loss_percent()
    for entry in entries:
        if entry.reason != AdjustmentReason.COUNT_CORRECTION or entry.count_delta <= 0:
            continue
        book = read.share_on(entry.unit.pk, entry.batch.pk, day, without=operation_id, place=place).count
        if not book:
            raise ValidationError({'count': _('No fish of %(batch)s are in %(unit)s on %(date)s: a recount corrects the '
                                              'fish that are there.') % {
                'batch': entry.batch.code, 'unit': entry.unit.code, 'date': shown_date(day)}})
        if entry.count_delta * 100 > book * limit:
            asked.append(_('%(count)s more fish of %(batch)s found in %(unit)s on %(date)s is more than %(limit)s %% of '
                           'the %(book)s fish in the book. Tick the box below if the count is right.') % {
                'count': number(entry.count_delta), 'batch': entry.batch.code, 'unit': entry.unit.code,
                'date': shown_date(day), 'limit': limit, 'book': number(book)})
    if asked and not ack:
        raise ValidationError({'large_count_ack': asked})
    return bool(asked)


def _check_static(kind, day, entries, batches, units, new_batch, opening, sites):
    for unit in units.values():
        if unit.is_deleted:
            raise ValidationError({'unit': _('%(unit)s is deleted.') % {'unit': unit.code}})
    for batch in batches.values():
        if batch.is_deleted:
            raise ValidationError({'batch': _('%(batch)s was voided.') % {'batch': batch.code}})
    # A stocking older than the window is told of the opening balance: fish the farm already had (B-07).
    check_date(day, units.values(), also=opening_way_out() if new_batch is not None and opening is None else '')
    if kind != OperationKind.INPUT:
        for batch in batches.values():
            if day < batch.input_date:
                if batch.stocking_unseen:
                    raise ValidationError({'date': GUARD})
                raise ValidationError({'date': _('%(batch)s was stocked on %(date)s: an operation on it cannot be '
                                                  'dated before.') % {'batch': batch.code,
                                                                      'date': shown_date(batch.input_date)}})
    # The sites the fish of the operation come from (its lines out of a unit): fish moved or graded between the units of
    # one Closed site stay on it, while it winds down (farm.models.stock.arrivals_from).
    sources = {units[entry.unit.pk].production_department.site_id for entry in entries if entry.count_delta < 0}
    for entry in entries:
        unit = units[entry.unit.pk]
        if entry.reason == AdjustmentReason.COUNT_CORRECTION:
            continue            # fish a recount finds were in the unit all along: no arrival (its questions are asked)
        if entry.count_delta > 0 and not on_a_site(unit.production_department):
            raise ValidationError({'unit': _('%(unit)s is not on any site, so it cannot take fish: put its production '
                                             'department on a site first.') % {'unit': unit.code}})
        site = sites[unit.production_department.site_id] if entry.count_delta > 0 else None
        if site is not None and site.is_closed_on(day) and sources != {site.pk}:
            # Behaviour catalogue 2-G11: Closed is how the farm says a locality is done (Site.delete_blockers); no fish
            # come onto it, by a stocking or from another site, from the day it was closed (a back-dated arrival from
            # before is taken: review 1 of core-fixes-1, L5). The site as locked (`_places_locked`).
            raise ValidationError({'unit': _('%(unit)s is on %(site)s, which is closed, so it cannot take fish: set the '
                                             'site’s status to Active first.')
                                   % {'unit': unit.code, 'site': site.name}})
        if entry.count_delta > 0 and unit.status not in ARRIVAL_STATUSES:
            raise ValidationError({'unit': _('%(unit)s has the status %(status)s, so it cannot take fish: it can '
                                             'when it is active, preparing or fallow.')
                                   % {'unit': unit.code, 'status': lower(unit.get_status_display())}})
    if new_batch is not None:
        species = new_batch.fields['species']
        if species.is_deleted or species.status not in STOCKABLE_SPECIES:
            raise ValidationError({'species': _('%(species)s is %(status)s: a new batch takes an active or '
                                                'experimental species.')
                                   % {'species': species, 'status': lower(species.get_status_display())}})
        if species.is_cleaner_fish and not new_batch.fields['provenance']:
            raise ValidationError({'provenance': _('Farmed or wild-caught? The cleaner-fish report asks it of every '
                                                   'cleaner fish.')})


def _other_water(kind, entries, batches, units):
    """What is asked when fish are put into water their species is not marked for (XCK-3: a freshwater species went into a
    saltwater unit without a word): a stocking, an opening balance, a transfer and a grading, once per unit. Asked, never
    refused: the unit's or the species' own record may be the wrong one. A recount and a void put no fish anywhere."""
    if kind not in PLACING_OPERATIONS:
        return []
    said = {}
    for entry in entries:
        unit, species = units[entry.unit.pk], batches[entry.batch.pk].species
        if entry.count_delta > 0 and not species.lives_in(unit.water_type):
            said[unit.pk] = _('The water of %(unit)s is “%(water)s”, and %(species)s is not marked for it (Species: '
                              '%(marked)s). Check the unit and the fish, or tick the box below to go on.') % {
                'unit': unit.code, 'water': unit.get_water_type_display(), 'species': species,
                'marked': ', '.join(str(each) for each in species.water_environments())}
    return list(said.values())


def _fallow_questions(kind, operation, entries, units):
    """What is asked when a site at sea gets its first production fish before its fallow is over (at_sea.too_early; LAW-10), of
    the operations that put fish somewhere; without its days to a person who may not read the fish of all the site's units
    on them."""
    if kind not in PLACING_OPERATIONS:
        return []
    return [Question(partial(at_sea.question, found), HIDDEN_FALLOW,
                     partial(at_sea.closed, {found.site.pk: (found.fallow.left, found.day)}))
            for found in at_sea.too_early(operation, [units[entry.unit.pk] for entry in entries if entry.count_delta > 0])]


def locked_event(event):
    """The health event a new record names, locked after the fish and the units: an event being voided or moved by somebody
    else is waited for and read as it stands then, so no live record names a voided event (HLT-V4). Two records naming one
    event take turns; a row that only names it (its foreign-key check) waits for nobody."""
    return HealthEvent.all_objects.select_for_update(of=('self',), no_key=True).get(pk=event.pk)


def _check_event(event, day, units):
    """The health event a mortality or a cull names: live, of the unit's site, covering the unit (or the whole
    site), and not dated after the operation. The event's edit asks the same from the other side
    (farm.health.services.event_named)."""
    event = locked_event(event)
    for unit in units:
        covered = not event.units.all() or unit in event.units.all()
        if event.is_deleted or event.site_id != unit.production_department.site_id or not covered:
            raise ValidationError({'health_event': _('Choose a health event of %(unit)s.') % {'unit': unit.code}})
    if event.date > day:
        raise ValidationError({'health_event': _('The health event is dated %(date)s, after this operation.') % {
            'date': shown_date(event.date)}})


def _check_timeline(user, operation, batches, units, entries):
    """Folds every batch of the operation and every batch in its units from its day on (step 4); returns (the capacity
    messages, the size messages) of step 5 as said to `user`, each empty when none is asked. Only an operation that
    brings fish in is asked, read from its own lines (a line that adds fish, `entering`'s rule; REVIEW-1 of core-fixes-4,
    L9), never from a list of the kinds that may: the others leave less (a weighing that shows a mix is warned about on
    the pages)."""
    if not any(entry.count_delta > 0 for entry in entries):
        _validate(user, set(batches), set(units), operation.date, operation.pk)
        return [], []
    return _validate(user, set(batches), set(units), operation.date, operation.pk, asked=True)


def _validate(user, batch_ids, unit_ids, day, new_op_id=None, removed_op_id=None, asked=False):
    """Folds the batches and every batch in the units from `day` on, with the live feedings of the units dated
    `day` or later: only the counts of these units change, and only from that day. With `asked`, returns step 5's
    (capacity messages, size messages) of the new operation (`new_op_id`) or of the void of `removed_op_id`, as said to
    `user`, the person writing (their counts of feeding days: farm.feeding.read.counts_shown); else ([], [])."""
    batch_ids = batch_ids | read.batches_since(unit_ids, day)
    lines = read.ledger(batch_ids)
    species = dict(Batch.all_objects.filter(pk__in=batch_ids).values_list('pk', 'species_id'))
    cleaner = {line.batch_id for line in lines if line.cleaner}
    cleaner_species = {species[batch_id] for batch_id in cleaner}
    sea = read.sea_units({line.unit_id for line in lines})
    def observe(op, shares):
        arrivals = {line.unit_id for line in lines_of.get(op.id, ()) if line.count_delta > 0}
        for unit_id in arrivals:
            present = {batch_id for (unit, batch_id), share in shares.items() if unit == unit_id and share.count}
            kinds = {species[batch_id] for batch_id in present}
            if read.mixed(kinds, cleaner_species, unit_id in sea):
                if _rows_hidden_from(user, StockMovement, [line.id for line in lines_of.get(op.id, ())
                                                          if line.unit_id == unit_id]):
                    raise ValidationError({'species': HIDDEN_MIX})
                raise _mixed(op, unit_id, kinds, unit_id in sea)
        if (problem := unsettled(op, lines_of.get(op.id, ()), shares)) is not None:
            left.append(problem)

    def without():
        """The timeline without the change: the ledger without the new operation, or with the voided one."""
        if removed_op_id is not None:
            return read.ledger(batch_ids, include_op=removed_op_id)
        return [line for line in lines if line.op.id != new_op_id]

    lines_of = {}
    for line in lines:
        lines_of.setdefault(line.op.id, []).append(line)
    left = []                       # what an operation said of the fish that stay and this timeline no longer bears out
    # Every record that needs fish, as the system: one the writer may not read still protects its fish (the 12-07 call
    # on the delete plan), and is named without its unit or day (`_rows_hidden_from`)
    with sealing.system('the stock check: every feeding and health record that needs fish'):
        health = health_read.dated_records(unit_ids, since=day)
        fed = feeding_read.feedings(unit_ids, since=day)
    try:
        walked = walk(lines, fed, days=[(unit_id, record_day) for _kind, _record, unit_id, record_day in health],
                      observe=observe)
    except StockError as error:
        raise _explain(error, new_op_id, user) from None
    baseline = without() if left or asked else None
    if left:
        # only what this change brings about: one that was there before it (a ledger written before the rule) stops no
        # record of these fish, it may lie further back than anything can still be voided
        before = {op.id for op, _problem in unsettled_of(baseline)}
        for problem in left:
            if problem.line.op.id not in before:
                raise _explain(problem, new_op_id, user)
    if walked.orphans:
        feeding = walked.orphans[0]
        if _rows_hidden_from(user, FeedingRecord, [feeding.id]):
            raise ValidationError({NON_FIELD_ERRORS: HIDDEN_RECORD})
        unit, _batch, _species = _names(feeding.unit_id)
        raise ValidationError({NON_FIELD_ERRORS: _(
            'The feeding of %(date)s in %(unit)s would have no fish: void it first.') % {
            'date': shown_date(feeding.date), 'unit': unit}})
    for kind, record, unit_id, record_day in sorted(health, key=lambda item: item[3]):
        if not health_read.has_fish_for(kind, walked.days[(unit_id, record_day)]):
            if _rows_hidden_from(user, HEALTH_MODELS[kind], [record.pk]):
                raise ValidationError({NON_FIELD_ERRORS: HIDDEN_RECORD})
            unit, _batch, _species = _names(unit_id)
            text = (_('The treatment of %(date)s in %(unit)s would have no fish: void it first.') if kind == 'treatment'
                    else _('The sea-lice count of %(date)s in %(unit)s would have no fish: void it first.'))
            raise ValidationError({NON_FIELD_ERRORS: text % {'date': shown_date(record_day), 'unit': unit}})
    if not asked:
        return [], []
    if removed_op_id is not None:
        change = entering([line for line in baseline if line.op.id == removed_op_id], voided=True)
    else:
        change = entering([line for line in lines if line.op.id == new_op_id])
    capacity, sizes = _questions(user, lines, baseline, set(unit_ids), day, cleaner, change)
    return capacity + _loop_questions(loops.over(batch_ids, day, change, new_op_id, removed_op_id)), sizes


START = 0                    # a timeline's state at the start of the day checked from, before its first operation
AFTER = 1                    # the state after an operation


@dataclass(frozen=True)
class Entering:
    """The fish a change brings into units, and when (`entering`): what step 5's questions are asked of at the change's
    own moment, the same for a new operation and for a void (7-G10)."""
    moment: tuple = None                  # (date, AFTER, the operation's order) of the change
    units: frozenset = frozenset()        # the units fish come into
    production: frozenset = frozenset()   # ... those production fish come into (the capacity is theirs, D-2)
    brought: dict = field(default_factory=dict)      # {unit id: how many production fish more (or fewer) it holds for it}


def entering(lines, voided=False):
    """THE fish a change brings into units (7-G10: one source for every way in, so none asks less than an arrival):
    `lines`, an operation's lines; a new operation brings in the fish of its lines that add fish (a stocking, a transfer
    or a grading into a unit), the void of an operation (`voided`) brings back the fish its lines took out (a mortality,
    a cull, a harvest, a delivery, an escape, a transfer or a grading out of a unit), at that operation's own moment.
    farm.tests.test_entering_questions records and voids every kind of operation against a unit over its capacity."""
    lines = list(lines)
    if not lines:
        return Entering()
    sign = -1 if voided else 1
    coming = [line for line in lines if sign * line.count_delta > 0]
    op = lines[0].op
    brought = Counter()
    for line in lines:
        if not line.cleaner:
            brought[line.unit_id] += sign * line.count_delta
    return Entering((op.date, AFTER, op.seq), frozenset(line.unit_id for line in coming),
                    frozenset(line.unit_id for line in coming if not line.cleaner), dict(brought))


def _states(lines, unit_ids, day, cleaner):
    """{unit id: [(key, {batch id: production grams}, {batch id: [sizes.Lot]}, its production fish)]} of the timeline
    `lines`: its state at the start of `day` and after each operation dated `day` or later, in the fold's order; a key is
    (date, START or AFTER, the operation's order)."""
    lots = Lots()
    found = {unit_id: [] for unit_id in unit_ids}
    started = []

    def snapshot(key, shares):
        for unit_id in unit_ids:
            held = {batch_id: lots.of.get((unit, batch_id), []) for (unit, batch_id), share in shares.items()
                    if unit == unit_id and share.count}
            production = {batch_id: share.grams for (unit, batch_id), share in shares.items()
                          if unit == unit_id and share.count and batch_id not in cleaner}
            fish = sum(shares[(unit_id, batch_id)].count for batch_id in production)
            found[unit_id].append((key, production, held, fish))

    def before(op, shares):
        lots.before(op, shares)
        if not started and op.date >= day:
            started.append(True)
            snapshot((day, START, None), shares)

    def observe(op, shares):
        if op.date >= day:
            snapshot((op.date, AFTER, op.seq), shares)

    shares = fold(lines, observe, before=before, on_line=lots.line)
    if not started:
        snapshot((day, START, None), shares)
    return found


def _state_at(states, key):
    """The last state of a unit at or before `key`."""
    keys = [state[0] for state in states]
    return states[bisect_right(keys, key) - 1]


def _questions(user, lines, baseline, unit_ids, day, cleaner, change):
    """Step 5: (capacity messages, size messages), as said to `user`. The timeline with the change (`lines`) is folded
    against the one without it (`baseline`), from `day` on, for the units of the change. At the change's own moment, a
    unit it brings fish into (`change`, an Entering: a new operation's arrivals, or the fish a void brings back) is
    asked whenever it is left over its capacity (production fish coming in) or holding a mix, however it was before
    (7-G10); at every other moment, from `day` to the last operation, a unit is asked about what is over or mixed with
    the change and was not without it. The capacity is asked of the biomass estimated on that day and the sizes are
    compared at the estimate (REVIEW-06-08 M2 and M5: each batch's book grams at the estimate a threshold reads,
    `_held_estimates`, one walk for both), the same estimate with the change and without it; each message once per unit
    (and species), at its first day, with the estimate's days fed outside the table counted only where `user` may read
    the count (REVIEW-2 M1 and M2, farm.feeding.read.counts_shown: one question for every message, none when none counts
    a day)."""
    with_states, base_states = _states(lines, unit_ids, day, cleaner), _states(baseline, unit_ids, day, cleaner)
    own, arriving, arriving_production = change.moment, change.units, change.production
    moments = {state[0] for states in with_states.values() for state in states}
    if own is not None:
        moments.add(own)
    units = Tank.all_objects.in_bulk(unit_ids)
    batches = Batch.all_objects.select_related('species').in_bulk(
        {batch_id for states in (*with_states.values(), *base_states.values()) for state in states
         for batch_id in state[2]})
    held, outside, anchors, feedings = _held_estimates(with_states, units, batches)
    most = at_sea.most_fish({unit_id: units[unit_id] for unit_id in unit_ids})
    lawful = at_sea.cage_kilos({unit_id: units[unit_id] for unit_id in unit_ids})
    over, dense, crowded, mixed = {}, {}, {}, {}
    for key in sorted(moments, key=lambda moment: (moment[0], moment[1], moment[2] or ())):     # START has no order
        for unit_id in sorted(unit_ids, key=lambda pk: units[pk].code):
            unit = units[unit_id]
            _key, production_with, held_with, fish_with = _state_at(with_states[unit_id], key)
            _key, production_base, held_base, fish_base = _state_at(base_states[unit_id], key)
            at_own = key == own
            maximum = unit.max_biomass_kg
            day_held = held.get((unit_id, key[0]), {})
            grams_with, grams_base = _estimated(production_with, day_held), _estimated(production_base, day_held)
            if maximum is not None and unit_id not in over and grams_with / 1000 > maximum and (
                    (at_own and unit_id in arriving_production) or (not at_own and grams_base / 1000 <= maximum)):
                estimated = grams_with != sum(production_with.values(), Decimal(0))
                over[unit_id] = (key[0], grams_with / 1000, anchors.get((unit_id, key[0]), '') if estimated else '',
                                 outside.get((unit_id, key[0]), 0))
            if unit_id in lawful and unit_id not in dense and grams_with / 1000 > lawful[unit_id] and any(
                    at_sea.held_to_it(batches[batch_id].species) for batch_id in production_with) and (
                    (at_own and unit_id in arriving_production) or (not at_own and grams_base / 1000 <= lawful[unit_id])):
                dense[unit_id] = (key[0], grams_with / 1000 / lawful[unit_id], grams_with != sum(production_with.values(), Decimal(0)))
            if unit_id in most and unit_id not in crowded and fish_with > most[unit_id] and (
                    (at_own and unit_id in arriving_production) or (not at_own and fish_base <= most[unit_id])):
                crowded[unit_id] = (key[0], fish_with)
            mixes = size_mixes(held_with, batches, day_held)
            before = {mix.species.pk for mix in size_mixes(held_base, batches, day_held)}
            for mix in mixes:
                if (unit_id, mix.species.pk) in mixed:
                    continue
                if (at_own and unit_id in arriving) or (not at_own and mix.species.pk not in before):
                    mixed[(unit_id, mix.species.pk)] = (key[0], mix)
    # A question about a day the writer may not read (a later day inside a cell) is asked without its unit, day or
    # figures: the fish are protected whoever writes, and nothing of the cell is said (core-fixes-6 A1)
    # each question says the estimate's days fed outside the table, as every page that shows it (REVIEW-1 of
    # core-fixes-4, L3), counted only where the person may read the count (REVIEW-2 M1 and M2)
    capacity = [(partial(_capacity_message, units[unit_id], when, kilos, anchor), days, (unit_id, when))
                for unit_id, (when, kilos, anchor, days) in sorted(over.items(), key=lambda item: units[item[0]].code)]
    densities = [Question(partial(_density_message, units[unit_id], when, times_over, estimated), HIDDEN_DENSITY,
                          partial(_place_shut, (unit_id, when)))
                 for unit_id, (when, times_over, estimated) in sorted(dense.items(), key=lambda item: units[item[0]].code)]
    crowds = [Question(partial(_crowd_message, units[unit_id], when, fish, most[unit_id]), HIDDEN_CROWD,
                       partial(_place_shut, (unit_id, when)))
              for unit_id, (when, fish) in sorted(crowded.items(), key=lambda item: units[item[0]].code)]
    sizes = [(partial(_size_message, units[unit_id], when, mix), outside.get((unit_id, when), 0), (unit_id, when))
             for (unit_id, _species), (when, mix) in
             sorted(mixed.items(), key=lambda item: (units[item[0][0]].code, str(item[1][1].species)))]
    counting = sorted({key for _say, days, key in (*capacity, *sizes) if days}, key=str)
    counted = dict(zip(counting, feeding_read.counts_shown(user, *(feedings.get(key, ()) for key in counting))))
    return ([*(Question(say, HIDDEN_CAPACITY, partial(_place_shut, key), partial(outside_said, days, counted.get(key, True)))
               for say, days, key in capacity), *densities, *crowds],
            [Question(say, HIDDEN_SIZES, partial(_place_shut, key), partial(outside_said, days, counted.get(key, True)))
             for say, days, key in sizes])


@dataclass(frozen=True)
class Question:
    """A question of the stock's rules, kept as what says it: it is asked of the person who writes, in their language and with
    what they may read, and kept in the activity log in English, as anybody may read it (`logged`)."""
    say: object                 # what says it, in the language of the moment
    hidden: str                 # ... and what is said to a person who may not read the unit, the day or the figures it names
    shut: object                # whether that holds for the person looking
    outside: object = str       # what adds the days its estimate was fed outside the table (projection.outside_said), or ''

    def __call__(self):
        if self.shut():
            return str(self.hidden)
        outside = self.outside()
        return f'{self.say()} {outside}.' if outside else self.say()

    def logged(self):
        return str(self.hidden) if self.shut() else self.say()


def _place_shut(place):
    return bool(sealing.hidden_places(StockMovement, [place]))


def _asked(questions, user):
    """The words of questions, once each, as said to the person who writes (`user`; None: the system)."""
    if not questions:
        return []
    with sealing.as_viewer(user) if user is not None else contextlib.nullcontext():
        return list(dict.fromkeys(question() for question in questions))


def _logged(questions):
    """... and as the activity log keeps them for every reader of the entry."""
    return ' '.join(dict.fromkeys(audit.said_by_nobody(question.logged) for question in questions))


def _held_estimates(states, units, batches):
    """({(unit id, day): {batch id: the estimate over the measured average}}, {(unit id, day): the most feeding days a
    batch there was fed outside the table}, {(unit id, day): what says the measured point the estimate runs from,
    farm.feeding.read.anchor_of}, {(unit id, day): the ids of the feedings on the days its batches' estimates count,
    projection.ShareDay.counted_feedings}) on the days step 5 reads the estimate: a unit
    with a max biomass whose capacity is asked (REVIEW-06-08 M2), and a unit holding two lots of a species with a size
    limit (the size check). The estimate a threshold reads, whose growth never goes above the day's ration at any
    temperature (projection.ShareDay.capped_factor, REVIEW-06-08 M5), for a batch fed since its measured point; ONE walk
    for both questions, of the ledger as it stands with the change (written, not yet committed), none when no unit asks:
    the estimate's own (farm.feeding.read.estimated, as the system and from the fish's measured points: the questions
    are the same whoever writes, and a write holds its locks no longer on a farm a year into production)."""
    days = set()
    for unit_id, found in states.items():
        capacity = units[unit_id].max_biomass_kg is not None
        for key, production, held, _fish in found:
            if capacity and production:
                days.add((unit_id, key[0]))
                continue
            kinds = {}
            for batch_id, lots in held.items():
                species = batches[batch_id].species
                if species.max_weight_ratio is not None:
                    kinds[species.pk] = kinds.get(species.pk, 0) + len(lots)
            if any(count > 1 for count in kinds.values()):
                days.add((unit_id, key[0]))
    if not days:
        return {}, {}, {}, {}
    projection = feeding_read.estimated(sorted({unit_id for unit_id, _day in days}, key=str), sorted(days, key=str))
    found, outside, anchors, feedings = {}, {}, {}, {}
    for (unit_id, day) in days:
        shares = projection.days[(unit_id, day)].shares if (unit_id, day) in projection.days else []
        found[(unit_id, day)] = {share.batch_id: factor for share in shares if (factor := share.capped_factor) is not None}
        outside[(unit_id, day)] = max((share.outside_days for share in shares), default=0)
        anchors[(unit_id, day)] = partial(feeding_read.anchor_of, [share for share in shares
                                                                   if share.capped_factor is not None])
        feedings[(unit_id, day)] = frozenset().union(*(share.counted_feedings for share in shares))
    return found, outside, anchors, feedings


def _estimated(production, factors):
    """The production grams of a state (`production`: {batch id: book grams}) at the estimate (`factors`)."""
    return sum((grams * factors.get(batch_id, 1) for batch_id, grams in production.items()), Decimal(0))


def _size_message(unit, day, mix):
    return _('%(unit)s would hold %(species)s of very different sizes on %(date)s: %(heavy_batch)s at %(heavy)s and '
             '%(light_batch)s at %(light)s, %(ratio)s times as heavy, above the limit of %(limit)s (Setup › '
             'Species). Tick the box below to put them together anyway.') % {
        'unit': unit.code, 'species': mix.species, 'date': shown_date(day),
        'heavy_batch': mix.heavy.code, 'heavy': mix.heaviest.text, 'light_batch': mix.light.code,
        'light': mix.lightest.text, 'ratio': number(mix.ratio_shown, 2), 'limit': times(mix.limit)}


def _above(value, limit):
    """`value`, which is above `limit`, as a whole number, or with the fewest decimals that show it above, rounded up
    (STK-13: "5,000 kg, 100 % of its max biomass (5,000 kg)" of 0.1 kg too much)."""
    if number(value) != number(limit):
        return number(value)
    step = next((step for step in (Decimal('0.1'), Decimal('0.01')) if value - limit >= step), Decimal('0.001'))
    return number(value.quantize(step, rounding=ROUND_UP), -step.as_tuple().exponent)


def _capacity_message(unit, day, kilos, anchor=None):
    """The capacity question; `anchor`: the kilos are the estimate's, not the book's (REVIEW-06-08 M2), and that says the
    measured point it runs from (farm.feeding.read.anchor_of: never "the last weighing" of fish never weighed)."""
    anchor = anchor() if anchor else ''
    text = (_('%(unit)s would hold an estimated %(kilos)s kg on %(date)s (%(anchor)s and the growth since), %(percent)s '
              '%% of its max biomass (%(max)s kg at %(density)s kg/m³). Tick the box below to stock it anyway.')
            if anchor else
            _('%(unit)s would hold %(kilos)s kg on %(date)s, %(percent)s %% of its max biomass (%(max)s kg at '
              '%(density)s kg/m³). Tick the box below to stock it anyway.'))
    return text % {
        'unit': unit.code, 'date': shown_date(day), 'kilos': _above(kilos, unit.max_biomass_kg),
        'anchor': anchor, 'max': number(unit.max_biomass_kg),
        'percent': (number(100 * kilos / unit.max_biomass_kg) if number(kilos) != number(unit.max_biomass_kg) else
                    _above(100 * kilos / unit.max_biomass_kg, 100)),
        'density': number(unit.max_density_kg_m3, 2)}


def _density_message(unit, day, share, estimated):
    """The question of an open cage denser with salmon or rainbow trout than § 25 lets it (at_sea.cage_kilos; LAW-7), `share`
    times that density, on the capacity's tick: the unit's own max density can be set higher."""
    most = platform.cage_max_density()
    text = (_('%(unit)s would hold an estimated %(density)s kg/m³ on %(date)s, above the %(max)s kg/m³ salmon and rainbow trout may '
              'stand at in an open cage (akvakulturdriftsforskriften § 25; a slaughter cage is not bound by it). Tick the box '
              'below to go on anyway.') if estimated else
            _('%(unit)s would hold %(density)s kg/m³ on %(date)s, above the %(max)s kg/m³ salmon and rainbow trout may stand at in '
              'an open cage (akvakulturdriftsforskriften § 25; a slaughter cage is not bound by it). Tick the box below to go on '
              'anyway.'))
    density = share * most
    shown = number(density, 1) if round(density, 1) > most else _above(density, most)          # as the drawer says it
    return text % {'unit': unit.code, 'density': shown, 'date': shown_date(day), 'max': floatformat(most, '-2g')}


def _crowd_message(unit, day, fish, most):
    """The question of a unit at sea with more production fish than one may hold (at_sea.most_fish; LAW-9), on the
    capacity's tick: both say that the unit would hold too many fish, and the person answers for the unit once."""
    return _('%(unit)s would hold %(fish)s fish on %(date)s, above the %(most)s fish one unit at sea may hold '
             '(akvakulturdriftsforskriften § 47a). Tick the box below to go on anyway.') % {
        'unit': unit.code, 'fish': number(fish), 'date': shown_date(day), 'most': number(most)}


def _loop_questions(over):
    """What is asked of the systems a write leaves over their max biomass (loops.over; XCK-2) and of the sites it leaves over
    what their permits allow (LAW-8), on the capacity's tick. One that the person may not read, or with a unit with fish of it
    that they may not, is asked about without its name, day and figures."""
    return [Question(partial(_loop_message, found), HIDDEN_SITE if isinstance(found.holder, Site) else HIDDEN_LOOP,
                     partial(_loop_shut, found)) for found in over]


def _loop_shut(found):
    """Whether the person looking may not read the system or the site, or a unit with fish of it that day."""
    units = list(Tank.all_objects.filter(pk__in=found.units))
    return (not type(found.holder).objects.filter(pk=found.holder.pk).exists() or len(units) < len(found.units)
            or bool(read.withheld(units))
            or bool(sealing.hidden_places(StockMovement, [(unit_id, found.day) for unit_id in found.units])))


def _loop_message(found):
    if isinstance(found.holder, Site):
        text = (_('%(name)s would hold an estimated %(kilos)s kg on %(date)s, above the %(max)s kg its permits allow at any time '
                  '(MTB, akvakulturdriftsforskriften § 47). Tick the box below to go on anyway.') if found.estimated else
                _('%(name)s would hold %(kilos)s kg on %(date)s, above the %(max)s kg its permits allow at any time (MTB, '
                  'akvakulturdriftsforskriften § 47). Tick the box below to go on anyway.'))
    else:
        text = (_('System %(system)s would hold an estimated %(kilos)s kg on %(date)s, above its max biomass of %(max)s kg. Tick '
                  'the box below to go on anyway.') if found.estimated else
                _('System %(system)s would hold %(kilos)s kg on %(date)s, above its max biomass of %(max)s kg. Tick the box below '
                  'to go on anyway.'))
    return text % {'system': found.holder.name, 'name': found.holder.name,
                   'kilos': _above(found.kilos, found.holder.max_biomass_kg), 'date': shown_date(found.day),
                   'max': number(found.holder.max_biomass_kg)}


def _names(unit_id=None, batch_id=None, species_ids=()):
    unit = Tank.all_objects.filter(pk=unit_id).values_list('code', flat=True).first() if unit_id else ''
    batch = Batch.all_objects.filter(pk=batch_id).values_list('code', flat=True).first() if batch_id else ''
    species = [str(item) for item in Species.all_objects.filter(pk__in=species_ids)]
    return unit, batch, species


def _mixed(op, unit_id, species_ids, sea=False):
    unit, _batch, species = _names(unit_id, species_ids=species_ids)
    params = {'unit': unit, 'species': ' + '.join(sorted(species)), 'date': shown_date(op.date)}
    if sea:
        return ValidationError({'species': _('%(unit)s would hold %(species)s on %(date)s: a unit holds one species '
                                             'of production fish at a time, beside its cleaner fish.') % params})
    return ValidationError({'species': _('%(unit)s would hold %(species)s on %(date)s: a unit holds one species '
                                         'at a time (cleaner fish join the production fish only on a sea '
                                         'site).') % params})


def _rows_hidden_from(user, model, ids):
    """Whether any of these rows of `model` is hidden from `user` (sealing.hidden_among, as them): a message about
    another record that exists (a later operation's line, a feeding, a treatment, a sea-lice count) asks it of the rows
    themselves before it names their unit, day or fish, so a treatment that starts on an open day and runs into a cell is
    judged as the seal judges it."""
    ids = [pk for pk in ids if pk is not None]
    if not ids or user is None:
        return False
    with sealing.as_viewer(user):
        return any(sealing.reach().hidden.values()) and bool(sealing.hidden_among(model, ids))


# What a write is told of another record that lies where the writer may not read (core-fixes-6 A1; the 12-07 call on
# the delete plan: what is hidden still protects, said with no unit, day or number): the refusal or the question stands.
HIDDEN_OPERATION = gettext_lazy('A later operation in confidential work that is not shared with you needs these fish: this '
                                'cannot be recorded as it is.')
HIDDEN_RECORD = gettext_lazy('A record in confidential work that is not shared with you needs fish this would take away: this '
                             'cannot be recorded as it is.')
HIDDEN_MIX = gettext_lazy('A unit would hold two species at once on a day in confidential work that is not shared with you: '
                          'this cannot be recorded as it is.')
HIDDEN_CAPACITY = gettext_lazy('A unit would be over its max biomass on a day in confidential work that is not shared with you. '
                               'Tick the box below to go on anyway.')
HIDDEN_DENSITY = gettext_lazy('A cage would hold more salmon or rainbow trout per m³ than the law allows, on a day in confidential '
                              'work that is not shared with you. Tick the box below to go on anyway.')
HIDDEN_CROWD = gettext_lazy('A unit at sea would hold more fish than one unit may, on a day in confidential work that is not '
                            'shared with you. Tick the box below to go on anyway.')
HIDDEN_FALLOW = gettext_lazy('The site has not stood fallow long enough since its last production fish left. The days are not '
                             'shown: you may not see the fish of all its units. Tick the box below to put fish there anyway.')
HIDDEN_LOOP = gettext_lazy('A system would be over its max biomass, with fish in confidential work that is not shared with you. '
                           'Tick the box below to go on anyway.')
HIDDEN_SITE = gettext_lazy('A site would hold more than its permits allow at any time (MTB), with fish in confidential work that '
                           'is not shared with you. Tick the box below to go on anyway.')
HIDDEN_SIZES = gettext_lazy('A unit would hold fish of very different sizes on a day in confidential work that is not shared '
                            'with you. Tick the box below to put them together anyway.')
# The health records a stock write must leave with fish (health.read.dated_records' kinds), by the model they are of.
HEALTH_MODELS = {'treatment': Treatment, 'lice_count': LiceCount}


def _explain(error, new_op_id, user=None):
    """The StockError as a message a person can act on, on the field it concerns; of a line `user` may not read, said
    without its unit, day or fish (HIDDEN_OPERATION)."""
    line = error.line
    if line.op.id != new_op_id and _rows_hidden_from(user, StockMovement, [line.id]):
        return ValidationError({NON_FIELD_ERRORS: HIDDEN_OPERATION})
    unit, batch, _species = _names(line.unit_id, line.batch_id)
    params = {'unit': unit, 'batch': batch, 'date': shown_date(line.op.date), 'available': number(error.available),
              'operation': lower(OperationKind(line.op.kind).label)}
    ours = line.op.id == new_op_id
    if error.reason == StockError.SHORT:
        if ours:
            text = (_('No fish of %(batch)s are in %(unit)s on %(date)s.') if not error.available else
                    _('Only %(available)s fish of %(batch)s are in %(unit)s on %(date)s.'))
            return ValidationError({'count': text % params})
        return ValidationError({NON_FIELD_ERRORS: _(
            'The %(operation)s of %(date)s in %(unit)s would be left without its fish: only %(available)s fish of '
            '%(batch)s would be there that day. Void that operation first, or correct this one.') % params})
    if error.reason == StockError.NOTHING_TO_WEIGH:
        if ours:
            return ValidationError({'date': _('No fish of %(batch)s are in %(unit)s on %(date)s to weigh.') % params})
        return ValidationError({NON_FIELD_ERRORS: _(
            'The weighing of %(date)s in %(unit)s would find no fish of %(batch)s. Void that weighing first.')
            % params})
    if error.reason == StockError.OVER_BOOK:
        return ValidationError({NON_FIELD_ERRORS: _(
            'These fish of %(batch)s weigh as much as the book holds for %(unit)s on %(date)s, or more: weigh the '
            'unit first.') % params})
    if error.reason == StockError.UNWEIGHED:
        return ValidationError({NON_FIELD_ERRORS: _(
            'The grading of %(date)s weighed every fish of %(batch)s in %(unit)s: with this change %(available)s fish '
            'would stay there with no weight. Void that grading first, then enter it again with the weight of the fish '
            'that stay.') % params})
    if error.reason == StockError.NOT_EMPTIED:
        return ValidationError({NON_FIELD_ERRORS: _(
            'The harvest of %(date)s took every fish of %(batch)s out of %(unit)s: with this change %(available)s fish '
            'would still be there after it. Void that harvest first, then enter it again.') % params})
    return ValidationError({NON_FIELD_ERRORS: _(
        'The stock of %(batch)s in %(unit)s does not add up on %(date)s.') % params})


def _moved_to(unit, was, now):
    """The status a stock operation gives a unit whose fish went from `was` to `now`, or None (it stays): active when it
    got fish while it had none, from any status that holds no fish; fallow (from active) or to be cleaned (from
    harvesting or quarantine) when it lost its last ones; maintenance stays."""
    if not was and now and unit.status in NEEDS_NO_FISH:
        return Status.ACTIVE
    return EMPTIED.get(unit.status) if was and not now else None


def _moved_back(operation, unit, was, now):
    """(the status, its reason) a unit goes back to when `operation` is voided, or None (it stays): the status an
    operation had moved it from, as that operation's line keeps it (`StockMovement.status_before`, STK-7). Fish that come
    back find the unit as it was before the last of them left it, whether this operation or another took them (in
    quarantine with its reason, being harvested; a void made it active, its quarantine gone unsaid). A unit this
    operation stocked, empty again, is what it was before (being prepared; it read fallow). Where no line says (a record
    older than the rule, a status changed by a person since), the rule of any stock operation (`_moved_to`)."""
    status = _moved_to(unit, was, now)
    if status is None:
        return None
    if now:
        said = Q(operation=operation) | Q(operation__is_deleted=False), Q(status_before__in=list(EMPTIED))
    elif unit.status == Status.ACTIVE:
        said = Q(operation=operation), Q(status_before__in=NEEDS_NO_FISH)
    else:
        return status, ''
    with sealing.system('the stock void: the status its unit was moved from, as stored'):
        line = StockMovement.objects.filter(*said, unit=unit).order_by('-pk').first()
    return (line.status_before, line.status_reason_before) if line is not None else (status, '')


def _follow_status(user, units, before, operation, void=False):
    """Step 6: each unit's status follows its fish (`_moved_to`; of a void, `_moved_back`), its entry in the activity log
    saying which stock operation moved it (7-G8). A deleted unit gets no fish back."""
    after = read.unit_counts(list(units))
    for unit in units.values():
        was, now = before.get(unit.pk, 0), after.get(unit.pk, 0)
        if now > 0 and unit.is_deleted:
            raise ValidationError({NON_FIELD_ERRORS: _('%(unit)s is deleted and would hold fish again: restore it '
                                                       'first.') % {'unit': unit.code}})
        if void:
            moved = _moved_back(operation, unit, was, now)
        else:
            status = _moved_to(unit, was, now)
            moved = (status, '') if status is not None else None
        if moved is None:
            continue
        with audit.source_language():
            old = audit.snapshot(unit, ['status', 'status_reason'])
            unit.status, reason = moved
            unit.updated_by = user
            unit.version += 1
            unit.save()                                 # a new status clears the reason of the old one (Tank.save)
            if reason:
                unit.status_reason = reason
                unit.save(update_fields=['status_reason'])
            by = str(_('Voided stock operation') if void else _('Stock operation'))
            audit.record_update(user, unit, old, {**audit.snapshot(unit, ['status', 'status_reason']),
                                                  by: label(operation)})


def _describe(line):
    """One line of an operation for the activity log, in English like every log row."""
    text = f'{line.unit.code} · {line.batch.code}: '
    if line.kind == MovementKind.WEIGHING:
        text += f'weighed, average {line.avg_weight_g.normalize():f} g'
        if line.sample_count:
            text += f' ({line.sample_count} fish, {line.sample_weight_kg.normalize():f} kg)'
        if line.weight_source_id and line.weight_source.code != WeightSource.MANUAL:
            text += f', by {line.weight_source.name}'
        return text
    text += f'{line.count_delta:+d} fish' if not line.uncounted else 'the number of fish not known yet, none left the book'
    if line.avg_weight_g is not None:
        text += f' at {line.avg_weight_g.normalize():f} g'
    if line.size_class:
        text += f', {line.size_class}'
    if line.reason:
        text += f', {audit.english(REASONS[line.kind](line.reason).label)}'
    if line.measured_weight_kg is not None:
        text += f', weighed {line.measured_weight_kg.normalize():f} kg'
    return text


@audit.in_english
def label(operation, lines=None):
    """How the activity log names an operation: what, where, which batch and when, so a search for a
    unit's or a batch's code finds it."""
    lines = lines if lines is not None else list(operation.movements.select_related('unit', 'batch'))
    codes = list(dict.fromkeys(line.unit.code for line in lines))
    batches = ', '.join(dict.fromkeys(line.batch.code for line in lines))
    head, tail = f'{operation.kind_label()} · ', f' · {batches} · {operation.date.isoformat()}'
    units = ', '.join(codes)
    room = audit.LABEL_LENGTH - len(head) - len(tail)
    if len(units) > room:                      # a stocking into many tanks: the first ones, then an ellipsis, never a failed write
        shown = []
        for code in codes:
            if len(', '.join([*shown, code])) + len(', …') > room:
                break
            shown.append(code)
        units = ', '.join([*shown, '…'])
    return f'{head}{units}{tail}'


def _log(user, action, operation, assessment=None, large_count=False, looks_wrong=(), diseased=(), infected=(), passed=(), course=None,
         stopped=False):
    """The operation's activity-log entry: what, when, its lines, where a harvest went, and the handling
    warnings the person went on past, which make the entry critical; an opening balance (a carve-out from the correction
    window) is critical too, with its source document and the real stocking date, and so are a recount that found many more
    fish than the book (`large_count`, ticked), figures that looked typed wrong (`looks_wrong`: the questions of
    unusual.py the person said yes to, kept word for word) and fish a listed disease stops (`diseased`: its health events,
    gone past), with Mattilsynet's permission or that none was given, and fish of a unit with an infectious disease (`infected`:
    what was asked). `passed`: the questions of a limit gone past (the unit's, its system's, the size mix, the fallow), word for
    word: one tick answers for several limits. `course`: what was said of a course the move crosses (courses.write), critical when it
    does not go on (`stopped`)."""
    lines = list(operation.movements.select_related('unit', 'batch'))
    with audit.source_language():
        names = ['kind', 'date', 'notes', *(['over_capacity_ack'] if operation.over_capacity_ack else []),
                 *(['size_mix_ack'] if operation.size_mix_ack else []),
                 *(['water_type_ack'] if operation.water_type_ack else []),
                 *(['fallow_ack'] if operation.fallow_ack else []),
                 *(['health_event'] if operation.health_event_id else []),
                 *([name for name in ('cull_method', 'cull_medicine', 'culled_by') if getattr(operation, name)])]
        changes = {label_: [None, value] for label_, value in audit.snapshot(operation, names).items()
                   if value is not None}
        changes[str(_('Stock lines'))] = [None, '; '.join(_describe(line) for line in lines)]
        harvest = getattr(operation, 'harvest_record', None)
        emptied = ['emptied'] if harvest is not None and harvest.emptied else []
        for model, names in ((HarvestRecord, ['facility', 'transport', 'vessel', 'purpose', 'loss_reason', *emptied]),
                             (EscapeRecord, ['found_time', 'suspected', 'cause', 'health_status', 'recaptured']),
                             (DeliveryRecord, ['destination', 'destination_site_number']),
                             (OpeningBalance, ['document'])):
            record = model.all_objects.filter(operation=operation).first()
            if record is not None:
                changes.update({label_: [None, value] for label_, value in audit.snapshot(record, names).items()
                                if value is not None})
        if harvest is not None and harvest.facility is None:
            changes[str(words.SLAUGHTER_FACILITY)] = [None, audit.message(words.NO_FACILITY)]
        if operation.replaces is not None:
            changes[str(_('Entered again in place of'))] = [None, label(operation.replaces)]
        if operation.opening is not None:
            changes[str(_('Stocked on'))] = [None, lines[0].batch.input_date.isoformat()]
        if large_count:
            changes[str(_('Count correction far above the book acknowledged'))] = [None, str(_('Yes'))]
        if passed:
            changes[str(LIMITS_PASSED)] = [None, _logged(passed)]
        if looks_wrong:
            changes[str(_('Unusual figures confirmed'))] = [None, ' '.join(say() for say in looks_wrong)]
        changes.update({label_: [None, value] for label_, value in (course or {}).items()})
        if diseased:
            changes[str(_('Moved although a listed disease is suspected or confirmed'))] = [
                None, audit.sealed(lambda: ' '.join(health_read.movement_warning(event) for event in diseased))]
            changes[str(_('Mattilsynet’s permission'))] = [None, operation.mattilsynet_permission or str(_('None given'))]
        if infected:
            changes[str(_('Moved although an infectious disease is open in the unit'))] = [
                None, audit.sealed(lambda: ' '.join(each.said for each in infected))]
        critical = ((assessment is not None and bool(assessment.warnings)) or bool(infected) or operation.opening is not None or large_count
                    or bool(looks_wrong) or bool(diseased) or operation.over_capacity_ack or operation.size_mix_ack
                    or operation.water_type_ack or operation.fallow_ack or operation.cull_method == CullMethod.NOT_STUNNED
                    or stopped)
        if assessment is not None and assessment.warnings:
            # stored with the records the words name, said to each reader when read (core.audit.sealed, B1)
            changes[str(_('Handling warnings acknowledged'))] = [None, audit.sealed(lambda: ' '.join(assessment.messages()))]
        audit.record(user, action, operation, changes, label=label(operation, lines),
                     severity=AuditLog.Severity.CRITICAL if critical else AuditLog.Severity.NORMAL)


def voided(user, entry, reason, sites, label, check=None, noted=None, day=None):
    """The void of a daily record, a stock operation, a feeding or a movement of the store: one rule for
    all. It needs its reason, is refused when the record is voided already or dated before the backdating
    window on the clock of one of its sites (dates.sites_of gives a unit's; `day`: the day it counts from when that is not the
    record's own, farm.health.late), then stops counting
    (soft-deleted, with its reason), `check()` runs without it, and the activity log says "Voided" with the
    reason (and what `noted()` gives then: {label: value}, the questions a void of the stock answered). Inside the
    caller's transaction, with the record locked."""
    atomic.required('farm.stock.services.voided')
    reason = reason.strip()
    if not reason:
        raise ValidationError({'reason': _('Say why it is voided.')})
    if entry.is_deleted:
        raise ValidationError({NON_FIELD_ERRORS: _('This operation is already voided.')})
    for site in sites:
        if (day or entry.date) < site_earliest(site):
            raise ValidationError({NON_FIELD_ERRORS: too_old(_(
                'Operations older than %(days)d days cannot be voided.'))})
    entry.void_reason = reason
    entry.soft_delete(user)
    if check is not None:
        check()
    with audit.source_language():
        changes = {str(_('Reason for voiding')): [None, reason]}
        changes.update({label_: [None, value] for label_, value in (noted() if noted else {}).items()})
        audit.record(user, AuditLog.Action.VOID, entry, changes, label=label)


# ---- the operations ------------------------------------------------------------------------------
ANY_VERSION = object()      # a caller with no page behind it (a command): the batch as it is now

# What an average weight's column holds (StockMovement.avg_weight_g: 12 digits, 4 of them decimals).
MOST_GRAMS = Decimal(10) ** 8


def _quantize(grams):
    return Decimal(grams).quantize(GRAMS, rounding=ROUND_HALF_UP)


def record_input(user, **fields):
    """A new batch stocked (`_input`), for who may record stock operations."""
    access.require(user, RECORD)
    return _input(user, **fields)


def _input(user, *, species, input_stage, origin, day, lines, supplier=None, supplier_batch_ref='',
                 strain='', name='', expected_harvest_date=None, notes='', provenance='', year_class=None, ack=False,
                 size_mix_ack=False, water_type_ack=False, fallow_ack=False, token=None, withdrawal_ack=None, stocked_on=None,
                 opening=None, disease=None, medicine_before='', medicine_given=None, medicine_last_day=None,
                 medicine_prescription='', medicine_withdrawal_degree_days=None, medicine_withdrawal_days=None, replaces=None,
                 answer=None):
    """A new batch stocked into one or several units: `lines` = [(unit, fish, average weight in g)].
    The batch has no count of its own: its input lines are the count (STK-05). Its provenance is the origin's when
    the origin says it (the own hatchery, the farm's catch), else as given: required for a cleaner fish, whose
    report asks it. Its year class is as given, never defaulted (D-14). `stocked_on` and `opening` are an opening
    balance's (record_opening_balance), never a stocking's. `medicine_before` and what was given say whether the fish came
    inside a withdrawal (farm/health/arrival.py): the forms require the answer; blank is kept as "not asked"."""
    withdrawal_said = (medicine_withdrawal_degree_days, medicine_withdrawal_days)
    if medicine_before or medicine_given or medicine_last_day or medicine_prescription or withdrawal_said != (None, None):
        arrival.check_answer(medicine_before, medicine_given, medicine_last_day, medicine_prescription, day, withdrawal_said)
    units = [unit for unit, _count, _weight in lines]
    if len(set(units)) != len(units):
        raise ValidationError({'unit': _('Each unit can be listed once.')})
    entries = [Entry(unit, None, MovementKind.INPUT, count, avg_weight_g=_quantize(weight))
               for unit, count, weight in lines]
    batch = NewBatch({'species': species, 'input_stage': input_stage, 'origin': origin,
                      'provenance': provenance or PROVENANCE_OF_ORIGIN.get(origin, ''), 'year_class': year_class,
                      'supplier': supplier, 'supplier_batch_ref': supplier_batch_ref, 'strain': strain,
                      'name': name, 'expected_harvest_date': expected_harvest_date, 'notes': notes,
                      'medicine_before': medicine_before},
                     input_date=stocked_on, given={'medicine': medicine_given, 'last_day': medicine_last_day,
                                                   'prescription_ref': medicine_prescription,
                                                   'withdrawal': withdrawal_said})
    return _commit(user, OperationKind.INPUT, day, entries, withdrawal_ack=withdrawal_ack, ack=ack,
                   size_mix_ack=size_mix_ack, water_type_ack=water_type_ack, fallow_ack=fallow_ack, token=token,
                   new_batch=batch, opening=opening, replaces=replaces, answer=answer, **(disease or {}))


# Who may read stock operations, record them and void them (the pages and the readers ask the same). Every public writer below
# asks itself (core.access.require), so a caller that is not a page cannot skip it (the data-layering audit, L-6).
VIEW, RECORD, VOID = 'farm.view_stockoperation', 'farm.add_stockoperation', 'farm.delete_stockoperation'
LIMITS_PASSED = gettext_lazy('Limits gone past')
# What the log's rows said before: of a large recount while its limit was a tenth for every farm; in the catalogs for those
# rows.
LEGACY_LABELS = (gettext_noop('Count correction above a tenth of the book acknowledged'),
                 # before the same tick answered for a system's max biomass too (XCK-2)
                 gettext_noop('Above the max density, accepted'),
                 # ... and for the fish one unit at sea may hold (LAW-9)
                 gettext_noop('Above the max density or the system’s max biomass, accepted'),
                 # ... and for the law's density in an open cage and the site's permits (LAW-7, LAW-8)
                 gettext_noop('More fish than the unit or its system may hold, accepted'))
# The platform owner's right: the opening balance is theirs (it is the one record dated beyond the correction window).
OPENING_PERM = 'core.change_platformsettings'


def record_opening_balance(user, *, species, input_stage, origin, stocked_on, day, lines, year_class, document,
                           **fields):
    """Fish the farm already had when it started using the platform (F-197), registered by the platform owner: a new batch
    into one or several units (`lines` = [(unit, fish, average weight in g)] as on the takeover day), the operation dated
    `day`, the takeover day, inside the correction window like every record; the batch's stocking date `stocked_on` is the
    real one, any day up to the takeover day, beyond the window by design. The year class and the source document are
    required. Everything else is a stocking's (`record_input`), and voiding it voids its batch."""
    access.require(user, OPENING_PERM)
    errors = {}
    if year_class is None:
        errors['year_class'] = _('Give the year class of fish taken over.')
    if not document.strip():
        errors['document'] = _('Say which document the counts come from.')
    if stocked_on > day:
        errors['stocked_on'] = _('The fish were stocked on or before the takeover day.')
    if errors:
        raise ValidationError(errors)
    return _input(user, species=species, input_stage=input_stage, origin=origin, day=day, lines=lines,
                  year_class=year_class, stocked_on=stocked_on, opening={'document': document.strip()}, **fields)


def correct_batch(user, *, batch, year_class=None, provenance='', medicine_before=None, medicine_given=None,
                  medicine_last_day=None, medicine_prescription='', medicine_withdrawal_degree_days=None,
                  medicine_withdrawal_days=None, withdrawal_ack=None, seen=ANY_VERSION, **details):
    """Puts right what a batch says of itself (CORRECTED_FIELDS): its year class, whether its fish are farmed or
    wild-caught, and with `details` its name, supplier, the supplier's batch number, strain, expected harvest date and
    notes (XCK-6: a wrong supplier's number stayed for good, or cost a void of every record of the batch). A detail not
    given stays as stored. Origin, species, stage and stocking date are the stocking's: void it and stock again.

    Logged as an update of the batch with every value before and after, and the version moves on, so a report filed from
    it is told to need a correction. The provenance follows the origin where the origin says it, and is required for a
    bought cleaner fish. `medicine_before` (None: not said here) and what was given before they came: `_answer_medicine`.
    `seen`: the version of the batch the person's dialog showed: a batch corrected by someone else since is not changed
    over them (STK-8), and the same values sent again are what is stored."""
    access.require(user, RECORD)
    values = {'year_class': year_class, 'provenance': provenance, **details}
    if not values.keys() <= set(CORRECTED_FIELDS):
        raise TypeError(f'not corrected here: {sorted(values.keys() - set(CORRECTED_FIELDS))}')
    with transaction.atomic():
        # the lock reads as stored (the locks a write takes, `locked`): whether the person may read the batch is asked
        # of its sealed manager here, as their page reaches it (a batch with no line they read does not exist for them);
        # what a stocking in confidential work wrote is not theirs to put right either (`stocking_unseen`)
        if not Batch.all_objects.filter(pk=batch.pk).exists() or batch.stocking_unseen:
            raise ValidationError({NON_FIELD_ERRORS: [GUARD]})
        if medicine_before is not None and _answer_medicine(
                user, batch, medicine_before, medicine_given, medicine_last_day, medicine_prescription,
                (medicine_withdrawal_degree_days, medicine_withdrawal_days), withdrawal_ack, seen):
            seen = ANY_VERSION          # answered under the batch's lock, of the version they saw: its own change since
        found = locked(Batch, {batch.pk}).get(batch.pk)
        if found is None or found.is_deleted:
            raise ValidationError({'batch': _('This batch has been voided.')})
        said = PROVENANCE_OF_ORIGIN.get(found.origin)
        if said is not None:
            if provenance not in ('', said):
                raise ValidationError({'provenance': _('Fish of the own hatchery are farmed, fish caught in the wild '
                                                       'wild-caught.')})
            values['provenance'] = said
        elif found.species.is_cleaner_fish and not provenance:
            raise ValidationError({'provenance': _('Farmed or wild-caught? The cleaner-fish report asks it of every '
                                                   'cleaner fish.')})
        with audit.source_language():
            before = audit.snapshot(found, CORRECTED_FIELDS)
            if all(getattr(found, name) == value for name, value in values.items()):
                return found
            if seen is not ANY_VERSION and not unchanged(seen, found):
                raise ChangedMeanwhile(changed_meanwhile(Batch._meta.verbose_name))
            for name, value in values.items():
                setattr(found, name, value)
            found.full_clean(exclude=['code'])
            found.version += 1
            found.updated_by = user
            found.save()
            audit.record_update(user, found, before, audit.snapshot(found, CORRECTED_FIELDS))
    return found


def _answer_medicine(user, batch, answer, medicine, last_day, prescription_ref, withdrawal_said, withdrawal_ack, seen=ANY_VERSION):
    """Answers for a batch already here whether its fish were given medicine before they came (farm/health/arrival.py): a
    batch taken in before it was asked, an answer that was not known, one more medicine found out later. "Yes" adds the
    medicine named (none named: what is recorded stands); an answer that takes the place of "not known" voids that record;
    "No" and "Not known" are refused while a medicine is recorded, which is voided first, with its reason. Whatever the day:
    it says what was so when they came. Through the withdrawal guard, the fish locked as a treatment locks them: recorded
    harvests it brings inside a withdrawal, and held fish an answer frees, are asked about. `seen`: the version of the batch
    the person answered for. Returns whether anything was written (nothing: what they say is what is recorded)."""
    day, unit_ids = arrival.came(batch)
    if day is None:
        raise ValidationError({'batch': _('This batch has been voided.')})
    refuse_withheld(user, unit_ids)
    units, batch_ids = lock_fish(unit_ids, day, also={batch.pk})
    batch = Batch.all_objects.get(pk=batch.pk)
    if batch.is_deleted:
        raise ValidationError({'batch': _('This batch has been voided.')})
    recorded = arrival.rows(batch)
    known = [each for each in recorded if each.medicine_id is not None]
    named = bool(medicine or last_day or (prescription_ref or '').strip() or withdrawal_said != (None, None))
    if answer == batch.medicine_before and not named:
        return False
    if not answer:
        raise ValidationError({'medicine_before': _('An answer is not taken back: answer “Not known” when it is not.')})
    arrival.check_answer(answer, medicine, last_day, prescription_ref, day, withdrawal_said)
    if known and answer != MedicineBefore.GIVEN:
        raise ValidationError({'medicine_before': _(
            '%(medicines)s is recorded as given before they came: if that is wrong, void it first under Health › '
            'Treatments.') % {'medicines': ', '.join(sorted({each.what for each in known}))}})
    if any((each.medicine_id, each.end_date) == (medicine.pk, last_day) for each in known if medicine is not None):
        raise ValidationError({'medicine_given': _('It is recorded already with that last day.')})
    if seen is not ANY_VERSION and not unchanged(seen, batch):
        raise ChangedMeanwhile(changed_meanwhile(Batch._meta.verbose_name))

    def write():
        for each in recorded:
            if each.medicine_id is None:                # "not known", answered now
                with audit.source_language():
                    reason = str(_('Answered: %(answer)s') % {'answer': MedicineBefore(answer).label})
                voided(user, each, reason, (), arrival.label(each))
        written = arrival.write(user, batch, list(units.values()), day, answer, medicine, last_day, prescription_ref,
                                withdrawal_said)
        if batch.medicine_before != answer:
            arrival.answered(user, batch, answer)
        return written or batch

    withdrawal.guarded(user, batch_ids, earliest_today(units.values()), write, seen=withdrawal_ack)
    return True


def needs_notes(reason, notes):
    if reason == 'other' and not notes.strip():
        raise ValidationError({'notes': _('Say what it was: the reason is “other”.')})


def record_mortality(user, *, unit, batch, day, count, cause, measured_weight_kg=None, notes='', health_event=None,
                     token=None, withdrawal_ack=None, replaces=None, answer=None, held=None):
    """Fish found dead. They leave the book at the share's average; their weighed weight, when given,
    is kept as a separate fact. `health_event`: the event they died under, if any. `held`: a round's (`Held`)."""
    access.require(user, RECORD)
    needs_notes(cause, notes)
    entry = Entry(unit, batch, MovementKind.MORTALITY, -count, reason=cause, measured_weight_kg=measured_weight_kg)
    return _commit(user, OperationKind.MORTALITY, day, [entry], withdrawal_ack=withdrawal_ack, notes=notes, token=token,
                   health_event=health_event, replaces=replaces, answer=answer, held=held)


ROUND_ROWS = 200        # the most rows a mortality round lists and records, as a water round (farm.water.services.ROUND_ROWS)


@dataclass(frozen=True)
class DeadRow:
    """A row of a mortality round: what `record_mortality` is told of one batch in one unit."""
    unit: Tank
    batch: Batch
    count: int
    cause: str
    notes: str = ''
    answer: unusual.Answer | None = None
    withdrawal_ack: str | None = None


def death_key(token, unit, batch):
    """The key of one row of a mortality round, as a water round's (farm.water.services.row_key)."""
    return uuid.uuid5(token, f'mortality:{unit.pk}:{batch.pk}')


class RowsRefused(ValidationError):
    """What is said of the rows of a round, each on its own: {its place among them: the ValidationError of its write}."""

    def __init__(self, rows):
        super().__init__([message for error in rows.values() for message in error.messages])
        self.rows = rows


def write_rows(rows, write):
    """[`write(row)`] of a round's rows, in the caller's transaction and after its locks: all of them or none. Each is written in
    its own savepoint, so that what every row is refused for, or asked, is said at once (RowsRefused), not a row a press."""
    written, refused = [], {}
    for index, row in enumerate(rows):
        try:
            with transaction.atomic():
                written.append(write(row))
        except ValidationError as error:
            refused[index] = error
    if refused:
        raise RowsRefused(refused)
    return written


def record_mortality_round(user, *, day, rows, token=None):
    """The dead of one day in several units (`rows`: [DeadRow], a batch in a unit once), a mortality each, together or not at
    all; returns the operations. Each is `record_mortality`'s own, with its checks, its questions and their answers, so a
    round says and keeps what the same records made one by one do. Every batch and unit is locked first, in the one order of
    every stock write (`lock_fish`, `_places_locked`): two rounds, or a round and a transfer, take turns.

    Once for the round and not once a row: the locks with what they read (`Held`), and the medicine-withdrawal guard, which
    works every withdrawal of the fish out twice. Deaths only take fish out, so the rows together change a withdrawal only
    when one of them does: then nothing is kept and each row is written again inside its own guard, which puts the question on
    the row it is about (as in a dialog, after whatever else a row is refused for or asked)."""
    access.require(user, RECORD)
    if not rows:
        raise ValidationError({NON_FIELD_ERRORS: _('Enter the number of dead fish on at least one row, or 0 where '
                                                  'you looked and found none.')})
    if len(rows) > ROUND_ROWS:
        raise ValidationError({NON_FIELD_ERRORS: _('A round takes at most %(rows)d rows.') % {'rows': ROUND_ROWS}})
    if len({(row.unit.pk, row.batch.pk) for row in rows}) != len(rows):
        raise ValidationError({NON_FIELD_ERRORS: _('Each batch of a unit can be listed once.')})
    unit_ids, batch_ids = {row.unit.pk for row in rows}, {row.batch.pk for row in rows}
    with transaction.atomic():
        refuse_withheld(user, unit_ids, dated=(StockMovement, day))         # first, as _commit does
        units, fish = lock_fish(unit_ids, day, also=batch_ids)
        sites = _places_locked(units.values())
        keys = {row: death_key(token, row.unit, row.batch) if token is not None else None for row in rows}
        for key in keys.values():
            _already(key)
        check_date(day, units.values())         # the round's own day: said once, not on every row

        def write(held=None):
            return write_rows(rows, lambda row: record_mortality(
                user, unit=row.unit, batch=row.batch, day=day, count=row.count, cause=row.cause, notes=row.notes,
                answer=row.answer, withdrawal_ack=row.withdrawal_ack, token=keys[row], held=held))

        if not any(row.withdrawal_ack for row in rows):
            held = Held(locked(Batch, batch_ids), units, sites, raised.Asked(units.values(), day))
            try:
                return withdrawal.guarded(user, fish, earliest_today(units.values()), lambda: write(held), combining=True)
            except withdrawal.WithdrawalChanged:
                pass
        return write()


def cull_reasons(batch):
    """The reasons a fish of `batch` is culled for: a cleaner fish's are Mattilsynet's six causes (the cleaner-fish
    report's `uttak`), a production fish's the others. The database knows the list, not the batch's species."""
    return CLEANER_CULL_REASONS if batch.species.is_cleaner_fish else PRODUCTION_CULL_REASONS


def record_cull(user, *, unit, batch, day, count, reason, notes='', health_event=None, token=None, withdrawal_ack=None,
                replaces=None, answer=None, method='', medicine=None, by=''):
    """Fish taken out and killed (too small, deformed, sick), at the share's average. `health_event`: the
    event they were culled under, if any. `method` (CullMethod), `medicine` and `by`: how they were stunned and killed
    (akvakulturdriftsforskriften § 34), with what and by whom when it was not who records it; the dialog asks the method of a
    person, '' is "not recorded". Killed without being stunned is recorded as it happened: said, and critical in the log."""
    access.require(user, RECORD)
    if reason not in cull_reasons(batch):
        raise ValidationError({'reason': _('%(reason)s is not a reason to cull %(batch)s.') % {
            'reason': CullReason(reason).label, 'batch': batch.code}})
    needs_notes(reason, notes)
    if method == CullMethod.OTHER and not (notes or '').strip():
        raise ValidationError({'notes': _('Say how they were stunned and killed.')})
    if medicine is not None and method not in WITH_MEDICINE:
        raise ValidationError({'medicine': _('Only fish killed with an anaesthetic have one: choose how they were killed.')})
    entry = Entry(unit, batch, MovementKind.CULL, -count, reason=reason)
    return _commit(user, OperationKind.CULL, day, [entry], withdrawal_ack=withdrawal_ack, notes=notes, token=token,
                   health_event=health_event, replaces=replaces, answer=answer,
                   cull={'cull_method': method, 'cull_medicine': medicine, 'culled_by': (by or '').strip()})


def record_weighing(user, *, unit, batch, day, avg_weight_g=None, sample_count=None, sample_weight_kg=None,
                    notes='', token=None, withdrawal_ack=None, source=None, replaces=None, answer=None):
    """A sample weighed: the average of the fish of the batch in the unit, given directly or as a number
    of fish and their weight together (the usual bulk weighing, STK-42). From that day the share's
    biomass is its count times this average. `source`: how it was measured (farm.WeightSource; None: a sample
    weighed by hand)."""
    access.require(user, RECORD)
    if sample_count is not None and sample_weight_kg is not None:
        if avg_weight_g is not None:
            raise ValidationError({'avg_weight_g': _('Give the average or the sample, not both.')})
        avg_weight_g = _quantize(sample_weight_kg * 1000 / sample_count)
        if not 0 < avg_weight_g < MOST_GRAMS:
            # typed wrong, and no average the ledger can keep: said on the sample, never a failed write (STK-6)
            raise ValidationError({'sample_weight_kg': _(
                '%(count)s fish weighing %(kilos)s kg together make an average of %(grams)s g each: check the number of '
                'fish and their weight.') % {'count': number(sample_count), 'kilos': number(sample_weight_kg, 4),
                                             'grams': number(sample_weight_kg * 1000 / sample_count, 4)}})
    elif avg_weight_g is None or sample_count is not None or sample_weight_kg is not None:
        raise ValidationError({'avg_weight_g': _('Give the average weight, or the number of fish weighed and their '
                                                 'weight together.')})
    entry = Entry(unit, batch, MovementKind.WEIGHING, 0, avg_weight_g=_quantize(avg_weight_g),
                  sample_count=sample_count, sample_weight_kg=sample_weight_kg, weight_source=source)
    return _commit(user, OperationKind.WEIGHING, day, [entry], withdrawal_ack=withdrawal_ack, notes=notes, token=token,
                   replaces=replaces, answer=answer)


def _destinations(source, units):
    """The units fish move into: each once, none of them the source."""
    if not units:
        raise ValidationError({'destinations': _('Choose the unit the fish go into.')})
    if source in units:
        raise ValidationError({'destinations': _('The fish cannot move into the unit they leave.')})
    if len(set(units)) != len(units):
        raise ValidationError({'destinations': _('Each unit can be listed once.')})


def record_transfer(user, *, source, batch, day, legs, reason, notes='', ack=False, size_mix_ack=False,
                    water_type_ack=False, fallow_ack=False, handling_ack=None, plan_item=None, token=None, withdrawal_ack=None,
                    replaces=None,
                    answer=None, disease=None, course=None):
    """Fish of one batch moved out of `source` into one or several units: `legs` = [(unit, fish)]. A
    split is a transfer into several. Each leg is a pair of lines, out of the source and into its unit,
    whose fish add up to 0; the fish leave at the batch's average in the source and arrive with exactly
    the grams that left, so biomass is conserved too. The batch stays the same (owner decision Q7). `course`: farm.health.courses."""
    access.require(user, RECORD)
    _destinations(source, [unit for unit, _count in legs])
    needs_notes(reason, notes)
    entries = []
    for pair, (unit, count) in enumerate(legs, start=1):
        entries.append(Entry(source, batch, MovementKind.TRANSFER_OUT, -count, pair=pair, reason=reason))
        entries.append(Entry(unit, batch, MovementKind.TRANSFER_IN, count, pair=pair))
    return _commit(user, OperationKind.TRANSFER, day, entries, withdrawal_ack=withdrawal_ack, notes=notes, ack=ack,
                   size_mix_ack=size_mix_ack, water_type_ack=water_type_ack, fallow_ack=fallow_ack, token=token,
                   handling_ack=handling_ack,
                   plan_item=plan_item, replaces=replaces, answer=answer, course=course, **(disease or {}))


def record_grading(user, *, source, batch, day, outputs, remainder_avg_weight_g=None, notes='', ack=False,
                   size_mix_ack=False, water_type_ack=False, fallow_ack=False, handling_ack=None, token=None,
                   withdrawal_ack=None,
                   replaces=None, answer=None, disease=None, course=None):
    """The fish of one batch in `source` graded by size: `outputs` = [(unit, fish, measured average in g,
    size class)], each moved with its measured weight. A grading weighs the whole lot: the fish that stay
    in the source get their own measured average (required when any stay), so the outputs never take
    more than the book holds and the remainder never falls toward 0 g (the source's STK-24). The batch
    stays the same, the size class is on the line (owner decision Q6). One transaction for all outputs."""
    access.require(user, RECORD)
    _destinations(source, [unit for unit, _count, _weight, _size in outputs])
    with transaction.atomic():
        # the guard of the day before its book is read: "N fish stay" of a day inside a cell is the cell's (A1)
        refuse_withheld(user, [source.pk, *(unit.pk for unit, *_rest in outputs)], dated=(StockMovement, day))
        # The locks `_commit` takes, taken here first (the count that stays is read under them), in the order of every
        # write: the batches it can reach in one statement, then the units (verification of 27e554e, W-3: its own batch
        # and units first, then the reach, could cross another write's order into a deadlock).
        lock_fish([source.pk, *(unit.pk for unit, *_rest in outputs)], day, also={batch.pk})
        staying = read.share_on(source.pk, batch.pk, day, place=place_kept(replaces, day)).count - sum(
            count for _unit, count, *_rest in outputs)
        if staying > 0 and remainder_avg_weight_g is None:
            raise ValidationError({'avg_weight_g': _('%(count)s fish stay in %(unit)s: weigh them too.') % {
                'count': number(staying), 'unit': source.code}})
        entries = []
        for pair, (unit, count, weight, size_class) in enumerate(outputs, start=1):
            entries.append(Entry(source, batch, MovementKind.TRANSFER_OUT, -count, avg_weight_g=_quantize(weight),
                                 pair=pair, reason=TransferReason.GRADING, size_class=size_class))
            entries.append(Entry(unit, batch, MovementKind.TRANSFER_IN, count, pair=pair, size_class=size_class))
        if staying > 0:
            entries.append(Entry(source, batch, MovementKind.WEIGHING, 0,
                                 avg_weight_g=_quantize(remainder_avg_weight_g)))
        return _commit(user, OperationKind.GRADING, day, entries, withdrawal_ack=withdrawal_ack, notes=notes, ack=ack,
                       size_mix_ack=size_mix_ack, water_type_ack=water_type_ack, fallow_ack=fallow_ack, token=token,
                       handling_ack=handling_ack,
                       replaces=replaces, answer=answer, course=course, **(disease or {}))


def record_harvest(user, *, unit, batch, day, count, measured_weight_kg, facility=None, transport=None, vessel='',
                   everything=False, notes='', handling_ack=None, plan_item=None, token=None, withdrawal_ack=None,
                   purpose=HarvestPurpose.FOOD, loss_reason='', replaces=None, answer=None, disease=None):
    """Fish harvested: their count and their round (live) kilos as weighed, a fact of their own beside the
    book. The book loses the fish at the batch's average in the unit, and the last fish take whatever it
    holds, so a harvest is never refused for weighing more than the book says (the source's STK-29); the
    difference is the book's error. `everything`: the harvest empties the unit of this batch, and fish
    the book holds beyond the count are an unaccounted loss (a count adjustment of the same operation,
    taken before the harvest so the harvest takes the rest of the book); it is kept on the record
    (`HarvestRecord.emptied`), and no correction of an earlier record leaves fish there after it. Where the fish went is its
    HarvestRecord: the slaughter facility (required of fish for food and of fish sorted out at the slaughterhouse; none for
    fish destroyed or ensiled that went to none: `needs_facility`), the transport supplier and the wellboat or vehicle, and whether the
    fish go to food (`purpose`: food, unless destroyed or sent to ensilage; a harvest for food inside a medicine
    withdrawal is refused, `refuse_food`), and when not, why (`loss_reason`: from January 2027 they are reported as a loss
    with its cause; the dialog asks it, a harvest without one is said by the report). Cleaner fish are not harvested: they
    are culled at the end of their use, which their report asks the cause of."""
    access.require(user, RECORD)
    if loss_reason and purpose not in NOT_FOR_FOOD:
        raise ValidationError({'loss_reason': _('Only fish that do not go to food have a reason why.')})
    needs_notes(loss_reason, notes)
    if facility is None and needs_facility(purpose, loss_reason):
        raise ValidationError({'facility': _('Choose the slaughterhouse the fish were sorted out at.') if loss_reason else
                               _('Choose the slaughter facility the fish go to: fish for food always have one.')})
    if batch.species.is_cleaner_fish:
        raise ValidationError({'batch': _('Cleaner fish are not harvested: record their cull, with the reason “%(reason)s” '
                                          'at the end of their use.') % {'reason': CullReason.NOT_USED.label}})
    with transaction.atomic():
        # the guard of the day before its book is read: "Only N fish" of a day inside a cell is the cell's (A1)
        refuse_withheld(user, [unit.pk], dated=(StockMovement, day))
        _locked_for(OperationKind.HARVEST, day, {batch.pk}, {unit.pk})
        book = read.share_on(unit.pk, batch.pk, day, place=place_kept(replaces, day)).count
        if count > book:
            raise ValidationError({'count': _('Only %(available)s fish of %(batch)s are in %(unit)s on %(date)s.') % {
                'available': number(book), 'batch': batch.code, 'unit': unit.code, 'date': shown_date(day)}})
        entries = []
        if everything and count < book:
            entries.append(Entry(unit, batch, MovementKind.ADJUSTMENT, count - book,
                                 reason=AdjustmentReason.UNACCOUNTED_LOSS))
        entries.append(Entry(unit, batch, MovementKind.HARVEST, -count, measured_weight_kg=measured_weight_kg))
        return _commit(user, OperationKind.HARVEST, day, entries, withdrawal_ack=withdrawal_ack, notes=notes, token=token,
                       handling_ack=handling_ack, plan_item=plan_item, replaces=replaces, answer=answer, **(disease or {}),
                       harvest={'facility': facility, 'transport': transport, 'vessel': vessel.strip(),
                                'purpose': purpose, 'loss_reason': loss_reason, 'emptied': everything})


def _positive(count):
    """The fish an escape or a delivery takes out: at least one (a negative count would put fish in)."""
    if count < 1:
        raise ValidationError({'count': _('Give the number of fish: at least 1.')})


def record_escape(user, *, unit, batch, day, count, cause, suspected=False, found_time=None, health_status='',
                  recaptured=None, notes='', token=None, withdrawal_ack=None, replaces=None, answer=None):
    """Fish of `batch` escaped from `unit` (or are suspected to have: the count is then an estimate): `count` fish leave
    the book at the share's average, as a count adjustment of the reason escape, with its record: the cause (required of one
    that is certain), the time found, the health status of the fish and the fish recaptured as known now. Fiskeridirektoratet's notice is a
    report that reads the record (akvakulturdriftsforskriften § 38). § 38 wants a suspicion told at once, so one only suspected
    may have no number yet (`count` None): no fish leave the book, and nobody has to invent one."""
    access.require(user, RECORD)
    if not cause.strip() and not suspected:
        raise ValidationError({'cause': _('Say what caused it, or what is thought to have.')})
    if count is None and suspected:
        count = 0
    else:
        _positive(count or 0)
    entry = Entry(unit, batch, MovementKind.ADJUSTMENT, -count, reason=AdjustmentReason.ESCAPE)
    return _commit(user, OperationKind.ADJUSTMENT, day, [entry], withdrawal_ack=withdrawal_ack, notes=notes, token=token,
                   replaces=replaces, answer=answer, escape={
        'found_time': found_time, 'suspected': suspected, 'cause': cause.strip(),
        'health_status': health_status.strip(), 'recaptured': recaptured})


def record_count_correction(user, *, unit, batch, day, count_delta, reason, ack=False, size_mix_ack=False,
                            large_count_ack=False, token=None, withdrawal_ack=None, replaces=None, answer=None):
    """A recount of `batch` in `unit` on `day` found `count_delta` fish more (above 0) or fewer (below 0) than the book
    (REVIEW-06-08 M3): a count adjustment of the reason count_correction, with `reason`, the person's account of the
    count (required, kept as the operation's notes). It is neither a death nor an escape: the fish leave or join the book
    at the batch's average in the unit, the monthly biomass report counts them as its "counting error" (both ways), and no
    escape notice starts. Fish found were in the unit all along, so its status does not stop them, but they are asked
    about as an arrival is (above the max biomass, a size mix: `ack`, `size_mix_ack`); a recount finds fish of a batch
    the unit holds on that day, never of one it does not, and one that finds more than the farm's share of the book is asked
    again (`large_count_ack`), its log entry critical (`_check_count_corrections`, inside the write after its locks)."""
    access.require(user, RECORD)
    reason = reason.strip()
    if not reason:
        raise ValidationError({'reason': _('Say why the count differs from the book: how and when the fish were '
                                           'counted.')})
    if not count_delta:
        raise ValidationError({'count': _('Give the number of fish: at least 1.')})
    entry = Entry(unit, batch, MovementKind.ADJUSTMENT, count_delta, reason=AdjustmentReason.COUNT_CORRECTION)
    return _commit(user, OperationKind.ADJUSTMENT, day, [entry], notes=reason, ack=ack, size_mix_ack=size_mix_ack,
                   large_count_ack=large_count_ack, token=token, withdrawal_ack=withdrawal_ack, replaces=replaces,
                   answer=answer)


def record_delivery(user, *, unit, batch, day, count, destination, destination_site_number=None,
                    measured_weight_kg=None, handling_ack=None, notes='', token=None, withdrawal_ack=None,
                    replaces=None, answer=None, disease=None):
    """Live fish delivered out of the company, to `destination` (a customer, with the receiving site's lokalitetsnummer
    when it has one): they leave at the batch's average in the unit, their weighed kilos kept beside the book as a harvest's
    are. Moving fish alive is a transport, so the handling check runs its fast (too short a fast); fish sold alive may be
    eaten, so a medicine withdrawal in force in the unit is asked as for a harvest (the owner's decision 12 of
    19.11.2026: warned, ticked, stored and logged as critical, never blocked; check.WITHDRAWAL_OPERATIONS)."""
    access.require(user, RECORD)
    if not destination.strip():
        raise ValidationError({'destination': _('Say who received the fish.')})
    _positive(count)
    entry = Entry(unit, batch, MovementKind.DELIVERY, -count, measured_weight_kg=measured_weight_kg)
    return _commit(user, OperationKind.DELIVERY, day, [entry], withdrawal_ack=withdrawal_ack, notes=notes, token=token,
                   handling_ack=handling_ack, replaces=replaces, answer=answer,
                   delivery={'destination': destination.strip(), 'destination_site_number': destination_site_number},
                   **(disease or {}))


def void(user, operation, reason, withdrawal_ack=None, ack=False, size_mix_ack=False):
    """The undo: the operation stops counting, with its reason. Refused when later operations need its
    fish (the message names them), and for operations older than the backdating window. Voiding a
    stocking voids its batch too: the batch exists only through it. Fish it brings back that leave a unit over its
    capacity or holding a mix are asked about as an arrival is (step 5): `ack` and `size_mix_ack` answer, and the
    void's log entry keeps the answer (a voided operation has no live row of its own to keep it on)."""
    access.require(user, VOID)
    with transaction.atomic():
        operation = StockOperation.all_objects.select_for_update().get(pk=operation.pk)
        # Every line as stored: read through the sealed manager as the person, a line in confidential work (the leg of
        # a move into a trial's tank) escaped the guard, and its unit the locks and the stock check, which then never
        # read that tank's feedings and treatments (REVIEW-1 of core-fixes-6a, M4)
        with sealing.system('the stock void: every line of the operation, as stored'):
            lines = list(operation.movements.select_related('unit', 'batch'))
        refuse_withheld(user, {line.unit_id for line in lines}, [(StockMovement, [line.pk for line in lines])])
        batches, units, sharing = _locked_for(operation.kind, operation.date, {line.batch_id for line in lines},
                                              {line.unit_id for line in lines})
        _places_locked(units.values())                  # before a unit's status is saved (L2)

        def write():
            before = read.unit_counts(list(units))
            answered = {}

            def check():
                over, mixed = _validate(user, set(batches), set(units), operation.date, removed_op_id=operation.pk,
                                        asked=True)
                questions = {name: _asked(asked, user) for name, asked, ticked in (('over_capacity_ack', over, ack),
                                                                            ('size_mix_ack', mixed, size_mix_ack))
                             if asked and not ticked}
                if questions:
                    raise ValidationError(questions)
                with audit.source_language():
                    for field_name, asked in (('over_capacity_ack', over), ('size_mix_ack', mixed)):
                        if asked:
                            answered[str(StockOperation._meta.get_field(field_name).verbose_name)] = str(_('Yes'))
                    if over or mixed:
                        answered[str(LIMITS_PASSED)] = _logged([*over, *mixed])

            voided(user, operation, reason, sites_of(units.values()), label(operation, lines), check=check,
                   noted=lambda: answered)
            _follow_status(user, units, before, operation, void=True)
            if operation.kind == OperationKind.INPUT:
                for batch in batches.values():
                    for given in arrival.rows(batch):           # what came with the fish goes with them
                        voided(user, given, reason, (), arrival.label(given))
                    batch.soft_delete(user)
                    with audit.source_language():
                        audit.record_delete(user, batch)
            return operation

        # The fish leave or come back to the units and days of a course: through the withdrawal guard, which also
        # asks when the void combines held fish with fish that are not held, as a move does (the owner's decision 8).
        return withdrawal.guarded(user, set(batches) | sharing, earliest_today(units.values()), write,
                                  seen=withdrawal_ack, combining=True)
