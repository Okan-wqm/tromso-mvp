"""The one write path of the store (storage §3.4). Every operation is one function here and goes through
`_commit`, the only code that writes InventoryOperation and InventoryLine rows. In one transaction it:

1. locks the items, then the locations, each in primary-key order (two writers of one item or one
   location take turns; a feeding takes no lock: it never waits for the store);
2. refuses a form sent twice (its token) and checks what needs no folding: the date on the clock of every
   site it touches (the farm's dates, farm/stock/dates.py: not in the future, at most the correction window
   back), live locations, arrivals into active locations only, the lot of the item, a live supplier that
   supplies the item's category, lot number and expiry where the category needs them (owner decision
   Q-S5: not for feed, yes for medicines); a delivery from a blocked or suspended supplier, of an expired lot,
   or of medicated feed without its lot number or expiry is asked about, never refused (`_delivery_warnings`);
3. places the operation in its day at the time it happened (`_placed`: asked, with no default, when its day
   has a count at one of its locations, and of a count of a past day; one entered again in place of a voided
   one on its day at its locations keeps that one's time), and writes it and its lines, a lot the delivery
   (or count) names for the first time with them;
4. folds every item it touches, its lines alone (inventory/fold.py `made_short`), and refuses when a
   departure would take a lot in a location below 0, on its day or later, where it was not (a shortfall
   already in the book, past the correction window, is not this write's): a backdated operation is
   placed where it belongs and accepted only if every later day stays right. Feeding is not part of
   this check: it is drawn on read and never refuses or is refused (Q-S1). A count is refused too when it does
   not list a lot the book has in its location at its time (`_check_counted`);
5. writes the activity log.

A failure raises ValidationError (a dict of field to message: 'date', 'at', 'location', 'destination', 'lot',
'supplier', 'quantity', 'lines', 'reason', 'notes', 'replaces', one of DELIVERY_ACKS or NON_FIELD_ERRORS) and nothing
is written. A void
is the undo: the farm's one void (farm.stock.services.voided) and step 4 without the operation; a lot left
without live lines goes with it."""
from dataclasses import dataclass
from datetime import timedelta

from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.db import connection, transaction
from django.db.models import Q
from django.db.models.functions import Upper
from django.utils import timezone
from django.utils.translation import gettext as _

from core import access, audit
from core.models import AuditLog, EntryKey
from core.text import lower
from farm.models.feed import currency_code
from farm.models.site import zone_of
from farm.models.supplier import SupplyCategory
from farm.stock.dates import check_site_date, shown_date, site_today
from farm.stock.services import AlreadyRecorded, locked, needs_notes, voided
from farm.templatetags.feeding import amount

from . import read
from .fold import made_short, occurred, physical_end
from .models import (
    DELIVERY_ACKS, MEDICINE_UNITS, NOTED_WRITE_OFFS, CountSide, InventoryItem, InventoryLine, InventoryLot,
    InventoryOperation, LineKind, OperationKind, ReorderLevel, StorageLocation, Unit, WriteOffReason,
)

__all__ = ['AlreadyRecorded', 'count', 'issue', 'item_for', 'receive', 'return_to_supplier', 'transfer', 'void',
           'write_off']

ARRIVING = (LineKind.IN, LineKind.TRANSFER_IN)
# The kinds a medicine never leaves by (plan/medicine-stock/SPEC.md D12): a medicine given to fish is taken from the
# store with its treatment, and one handed back to the pharmacy is written off; so no medicine escapes a treatment and
# its withdrawal as an issue "for samples" (REVIEW-1 H2).
NOT_FOR_MEDICINES = (OperationKind.ISSUE, OperationKind.RETURN)


def lot_required(item):
    """Whether the lots of `item` need their number and expiry (owner decision Q-S5): a medicine's do; feed's may have
    neither."""
    return item.needs_lot


def free_issue_refused():
    """The words a medicine lot is refused with by an issue or a return to the supplier (SPEC 5.4)."""
    return _('A medicine leaves the store only for a treatment, as a write-off, a transfer or a count: one handed back '
             'to the pharmacy is written off as “Returned to the pharmacy”.')


@dataclass
class NewLot:
    """A lot a delivery or a count names by its number and expiry: found, or made, inside the transaction."""
    item: InventoryItem
    number: str
    expiry: object = None


@dataclass
class Entry:
    lot: object             # InventoryLot or NewLot
    location: StorageLocation
    kind: str
    quantity: object
    pair: int = None
    unit_cost: object = None
    currency: str = ''


# ---- items and lots ------------------------------------------------------------------------------
def item_for(product, user=None, unit=None):
    """The store's item of a product, a feed or a medicine, made the first time it is needed (a delivery, a count's
    found row, a reorder level). An advisory lock makes two writers take turns for it.

    A feed is weighed (kg). A medicine is counted in kg or L (`unit`), said when it has no item yet. Said otherwise
    later, it is refused while its item has a live line or a reorder level; while it has neither (a first delivery in
    the wrong unit, voided) the item is retired, its voided lines keeping the words they were written in, and a new one
    is made in the unit given (the fix round of SPEC v2, L4)."""
    from farm.models import Feed
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(hashtext('inventory_items'))")
        if isinstance(product, Feed):
            item = InventoryItem.objects.filter(feed=product).first()
            if item is None:
                item = InventoryItem.objects.create(feed=product, unit=Unit.KG, created_by=user, updated_by=user)
                with audit.source_language():
                    audit.record_create(user, item, audit.snapshot(item, ['feed', 'unit']))
            return item
        item = InventoryItem.objects.filter(medicine=product).first()
        if item is not None and unit and unit != item.unit:
            if (InventoryLine.objects.filter(lot__item=item, operation__is_deleted=False).exists()
                    or ReorderLevel.objects.filter(item=item).exists()):
                raise ValidationError({'lines': _('%(medicine)s is counted in %(unit)s in the store.') % {
                    'medicine': product, 'unit': item.get_unit_display()}})
            item.soft_delete(user)
            with audit.source_language():
                audit.record_delete(user, item, label=f'{item} ({item.unit})')
            item = None
        if item is None:
            if unit not in MEDICINE_UNITS:
                raise ValidationError({'lines': _('Say what %(medicine)s is counted in: kg or L.') % {
                    'medicine': product}})
            item = InventoryItem.objects.create(medicine=product, unit=unit, created_by=user, updated_by=user)
            with audit.source_language():
                audit.record_create(user, item, audit.snapshot(item, ['medicine', 'unit']))
        return item


def lot_label(lot):
    """A lot as messages name it: its number, else its expiry, else that it has none."""
    if lot.number:
        return lot.number
    if lot.expiry_date:
        return _('no number, expiring %(date)s') % {'date': shown_date(lot.expiry_date)}
    return _('no number')


def _check_lot(item, number, expiry):
    if lot_required(item) and (not number or expiry is None):
        raise ValidationError({'lines': _('A lot of %(category)s needs its number and its expiry date.') % {
            'category': lower(SupplyCategory(item.category).label)}})


def _resolve(user, wanted):
    """The InventoryLot of a NewLot: the live lot of the item with that number (any case), or, without a
    number, with that expiry; made when there is none. A known number with another expiry is refused."""
    number = wanted.number.strip()
    _check_lot(wanted.item, number, wanted.expiry)
    lots = InventoryLot.objects.filter(item=wanted.item)
    lot = (lots.annotate(upper=Upper('number')).filter(upper=number.upper()).first() if number
           else lots.filter(number='', expiry_date=wanted.expiry).first())
    if lot is not None:
        if number and wanted.expiry is not None and lot.expiry_date != wanted.expiry:
            raise ValidationError({'lines': (
                _('Lot %(lot)s of %(item)s is recorded with the expiry date %(date)s.') if lot.expiry_date else
                _('Lot %(lot)s of %(item)s is recorded without an expiry date.')) % {
                'lot': lot.number, 'item': wanted.item, 'date': shown_date(lot.expiry_date) if lot.expiry_date else ''}})
        return lot
    lot = InventoryLot.objects.create(item=wanted.item, number=number, expiry_date=wanted.expiry, created_by=user,
                                      updated_by=user)
    with audit.source_language():
        audit.record_create(user, lot, audit.snapshot(lot, ['item', 'number', 'expiry_date']), label=_lot_name(lot))
    return lot


def _lot_name(lot):
    """How the activity log names a lot: its item and number (English, like every log row)."""
    return f'{lot.item} · {lot.number or "-"}{f" · {lot.expiry_date.isoformat()}" if lot.expiry_date else ""}'


# ---- the one write path --------------------------------------------------------------------------
def _already(token):
    if token is not None:
        done = EntryKey.record_of(token, InventoryOperation)
        if done is not None:
            raise AlreadyRecorded(done)


def _commit(user, kind, day, entries, *, location=None, supplier=None, reference='', reason='', notes='',
            token=None, at=None, side=None, replaces=None, acks=()):
    """Writes an operation and its lines (see the module's docstring); returns the operation, placed in its day at the
    time it happened (`_placed`: `at`, `side`, `replaces`). `acks`: the names of DELIVERY_ACKS the person ticked."""
    with transaction.atomic():
        items = locked(InventoryItem, {entry.lot.item.pk for entry in entries}
                       | set(_items_at(location) if location is not None else ()))
        places = {entry.location.pk for entry in entries} | ({location.pk} if location is not None else set())
        locations = locked(StorageLocation, places)
        _already(token)
        _check_static(kind, day, entries, locations, supplier)
        for entry in entries:
            if isinstance(entry.lot, NewLot):
                entry.lot = _resolve(user, entry.lot)
            elif entry.lot.is_deleted:
                raise ValidationError({'lot': _('Lot %(lot)s was voided.') % {'lot': lot_label(entry.lot)}})
        seen = set()
        for entry in entries:
            key = (entry.lot.pk, entry.location.pk, entry.kind, entry.pair)
            if key in seen:
                raise ValidationError({'lines': _('Lot %(lot)s of %(item)s in %(location)s is listed twice.') % {
                    'lot': lot_label(entry.lot), 'item': entry.lot.item, 'location': entry.location.code}})
            seen.add(key)
        warned = _delivery_warnings(supplier, day, entries) if kind == OperationKind.RECEIPT else {}
        if any(name not in acks for name in warned):
            raise ValidationError({name: said for name, said in warned.items() if name not in acks})
        clock = locations[(location or entries[0].location).pk]     # the site whose clock `at` is read on
        ordered_at, replaces, entered, given = _placed(kind, day, places, clock, at, side, replaces)
        # entered again in its place: its order of entry (R3-H1), the moment it was recorded (R4-H1) and the mark of a
        # row written before inventory 0003 (an old count stands after every feeding of its day: R4-M2)
        kept = ({'entered': entered, 'placed_by': replaces.placed_by or replaces.created_at, 'legacy': replaces.legacy}
                if entered is not None else {})
        operation = InventoryOperation.objects.create(
            kind=kind, date=day, location=locations[location.pk] if location is not None else None,
            supplier=supplier, reference=reference.strip(), reason=reason, notes=notes.strip(),
            ordered_at=ordered_at, time_given=given, replaces=replaces, created_by=user, updated_by=user, **kept,
            **dict.fromkeys(warned, True))
        if token is not None:
            EntryKey.note(token, operation)
        InventoryLine.objects.bulk_create([
            InventoryLine(operation=operation, lot=entry.lot, location=locations[entry.location.pk], kind=entry.kind,
                          quantity=entry.quantity, pair=entry.pair, unit_cost=entry.unit_cost,
                          currency=entry.currency)
            for entry in entries])
        _check_timeline(set(items), new_op_id=operation.pk)
        if kind == OperationKind.COUNT:
            _check_counted(operation, entries)
        _log(user, AuditLog.Action.CREATE, operation, zone_of(clock.site))
        return operation


def _placed(kind, day, places, clock, at, side, replaces):
    """(the time it happened, the voided operation it is entered again in place of or None, the order of entry it keeps
    or None, whether the time was said): the truth is the time it happened (REVIEW-2 of core-fixes-3). The fold orders a
    day by it, so it decides which side of each count an entry is on; one answer about "the latest count" could not be
    right on a day with two counts among its locations (H2-1).

    `at` (a time of `day` on the clock of `clock`'s site, to the minute) is the time said; `side` ('before' or 'after')
    the side of the day's counts whose time was not given. Without them:
    - entered again in place of a voided operation of its kind (`replaces`, once) on the same day at the same
      locations, it keeps that one's time and its order of entry, and whether the time was said: a correction never
      moves an entry in time, also against a count of its minute (H1, REVIEW-1; R3-H1, REVIEW-3). The same time said
      again keeps the order of entry too. On another day or at other locations it is a new entry (H2-2);
    - a day that has a count at one of its locations, live or voided and not entered again yet (H2-3: what is entered
      while a count is out keeps its own time, and the count entered again keeps its own), asks, with no default: for a
      count whose time was not given (one written before inventory 0003, one placed now), only on which side of it the
      entry happened, which places it just before or just after it (the coordinator's call after REVIEW-3: ask the
      person instead of guessing); for a count with its time, the time, the day's timed counts listed;
    - a count of a past day asks its own time;
    - else the one rule for a time not given (fold.occurred, the coordinator's call on REVIEW-2): today, now; another
      day, its start: a count entered for that day later has it in its book (as it read before 5-G3)."""
    zone = zone_of(clock.site)
    now = timezone.now()
    stored = None
    if replaces is not None:
        stored = InventoryOperation.all_objects.select_for_update(of=('self',)).filter(pk=replaces.pk).first()
        if (stored is None or not stored.is_deleted or stored.kind != kind
                or InventoryOperation.all_objects.filter(replaces=stored).exists()):
            raise ValidationError({'replaces': _('Only a voided operation of the same kind is entered again in its '
                                                 'place, once.')})
    same = stored is not None and stored.date == day and _places_of(stored) == set(places)
    if same and at is None and side is None:
        return stored.ordered_at, stored, stored.entered, stored.time_given
    counts = list(InventoryOperation.all_objects.filter(Q(is_deleted=False) | Q(replaced_by__isnull=True),
                                                        kind=OperationKind.COUNT, date=day, location__in=places)
                  .exclude(pk=getattr(stored, 'pk', None)).select_related('location').order_by('ordered_at', 'entered'))
    untimed = [counted for counted in counts if not counted.time_given]
    timed = [counted for counted in counts if counted.time_given]
    asked = {}
    if untimed and side not in CountSide.values:
        asked['side'] = _('This day has a count whose time was not given: %(counts)s. Did this happen before or after '
                          'it?') % {'counts': ', '.join(_count_at(counted, zone) for counted in untimed)}
    before = untimed and side == CountSide.BEFORE
    if timed and at is None and not before:
        listed = ', '.join(_count_at(counted, zone) for counted in timed)
        asked['at'] = (_('This day has a count: %(counts)s. What time was it counted?') if kind == OperationKind.COUNT
                       else _('This day has a count: %(counts)s. What time did this happen?')) % {'counts': listed}
    if asked:
        raise ValidationError(asked)
    if before:                    # just before the first of them, after what the day held before it
        return untimed[0].ordered_at - timedelta(microseconds=1), stored, None, False
    if at is not None:
        moment, _said = occurred(day, at, now, zone)
        if moment > now:
            raise ValidationError({'at': _('That time has not come yet.')})
        if untimed:               # after them, whatever minute was said
            moment = max(moment, untimed[-1].ordered_at + timedelta(microseconds=1))
        if same and moment == stored.ordered_at:
            return moment, stored, stored.entered, True
        return moment, stored, None, True
    if untimed:                   # just after the last of them
        return untimed[-1].ordered_at + timedelta(microseconds=1), stored, None, False
    if kind == OperationKind.COUNT and day != site_today(clock.site):
        raise ValidationError({'at': _('What time was it counted?')})
    moment, _said = occurred(day, None, now, zone)
    return moment, stored, None, False


def _places_of(operation):
    """The locations an operation touches: its lines', and a count's own."""
    places = set(operation.lines.values_list('location_id', flat=True))
    return places | ({operation.location_id} if operation.location_id else set())


def _count_at(counted, zone):
    """A count as the questions list it: its location and its time on the clock the answer is read on, or that its
    time was not given (R3-M1 of REVIEW-3 of core-fixes-3)."""
    if counted.time_given:
        said = _('%(location)s at %(time)s') % {'location': counted.location.code,
                                                'time': timezone.localtime(counted.ordered_at, zone).strftime('%H:%M')}
    else:
        said = _('%(location)s (time not given)') % {'location': counted.location.code}
    if counted.is_deleted:
        said = _('%(count)s (voided, not entered again yet)') % {'count': said}
    return said


def said_time(operation, zone):
    """The time an operation happened as the log and the ledger say it: HH:MM on `zone`'s clock, or '' when it is not
    in its own day; '' too for a time not given, which is said as such where it is shown (REVIEW-4 NIT)."""
    if not operation.time_given:
        return ''
    local = timezone.localtime(operation.ordered_at, zone)
    return local.strftime('%H:%M') if local.date() == operation.date else ''


def _items_at(location):
    """The items that ever had a line in `location` (a count sets them all)."""
    return InventoryItem.all_objects.filter(lots__lines__location=location).values_list('pk', flat=True).distinct()


def _check_static(kind, day, entries, locations, supplier):
    for place in locations.values():
        if place.is_deleted:
            raise ValidationError({'location': _('%(location)s is deleted.') % {'location': place.code}})
    check_site_date(day, [place.site for place in locations.values()])
    for entry in entries:
        place = locations[entry.location.pk]
        if entry.kind in ARRIVING and place.status != StorageLocation.Status.ACTIVE:
            field = 'destination' if entry.kind == LineKind.TRANSFER_IN else 'location'
            raise ValidationError({field: _('%(location)s is inactive: it takes no new stock.') % {
                'location': place.code}})
    if supplier is not None:
        if supplier.is_deleted:
            raise ValidationError({'supplier': _('%(supplier)s is deleted.') % {'supplier': supplier}})
        for entry in entries:
            category = entry.lot.item.category
            if category not in supplier.supplies:
                raise ValidationError({'supplier': _('%(supplier)s is not a supplier of %(category)s (Purchasing › '
                                                     'Suppliers).') % {
                    'supplier': supplier, 'category': lower(SupplyCategory(category).label)}})


def _delivery_warnings(supplier, day, lines):
    """{name of DELIVERY_ACKS: [what is unusual]} of a delivery (`lines`: what has a `lot`): the farm decides, so it is
    asked for a tick and never refused (5-G2, 5-G4, 5-G10; Q-S5 leaves a feed's lot number and expiry optional). The lot
    is the one recorded, so a known lot named without its date is asked about by the date it has."""
    found = {}
    if supplier.status in (supplier.Status.SUSPENDED, supplier.Status.BLOCKED):
        found['supplier_ack'] = [_('%(supplier)s is marked “%(status)s” (Purchasing › Suppliers).') % {
            'supplier': supplier, 'status': supplier.get_status_display()}]
    for lot in dict.fromkeys(line.lot for line in lines):
        if lot.expiry_date is not None and lot.expiry_date < day:
            found.setdefault('expired_ack', []).append(
                _('%(item)s, lot %(lot)s, expired on %(date)s, before this delivery.') % {
                    'item': lot.item, 'lot': lot.number or _('no number'), 'date': shown_date(lot.expiry_date)})
        feed = lot.item.feed
        if feed is not None and feed.feed_type == feed.Type.MEDICATED and not (lot.number and lot.expiry_date):
            found.setdefault('no_lot_ack', []).append(
                _('%(item)s is a medicated feed: without its lot number and expiry date (%(lot)s) a recalled lot cannot be '
                  'traced to the fish that ate it.') % {'item': lot.item, 'lot': lot_label(lot)})
    return found


def _check_timeline(item_ids, new_op_id=None, removed_op_id=None):
    """Step 4: the physical book of every item (its lines alone) taken below 0 by no departure the write makes short
    (`fold.made_short`: a shortfall already in the book, a past one no void can reach any more, is not this write's,
    and stops only a write that deepens it: M2, REVIEW-1 of core-fixes-3); and no void gives a deleted location back
    what it took out of it. Stock a deleted location holds again by itself (a feeding voided, a delivery dated before
    the feedings that emptied it) is not the write's: the overview names it and `check_inventory` too, and it stops
    nothing (INV-3: every later write of that feed was refused, at other sites as well; a new operation cannot name a
    deleted location, `_check_static`). `new_op_id`: the operation written, `removed_op_id`: the one voided."""
    lines, counts = read.physical_lines(list(item_ids))
    if removed_op_id is not None:
        before_lines, before_counts = read.physical_lines(list(item_ids), also=removed_op_id)
    else:
        before_lines = {item: [line for line in found if line.op.id != new_op_id] for item, found in lines.items()}
        before_counts = [op for op in counts if op.id != new_op_id]
    for item_id in item_ids:
        shortfall = made_short(lines.get(item_id, []), counts, before_lines.get(item_id, []), before_counts)
        if shortfall is not None:
            raise _explain(shortfall, new_op_id)
    if removed_op_id is None:
        return
    touched = StorageLocation.all_objects.filter(Q(lines__operation=removed_op_id) | Q(counts=removed_op_id), is_deleted=True)
    deleted = {place.pk: place for place in touched.select_related('site')}
    if not deleted:
        return
    for item_id, fold in read.folds(InventoryItem.all_objects.filter(pk__in=item_ids)).items():
        before = physical_end(before_lines.get(item_id, []), before_counts)
        after = physical_end(lines.get(item_id, []), counts)
        for bucket in fold.segments:
            place = deleted.get(bucket[0])
            if (place is not None and after.get(bucket, 0) > before.get(bucket, 0)
                    and fold.balance(bucket, site_today(place.site)) > 0):
                raise ValidationError({NON_FIELD_ERRORS: _(
                    '%(location)s is deleted and would hold stock again: restore it first.') % {
                    'location': place.code}})


def _check_counted(operation, entries):
    """A count answers for every lot the book has in its location just before it (`read.count_variances`, the count
    written, its location locked): one it does not list would be set to 0 without a word, so it is refused and named
    (INV-1: a lot delivered after the dialog was drawn, a dialog sent before its lots were listed). A lot that came after
    the count's time is not in that book."""
    listed = {entry.lot.pk for entry in entries}
    left_out = [_('%(item)s, lot %(lot)s (%(quantity)s %(unit)s)') % {
        'item': lot.item, 'lot': lot_label(lot), 'quantity': amount(book), 'unit': lot.item.get_unit_display()}
        for lot, book, _counted, _difference in read.count_variances(operation) if book and lot.pk not in listed]
    if left_out:
        raise ValidationError({'lines': _('The book also has %(lots)s in %(location)s: count it too, 0 when none is '
                                          'left.') % {'lots': '; '.join(left_out), 'location': operation.location.code}})


def _explain(shortfall, new_op_id):
    """The Shortfall as a message a person can act on, on the field it concerns."""
    line = shortfall.line
    lot = InventoryLot.all_objects.select_related('item__feed', 'item__medicine').get(pk=line.lot)
    place = StorageLocation.all_objects.get(pk=line.location)
    params = {'available': amount(shortfall.available), 'unit': lot.item.get_unit_display(), 'item': lot.item,
              'lot': lot_label(lot), 'location': place.code, 'date': shown_date(line.op.day),
              'operation': lower(OperationKind(line.op.kind).label)}
    if line.op.id == new_op_id:
        return ValidationError({'quantity': _(
            'Only %(available)s %(unit)s of %(item)s, lot %(lot)s, are in %(location)s on %(date)s.') % params})
    return ValidationError({NON_FIELD_ERRORS: _(
        'The %(operation)s of %(date)s from %(location)s would be left without its stock: only %(available)s '
        '%(unit)s of %(item)s, lot %(lot)s, would be there. Void that operation first, or correct this one.')
        % params})


def describe(line):
    """One line of an operation for the activity log, in English like every log row."""
    text = f'{line.location.code} · {line.lot.item} · lot {line.lot.number or "-"}'
    if line.lot.expiry_date:
        text += f' (expires {line.lot.expiry_date.isoformat()})'
    sign = '' if line.kind == LineKind.COUNT else ('+' if line.quantity > 0 else '')
    text += (f': {audit.english(LineKind(line.kind).label).lower()} {sign}{line.quantity.normalize():f} '
             f'{audit.english(Unit(line.lot.item.unit).label)}')
    if line.unit_cost is not None:
        text += f' at {line.unit_cost.normalize():f} {line.currency}'
    return text


def label(operation, lines=None):
    """How the activity log names an operation: what, where, which items and lots, when; a search for a
    location's code, a feed's or a lot's number finds it."""
    lines = lines if lines is not None else list(operation.lines.select_related('location', 'lot__item__feed',
                                                                                 'lot__item__medicine'))
    places = [line.location.code for line in lines] or ([operation.location.code] if operation.location_id else [])
    lots = ', '.join(dict.fromkeys(f'{line.lot.item.tag} {line.lot.number or "-"}' for line in lines))
    return ' · '.join(part for part in (audit.english(operation.get_kind_display()), ', '.join(dict.fromkeys(places)),
                                        lots, operation.date.isoformat()) if part)


def _log(user, action, operation, zone):
    lines = list(operation.lines.select_related('location', 'lot__item__feed', 'lot__item__medicine'))
    with audit.source_language():
        names = ['kind', 'date', 'location', 'supplier', 'reference', 'notes']
        changes = {label_: [None, value] for label_, value in audit.snapshot(operation, names).items()
                   if value is not None}
        if operation.reason:
            changes[str(_('Reason'))] = [None, audit.message(operation.reason_label())]
        changes[str(_('Lines'))] = [None, '; '.join(describe(line) for line in lines) or '-']
        changes[str(_('Happened at'))] = [None, said_time(operation, zone) or audit.message(_('time not given'))]
        if operation.replaces_id:
            changes[str(_('Entered again in place of'))] = [None, label(operation.replaces)]
        accepted = [name for name in DELIVERY_ACKS if getattr(operation, name)]
        if accepted:
            said = _delivery_warnings(operation.supplier, operation.date, lines)
            for name in accepted:
                changes[str(InventoryOperation._meta.get_field(name).verbose_name)] = [None, ' '.join(said[name])]
        audit.record(user, action, operation, changes, label=label(operation, lines),
                     severity=AuditLog.Severity.CRITICAL if accepted else AuditLog.Severity.NORMAL)


# ---- the operations ------------------------------------------------------------------------------
# Who may record a store operation and void one (inventory/views.py asks the same); asked here too (the data-layering
# audit, L-6).
RECORD, VOID = 'inventory.add_inventoryoperation', 'inventory.delete_inventoryoperation'


def receive(user, *, supplier, day, lines, reference='', notes='', token=None, at=None, side=None, replaces=None,
            units=None, acks=()):
    """A delivery from a supplier: `lines` = [(product, lot number, expiry, location, quantity, unit cost,
    currency)], a product a feed or a medicine; a lot named for the first time is made, a known one reused (its expiry
    must agree). `units`: {medicine: 'kg' or 'l'}, what a medicine the store never held is counted in (item_for).
    `acks`: what the person ticked of what is asked (DELIVERY_ACKS, `_delivery_warnings`)."""
    access.require(user, RECORD)
    if not lines:
        raise ValidationError({'lines': _('List what was delivered.')})
    given = [(product, number, expiry, location, quantity, unit_cost, (currency or '').strip().upper())
             for product, number, expiry, location, quantity, unit_cost, currency in lines]
    for *_line, unit_cost, currency in given:
        if currency:
            try:
                currency_code(currency)      # the database check's rule (G-B: "kr" was a server error)
            except ValidationError as error:
                raise ValidationError({'lines': error.messages}) from None
        if (unit_cost is None) != (not currency):
            raise ValidationError({'lines': _('A unit cost needs its currency, and a currency a unit cost.')})
    entries = [Entry(NewLot(item_for(product, user, (units or {}).get(product)), number, expiry), location,
                     LineKind.IN, quantity, unit_cost=unit_cost, currency=currency)
               for product, number, expiry, location, quantity, unit_cost, currency in given]
    return _commit(user, OperationKind.RECEIPT, day, entries, supplier=supplier, reference=reference, notes=notes,
                   token=token, at=at, side=side, replaces=replaces, acks=acks)


def _departure(user, kind, *, location, lot, day, quantity, notes='', token=None, **fields):
    return _commit(user, kind, day, [Entry(lot, location, LineKind.OUT, -quantity)], notes=notes, token=token,
                   **fields)


def _free_issue(lot):
    """Refuses a medicine lot to an issue or a return to the supplier (NOT_FOR_MEDICINES; SPEC 5.4)."""
    if lot.item.medicine_id is not None:
        raise ValidationError({'lot': free_issue_refused()})


def issue(user, *, location, lot, day, quantity, reason, notes='', token=None, at=None, side=None, replaces=None):
    """Taken out for a use other than feeding (samples, maintenance); never a medicine (_free_issue)."""
    access.require(user, RECORD)
    _free_issue(lot)
    needs_notes(reason, notes)
    return _departure(user, OperationKind.ISSUE, location=location, lot=lot, day=day, quantity=quantity,
                      reason=reason, notes=notes, token=token, at=at, side=side, replaces=replaces)


def write_off(user, *, location, lot, day, quantity, reason, notes='', token=None, at=None, side=None, replaces=None):
    """Thrown away (expired, damaged, contaminated, spilled), or handed in: a medicine to the pharmacy, anything for
    destruction, who received it said in the notes (NOTED_WRITE_OFFS; SPEC N3)."""
    access.require(user, RECORD)
    needs_notes(reason, notes)
    if reason in NOTED_WRITE_OFFS and not notes.strip():
        raise ValidationError({'notes': _('Say who received it, with their document number.')})
    if reason == WriteOffReason.RETURNED_TO_PHARMACY and lot.item.medicine_id is None:
        raise ValidationError({'reason': _('Only a medicine is returned to the pharmacy.')})
    return _departure(user, OperationKind.WRITE_OFF, location=location, lot=lot, day=day, quantity=quantity,
                      reason=reason, notes=notes, token=token, at=at, side=side, replaces=replaces)


def return_to_supplier(user, *, location, lot, day, quantity, supplier, reference='', notes='', token=None,
                       at=None, side=None, replaces=None):
    """Sent back to a supplier: it leaves the store (the source's return added stock, STR-03); never a medicine, which
    is written off as returned to the pharmacy (_free_issue)."""
    access.require(user, RECORD)
    _free_issue(lot)
    return _departure(user, OperationKind.RETURN, location=location, lot=lot, day=day, quantity=quantity,
                      supplier=supplier, reference=reference, notes=notes, token=token, at=at, side=side,
                      replaces=replaces)


def transfer(user, *, source, lot, destination, day, quantity, notes='', token=None, at=None, side=None, replaces=None):
    """A lot moved from one location to another, on the same site or another one (owner decision Q-S6),
    dated on both sites' clocks: a pair of lines, out and in, of the same lot."""
    access.require(user, RECORD)
    if destination == source:
        raise ValidationError({'destination': _('Choose another location than the one it leaves.')})
    entries = [Entry(lot, source, LineKind.TRANSFER_OUT, -quantity, pair=1),
               Entry(lot, destination, LineKind.TRANSFER_IN, quantity, pair=1)]
    return _commit(user, OperationKind.TRANSFER, day, entries, notes=notes, token=token, at=at, side=side,
                   replaces=replaces)


def count(user, *, location, day, lines, found=(), notes='', token=None, at=None, side=None, replaces=None,
          units=None):
    """One location counted at a time of `day` (`at`; asked of a past day): `lines` = [(lot, quantity counted)], `found` =
    [(product, lot number, expiry, quantity)] for lots the book did not have there (a lot never delivered is made, its
    supplier unknown; `units` as for a delivery). Every lot the book has there at that time is in one of them, 0 when none
    is left; one that is not refuses the count and is named (`_check_counted`). One person records it, no approval
    (owner decision Q-S7); the variance is read, never stored."""
    access.require(user, RECORD)
    entries = [Entry(lot, location, LineKind.COUNT, quantity) for lot, quantity in lines]
    entries += [Entry(NewLot(item_for(product, user, (units or {}).get(product)), number, expiry), location,
                      LineKind.COUNT, quantity)
                for product, number, expiry, quantity in found]
    return _commit(user, OperationKind.COUNT, day, entries, location=location, notes=notes, token=token, at=at,
                   side=side, replaces=replaces)


def void(user, operation, reason):
    """The undo: the operation stops counting, with its reason, within the backdating window of its sites.
    Refused when a later departure needs its stock (the message names it); a lot left without live lines
    is voided with it. It locks as `_commit` does, the items, then the locations, then the operation (an entry
    entered again in its place locks it last too: H2-10, REVIEW-2 of core-fixes-3, a second Void from a stale page
    racing its Enter again was a deadlock); its lines, which never change, say which."""
    access.require(user, VOID)
    with transaction.atomic():
        lines = list(InventoryLine.objects.filter(operation=operation.pk).select_related('location__site',
                                                                                          'lot__item__feed',
                                                                                          'lot__item__medicine'))
        counted = InventoryOperation.all_objects.filter(pk=operation.pk).values_list('location_id', flat=True).first()
        item_ids = {line.lot.item_id for line in lines}
        if counted:
            item_ids |= set(_items_at(counted))
        locked(InventoryItem, item_ids)
        places = locked(StorageLocation, {line.location_id for line in lines} | ({counted} if counted else set()))
        operation = InventoryOperation.all_objects.select_for_update(of=('self',)).get(pk=operation.pk)
        voided(user, operation, reason, [place.site for place in places.values()], label(operation, lines),
               check=lambda: _check_timeline(item_ids, removed_op_id=operation.pk))
        for lot in {line.lot for line in lines}:
            if not InventoryLine.objects.filter(lot=lot, operation__is_deleted=False).exists():
                lot.soft_delete(user)
                with audit.source_language():
                    audit.record_delete(user, lot, label=_lot_name(lot))
        return operation
