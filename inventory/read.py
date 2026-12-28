"""Reading the store: the rows the fold needs (inventory/fold.py), loaded once per page, and the figures the
pages show, all computed on read from the live lines and the feeding records; nothing is stored.

- on hand: what a bucket (a lot in a location) holds at the end of its site's today;
- days of cover = feed on hand at a site ÷ the kilos fed a day there over the last WEEK days, or over the days since the
  feed was first given there when it is newer (INV-V4: a feed started today read 7 times too much);
- low stock: on hand of a feed in a location below its reorder level (owner decision Q-S4); a medicine has none (LAW-2);
- left over: a medicine's lot with stock once every treatment that took from it is over (inventory/ordered.py);
- over capacity: on hand of the items counted in a location's capacity unit above its capacity (Q-S2);
- expiring: lots with stock whose expiry is within the platform setting's days (core.platform.expiry_warning_days, 30
  until the farm sets another); expired: lots with stock past it;
- uncovered feeding: kilos fed beyond the book at a site, within the backdating window, where recording
  the missing delivery fixes it (Q-S1); older days stay on the item's page;
- value: on hand × what the lot cost when it was delivered, per currency, never added across currencies.
"""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Q, Sum

from core import sealing
from core.platform import expiry_warning_days
from farm.feeding import read as feeding_read
from farm.models import Feed, FeedingRecord, Site
from farm.models.site import zone_of
from farm.stock.dates import site_earliest, site_today

from . import ordered
from .fold import ZERO, Folded, Line, Lot, Op, Place, occurred
from .models import (
    InventoryItem, InventoryLine, InventoryLot, InventoryOperation, OperationKind, ReorderLevel, StorageLocation,
)

WEEK = 7


def _op(operation):
    """The operation as the fold reads it: its place in its day's order is the time it happened (`ordered_at`), then
    the order it was entered in (`entered`: two of one minute). A count written before inventory 0003 (`legacy`; one
    entered again in its place keeps the mark) is old: it stands after every feeding of its day, as main read it
    (R4-M2 of REVIEW-4)."""
    return Op(operation.pk, operation.kind, operation.date, (operation.ordered_at, operation.entered),
              operation.location_id, operation.placed_by or operation.created_at, operation.legacy)


LEGACY = 'legacy'     # `written`: the rows the migrations marked written before (inventory 0003, farm 0063)


def _written(rows, written, prefix=''):
    """`rows` written before: all (None), those the migrations marked (LEGACY), or those entered before a moment."""
    if written is None:
        return rows
    if written == LEGACY:
        return rows.filter(**{f'{prefix}legacy': True})
    return rows.filter(**{f'{prefix}created_at__lt': written})


@sealing.reads_as_system('the store')    # the book: every count, whoever looks (counts are never hidden)
def _counts(also=None, written=None):
    """The live counts, and the operation `also` (a void's, voided meanwhile) when it is one; `written`: see
    `_written`."""
    live = Q(is_deleted=False) | Q(pk=also) if also is not None else Q(is_deleted=False)
    rows = _written(InventoryOperation.all_objects.filter(live, kind=OperationKind.COUNT), written)
    return [_op(op) for op in rows]


def _places():
    return {pk: Place(pk, site_id, code)
            for pk, site_id, code in StorageLocation.all_objects.values_list('pk', 'site_id', 'code')}


@sealing.reads_as_system('the store')    # the book: every line, a taking for confidential work too (SPEC 2.8a)
def _lines(items=None, exclude_op=None, also=None, written=None):
    """{item id: [fold.Line]} of the live operations (and of `also`, a void's, voided meanwhile; `written`: see
    `_written`)."""
    live = Q(operation__is_deleted=False) | Q(operation=also) if also is not None else Q(operation__is_deleted=False)
    rows = InventoryLine.objects.filter(live).select_related('operation', 'lot')
    if items is not None:
        rows = rows.filter(lot__item__in=items)
    rows = _written(rows, written, 'operation__')
    if exclude_op is not None:
        rows = rows.exclude(operation=exclude_op)
    found = defaultdict(list)
    ops = {}
    for row in rows:
        op = ops.setdefault(row.operation_id, _op(row.operation))
        found[row.lot.item_id].append(Line(row.pk, op, row.lot_id, row.location_id, row.kind, row.quantity))
    return found


SITE = 'unit__production_department__site_id'


@sealing.reads_as_system('the store')    # feed drawn from the store is a stock figure: every feeding counts (review F5)
def feeding_days(*, feed_ids=None, site=None, item=None, first=None, last=None):
    """The feed given per site, feed and day (farm.feeding.read.given), by the site of the unit's department: rows
    {'feed_id', SITE, 'date', 'kg'}, the newest day first. What the store draws on a feed; the Stock tab's book and the
    overview read it here, one query each (the data-layering audit, L-8)."""
    rows = FeedingRecord.objects.filter(unit__production_department__site__isnull=False)
    for wanted, lookup in ((feed_ids, 'feed_id__in'), (site, SITE), (item, 'feed__inventory_items'),
                           (first, 'date__gte'), (last, 'date__lte')):
        if wanted is not None and wanted != '':
            rows = rows.filter(**{lookup: wanted})
    # Read here, inside the system's reading (a queryset handed back would be read later, as the person).
    return list(rows.order_by().values('feed_id', SITE, 'date').annotate(kg=feeding_read.given())
                .order_by('-date', SITE, 'feed_id'))


@sealing.reads_as_system('the store')    # feed drawn from the store is a stock figure: every feeding counts (review F5)
def _feeding(feed_ids, written=None):
    """{feed id: [(site id, day, (its time, when it was recorded), kg)]} of the live feeding records, by the site of the
    unit's department, each at the time it happened on its site's clock (fold.occurred: its time, else the minute it was
    recorded on its own day, else the start of its day; R3-H2 of REVIEW-3 of core-fixes-3, the coordinator's call: the
    truth is the time it happened, for feeding too), a record of several meals at its last meal's (its time is "the time
    of the feeding, or of its last meal"); one farm 0063 marked written before it (`legacy`), before its day's counts as
    main drew it (no time: None). `written`: see `_written`."""
    if written is None:
        only = None
    elif written == LEGACY:
        only = Q(legacy=True)
    else:
        only = Q(created_at__lt=written)
    zones = {site.pk: zone_of(site) for site in Site.all_objects.all()}
    found = defaultdict(list)
    for row in feeding_read.given_each(feed_ids, only):
        if row['kg']:
            recorded = row['placed_by'] or row['created_at']       # entered again: the voided record's place
            if row['legacy']:
                at = None              # written before farm 0063: before its day's counts, as main drew it
            else:
                at = (occurred(row['date'], row['time'], recorded, zones[row[SITE]])[0], recorded)
            found[row['feed_id']].append((row[SITE], row['date'], at, row['kg']))
    return found



def folds(items=None, written=None, legacy=False, also_counts=()):
    """{item id: fold.Folded} of these items (InventoryItem rows; None: every item). `written`: the operations and the
    feeding written before (`_written`: the migrations' mark, or a moment), and `legacy`: read as before 5-G3
    (`integrity.reading_changes`); `also_counts`: counts not written, folded with the others (`book_at`)."""
    items = list(InventoryItem.all_objects.all() if items is None else items)
    lines = _lines(items, written=written)
    counts = _counts(written=written) + list(also_counts)
    places = _places()
    feeding = _feeding([item.feed_id for item in items if item.feed_id], written)
    lots = defaultdict(dict)
    for lot in InventoryLot.all_objects.filter(item__in=items):
        lots[lot.item_id][lot.pk] = Lot(lot.pk, lot.number, lot.expiry_date)
    return {item.pk: Folded(lines.get(item.pk, []), counts, feeding.get(item.feed_id, []), lots[item.pk], places,
                            legacy=legacy)
            for item in items}


@sealing.reads_as_system('the store')    # feed drawn from the store is a stock figure: every feeding counts (review F5)
def undelivered():
    """{feed: fold.Folded} of the feeds that were fed (a live feeding record on a site) and have no item in the store:
    an item is made at a feed's first delivery or reorder level (services.item_for), so a feed never delivered had no
    fold and its feeding was compared with nothing: invisible in the store (flow fault M-03). Each is folded as an item
    without a line, by the same fold that finds a stocked item's shortfall, so all its feeding is `uncovered`."""
    stocked = set(InventoryItem.all_objects.filter(feed__isnull=False).values_list('feed_id', flat=True))
    feed_ids = set(FeedingRecord.objects.filter(unit__production_department__site__isnull=False)
                   .exclude(feed_id__in=stocked).order_by().values_list('feed_id', flat=True).distinct())
    if not feed_ids:
        return {}
    feeding, places = _feeding(feed_ids), _places()         # no line: no count to reset anything
    feeds = Feed.all_objects.in_bulk(feed_ids)
    return {feeds[feed_id]: Folded([], [], feeding.get(feed_id, []), {}, places) for feed_id in feed_ids}


def physical_lines(items, also=None):
    """({item id: [fold.Line]}, [count fold.Op]): what a write path checks (the lines alone); with `also`, the
    operation a void took out, back in (the book before the void)."""
    return _lines(items, also=also), _counts(also)


def sites():
    return Site.all_objects.in_bulk()


# ---- a bucket's book -----------------------------------------------------------------------------
@dataclass
class Bucket:
    location: StorageLocation
    lot: InventoryLot
    item: InventoryItem
    quantity: Decimal
    last_movement: object = None
    cost: dict = None           # {currency: what a kilo or litre of the lot cost in it} (costs), or None

    @property
    def site(self):
        return self.location.site

    @property
    def value(self):
        """{currency: what is here cost}, or None when the lot was delivered without a cost."""
        return None if self.cost is None else {currency: self.quantity * cost for currency, cost in self.cost.items()}


@sealing.reads_as_system('the store')    # the value of the stock: every delivered line (deliveries are never hidden)
def costs():
    """{lot id: {currency: cost}}: what one unit of the lot cost, the average of its lines delivered with a cost. A lot bought
    in two currencies has both, each over the whole lot (100 kg at 10 NOK and 100 kg at 1 EUR: 5 NOK and 0.50 EUR a kg), never
    one for all of it (5-G5: 150 kg of it read 150 EUR). The currency of the latest delivery first."""
    found = {}
    rows = (InventoryLine.objects.filter(operation__is_deleted=False, unit_cost__isnull=False)
            .order_by('operation__date', 'id').values_list('lot_id', 'quantity', 'unit_cost', 'currency'))
    by_lot = defaultdict(list)
    for lot_id, quantity, unit_cost, currency in rows:
        by_lot[lot_id].append((quantity, unit_cost, currency))
    for lot_id, entries in by_lot.items():
        total = sum((quantity for quantity, _cost, _currency in entries), ZERO)
        paid = dict.fromkeys((currency for _quantity, _cost, currency in reversed(entries)), ZERO)
        for quantity, cost, currency in entries:
            paid[currency] += quantity * cost
        found[lot_id] = {currency: money / total for currency, money in paid.items()}
    return found


def buckets(folded=None, *, empty=False, day=None):
    """Every bucket with stock at the end of its site's today (or `day`), as Bucket rows; `empty` adds the
    buckets that held something once and hold nothing now."""
    folded = folds() if folded is None else folded
    items = InventoryItem.all_objects.select_related('feed', 'medicine').in_bulk(list(folded))
    locations = StorageLocation.all_objects.select_related('site').in_bulk()
    lot_ids = {bucket[1] for fold in folded.values() for bucket in fold.segments}
    lots = InventoryLot.all_objects.in_bulk(lot_ids)
    priced = costs()
    rows = []
    for item_id, fold in folded.items():
        latest = fold.last_movement()
        for bucket in fold.segments:
            location = locations[bucket[0]]
            quantity = fold.balance(bucket, day or site_today(location.site))
            if not quantity and (not empty or location.is_deleted or lots[bucket[1]].is_deleted):
                continue
            rows.append(Bucket(location, lots[bucket[1]], items[item_id], quantity, latest.get(bucket),
                               priced.get(bucket[1])))
    rows.sort(key=lambda row: (row.site.name, row.location.code, str(row.item),
                               row.lot.expiry_date or row.lot.created_at.date(), row.lot.number))
    return rows


def site_stock(rows=None):
    """{(site id, feed id): quantity} on hand at the end of each site's today: the buckets of the site's locations
    together (`rows`: `buckets()`, read once by the caller), expired lots included, the one reader the feed plan reads
    the store by (inventory/feed_plan.py; the owner's decision 2 of 30.11.2026)."""
    found = defaultdict(lambda: ZERO)
    for row in buckets() if rows is None else rows:
        if row.item.feed_id is not None:
            found[(row.site.pk, row.item.feed_id)] += row.quantity
    return dict(found)


def site_lots(rows=None):
    """{(site id, feed id): [(expiry date or None, quantity)]}: what `site_stock` sums, per lot (a lot in two locations
    of a site counted once, its quantities together), for the feed plan's word on expired and expiring lots."""
    found = defaultdict(lambda: defaultdict(lambda: ZERO))
    for row in buckets() if rows is None else rows:
        if row.item.feed_id is not None:
            found[(row.site.pk, row.item.feed_id)][(row.lot.pk, row.lot.expiry_date)] += row.quantity
    return {key: [(expiry, quantity) for (_lot, expiry), quantity in sorted(
        held.items(), key=lambda entry: (entry[0][1] is None, entry[0][1] or date.max, str(entry[0][0])))]
        for key, held in found.items()}


def site_reorder_levels():
    """{(site id, feed id): level}: the reorder levels of a feed's item in the site's live locations, together (the feed
    plan's level for a site; a site where none is set has none)."""
    found = defaultdict(lambda: ZERO)
    for site_id, feed_id, level in (ReorderLevel.objects.filter(location__is_deleted=False, item__feed__isnull=False)
                                    .values_list('location__site_id', 'item__feed_id', 'level')):
        found[(site_id, feed_id)] += level
    return dict(found)


def stocked_feeds():
    """The ids of the feeds the store keeps an item of (one is made at a feed's first delivery or reorder level)."""
    return set(InventoryItem.all_objects.filter(feed__isnull=False).values_list('feed_id', flat=True))


def holds_stock(location):
    """Whether the book has anything in the location at the end of its site's today."""
    items = InventoryItem.all_objects.filter(lots__lines__location=location).distinct()
    today = site_today(location.site)
    return any(fold.balance(bucket, today) for fold in folds(items).values() for bucket in fold.segments
               if bucket[0] == location.pk)


def book_at(location, day, at=None, entered=None, recorded=None, old=False):
    """[(lot, quantity)] the book has in `location` just before a count of `day` at the moment `at` (the count dialog's
    prefill: the book a count then reads, what happened before it that day included and what happened after it not, the
    coordinator on REVIEW-2 of core-fixes-3), worked out by folding a count not written there; without a moment, at the
    end of the day. `entered`, `recorded` and `old`: a voided count's own, when it is entered again in its place
    (R3-H1 of REVIEW-3 of core-fixes-3: it keeps its order of entry, not only its time; R4-H1 and R4-M2 of REVIEW-4:
    the moment it was recorded, and whether it was written before inventory 0003)."""
    items = InventoryItem.all_objects.filter(lots__lines__location=location).distinct()
    held = []
    if at is not None:
        asked = Op('the count asked for', OperationKind.COUNT, day, (at, float('inf') if entered is None else entered),
                   location.pk, recorded, old)
        for fold in folds(items, also_counts=[asked]).values():
            held += [(variance.bucket[1], variance.book) for variance in fold.variances
                     if variance.op is asked and variance.book]
    else:
        for fold in folds(items).values():
            for bucket in fold.segments:
                if bucket[0] == location.pk:
                    quantity = fold.balance(bucket, day)
                    if quantity:
                        held.append((bucket[1], quantity))
    lots = InventoryLot.all_objects.select_related('item__feed', 'item__medicine').in_bulk([lot_id for lot_id, _q in held])
    rows = [(lots[lot_id], quantity) for lot_id, quantity in held]
    rows.sort(key=lambda row: (str(row[0].item), row[0].expiry_date or row[0].created_at.date(), row[0].number))
    return rows


def placed_after(location, day, at, entered=None):
    """The live operations of `day` at `location` after a count at `at` (and `entered`, a voided count's own when it is
    entered again), in the order they happened: what that count does not have in its book, which the count dialog
    lists."""
    later = Q(ordered_at__gt=at) | Q(ordered_at=at, entered__gt=entered) if entered is not None else Q(ordered_at__gt=at)
    return list(InventoryOperation.objects.filter(Q(lines__location=location) | Q(location=location), later,
                                                  date=day).distinct()
                .prefetch_related('lines__location', 'lines__lot__item__feed').order_by('ordered_at', 'entered'))


# ---- the overview --------------------------------------------------------------------------------
@dataclass
class SiteItem:
    """One item on one site: on hand, days of cover, uncovered feeding within the window."""
    site: Site
    item: InventoryItem
    on_hand: Decimal = ZERO
    fed_week: Decimal = ZERO
    fed_days: int = WEEK        # the days `fed_week` is spread over: those since its first feeding here, 1 to WEEK
    uncovered: Decimal = ZERO
    uncovered_since: object = None
    expired_used: Decimal = ZERO

    @property
    def cover_days(self):
        if not self.fed_week:
            return None
        return self.on_hand / (self.fed_week / self.fed_days)


@dataclass
class Undelivered:
    """A feed fed on a site and never delivered to the store: the kilos fed inside the correction window, all of them a
    shortfall, and the first such day."""
    site: Site
    feed: Feed
    kilos: Decimal
    since: object


@dataclass
class Overview:
    site_items: list = field(default_factory=list)
    undelivered: list = field(default_factory=list)    # Undelivered rows: feeds fed and never delivered
    low: list = field(default_factory=list)            # (location, item, on hand, level)
    over: list = field(default_factory=list)           # (location, on hand, capacity)
    expiring: list = field(default_factory=list)       # Bucket rows
    expiring_days: int = 0                             # the setting the expiring list was read with
    expired: list = field(default_factory=list)        # Bucket rows
    leftover: list = field(default_factory=list)       # Bucket rows: a medicine left after its treatments (ordered.py)
    stranded: list = field(default_factory=list)       # Bucket rows: stock the book has in a deleted location
    values: dict = field(default_factory=dict)         # site -> {currency: value}


def overview():
    """The overview of every site: per item its stock, cover and uncovered feeding, and the warnings."""
    folded = folds()
    rows = buckets(folded)
    site_rows = sites()
    items = InventoryItem.all_objects.select_related('feed', 'medicine').in_bulk(list(folded))
    found = Overview(expiring_days=expiry_warning_days())
    per = {}

    def entry(site, item):
        return per.setdefault((site.pk, item.pk), SiteItem(site, item))

    for row in rows:
        entry(row.site, row.item).on_hand += row.quantity
        today = site_today(row.site)
        expiry = row.lot.expiry_date
        if expiry is not None and expiry < today:
            found.expired.append(row)
        elif expiry is not None and expiry <= today + timedelta(days=found.expiring_days):
            found.expiring.append(row)
        if row.location.is_deleted and row.quantity > 0:
            found.stranded.append(row)
        if row.value is not None:
            money = found.values.setdefault(row.site, defaultdict(lambda: ZERO))
            for currency, value in row.value.items():
                money[currency] += value
    first_fed = {}          # (site id, item id) -> the first day it was fed there: every feeding is drawn or uncovered
    for item_id, fold in folded.items():
        for site_id, day in [(site_id, day) for site_id, day, _kg in fold.uncovered] + [
                (draw.site, draw.day) for draw in fold.draws]:
            first_fed[(site_id, item_id)] = min(day, first_fed.get((site_id, item_id), day))
        for site_id, day, kilos in fold.uncovered:
            site = site_rows[site_id]
            if day >= site_earliest(site):
                record = entry(site, items[item_id])
                record.uncovered += kilos
                record.uncovered_since = min(day, record.uncovered_since or day)
        for draw in fold.draws:
            site = site_rows[draw.site]
            if draw.expired and draw.day >= site_earliest(site):
                entry(site, items[item_id]).expired_used += draw.kg
    for feed, fold in undelivered().items():
        short = {}
        for site_id, day, kilos in fold.uncovered:
            site = site_rows[site_id]
            if day >= site_earliest(site):
                held = short.setdefault(site_id, Undelivered(site, feed, ZERO, day))
                held.kilos += kilos
                held.since = min(held.since, day)
        found.undelivered += short.values()
    found.undelivered.sort(key=lambda row: (row.site.name, str(row.feed)))
    # What a site needs has a row when none of it is left too (INV-2: its last kilo gone, the warning went with the row):
    # an item with a reorder level there, and a feed of the store fed there this week. A row for all it ever held would
    # stay for ever.
    # a medicine is never low: it is ordered for one treatment, none is kept (LAW-2)
    for level in ReorderLevel.objects.filter(location__is_deleted=False, item__medicine__isnull=True).select_related(
            'location__site'):
        entry(level.location.site, items[level.item_id])
    by_feed = {item.feed_id: item for item in items.values() if item.feed_id}
    # The week's feeding of each (site, feed), each site on its own clock: one query over the widest of the weeks (the
    # data-layering audit, L-12: it was one query per site and item).
    if by_feed:
        week_of = {pk: site_today(site) for pk, site in site_rows.items()}
        for row in feeding_days(feed_ids=set(by_feed), first=min(week_of.values()) - timedelta(days=WEEK - 1),
                                last=max(week_of.values())):
            today = week_of[row[SITE]]
            if today - timedelta(days=WEEK - 1) <= row['date'] <= today and row['kg']:
                item = by_feed[row['feed_id']]
                record = entry(site_rows[row[SITE]], item)
                record.fed_week += row['kg']
                record.fed_days = min(WEEK, (today - first_fed.get((row[SITE], item.pk), today)).days + 1)
    found.site_items = sorted(per.values(), key=lambda record: (record.site.name, str(record.item)))
    held = defaultdict(lambda: ZERO)
    for row in rows:
        held[(row.location.pk, row.item.pk)] += row.quantity
    for location in StorageLocation.objects.select_related('site').prefetch_related('reorder_levels__item__feed'):
        for level in location.reorder_levels.all():
            quantity = held.get((location.pk, level.item_id), ZERO)
            if quantity < level.level and level.item.medicine_id is None:
                found.low.append((location, level.item, quantity, level.level))
        if location.capacity is not None:
            quantity = sum((row.quantity for row in rows if row.location.pk == location.pk
                            and row.item.unit == location.capacity_unit), ZERO)
            if quantity > location.capacity:
                found.over.append((location, quantity, location.capacity))
    found.leftover = ordered.leftovers(rows)
    found.values = {site: dict(money) for site, money in found.values.items()}
    return found


# ---- an item's day-by-day book, a lot's trace -----------------------------------------------------
@dataclass
class Day:
    day: object
    arrived: Decimal = ZERO
    left: Decimal = ZERO
    fed: Decimal = ZERO
    uncovered: Decimal = ZERO
    expired_used: Decimal = ZERO
    variance: Decimal = ZERO
    counted: bool = False
    closing: Decimal = ZERO


def item_days(item, site):
    """The day-by-day book of `item` at `site`, newest first: what arrived, left, was fed (drawn from the
    book), was fed beyond it, the counts' variance and the closing stock."""
    fold = folds([item])[item.pk]
    locations = set(StorageLocation.all_objects.filter(site=site).values_list('pk', flat=True))
    days = {}

    def entry(day):
        return days.setdefault(day, Day(day))

    for line in fold.lines:
        if line.location not in locations:
            continue
        if line.kind in ('in', 'transfer_in'):
            entry(line.op.day).arrived += line.quantity
        elif line.kind in ('out', 'transfer_out'):
            entry(line.op.day).left -= line.quantity
    for draw in fold.draws:
        if draw.site == site.pk:
            entry(draw.day).fed += draw.kg
            if draw.expired:
                entry(draw.day).expired_used += draw.kg
    for site_id, day, kilos in fold.uncovered:
        if site_id == site.pk:
            entry(day).uncovered += kilos
    for variance in fold.variances:
        if variance.bucket[0] in locations:
            row = entry(variance.op.day)
            row.variance += variance.difference
            row.counted = True
    buckets_here = [bucket for bucket in fold.segments if bucket[0] in locations]
    for row in days.values():
        row.closing = sum((fold.balance(bucket, row.day) for bucket in buckets_here), ZERO)
    return sorted(days.values(), key=lambda row: row.day, reverse=True)


def item_sites(item):
    """The sites where `item` was ever kept or fed from the store's book."""
    fold = folds([item])[item.pk]
    places = _places()
    ids = {places[bucket[0]].site for bucket in fold.segments} | {site for site, _day, _kg in fold.uncovered}
    return list(Site.all_objects.filter(pk__in=ids).order_by('name'))


def _takings_at(rows):
    """{(day, location id, lot id): quantity taken} of the live takings' lines `rows` (a queryset of InventoryLine)."""
    return {(row['operation__date'], row['location'], row['lot']): -row['total']
            for row in rows.filter(operation__is_deleted=False, operation__draw__isnull=False)
            .values('operation__date', 'location', 'lot').annotate(total=Sum('quantity')).order_by()}


@sealing.reads_as_system('the store')     # the takings of every work: what the person may not see is the difference
def _all_takings_at(**where):
    return _takings_at(InventoryLine.objects.filter(**where))


def hidden_takings(**where):
    """{(day, location id, lot id): quantity} of the live takings for confidential work hidden from the person looking,
    filtered by `where` (InventoryLine lookups): the system's live takings less the person's (SPEC 7.2; L2). THE one place
    a hidden quantity reaches a person, as one anonymous amount per day, location and lot: the farm's stock figure, never
    who, when in the day, for which treatment or units."""
    seen = _takings_at(InventoryLine.objects.filter(**where))
    hidden = {}
    for key, quantity in _all_takings_at(**where).items():
        rest = quantity - seen.get(key, ZERO)
        if rest > 0:
            hidden[key] = rest
    return hidden


def anonymous_rows(hidden):
    """The anonymous rows of `hidden` (hidden_takings), newest first: {'anonymous': True, 'date', 'location', 'lot',
    'quantity', 'unit'}, the location and the lot read as stored (they are the farm's)."""
    locations = StorageLocation.all_objects.select_related('site').in_bulk({key[1] for key in hidden})
    lots = InventoryLot.all_objects.select_related('item__feed', 'item__medicine').in_bulk({key[2] for key in hidden})
    rows = [{'anonymous': True, 'date': day, 'location': locations[location], 'lot': lots[lot], 'quantity': quantity,
             'unit': lots[lot].item.get_unit_display()} for (day, location, lot), quantity in hidden.items()]
    return sorted(rows, key=lambda row: (row['date'], row['location'].code, row['lot'].number), reverse=True)


def lot_trace(lot):
    """The lot's lines, oldest first, with their operation, and the feeding drawn from it per site and day
    (an estimate: a feeding record names no lot)."""
    lines = list(InventoryLine.objects.filter(lot=lot).select_related(
        'operation__supplier', 'operation__created_by', 'operation__deleted_by', 'location__site', 'lot__item__feed',
        'lot__item__medicine')       # each line names its lot and item: read with it, never a statement per line
        .order_by('operation__date', 'operation__created_at', 'id'))
    fold = folds([lot.item])[lot.item_id]
    draws = defaultdict(lambda: ZERO)
    for draw in fold.draws:
        if draw.bucket[1] == lot.pk:
            draws[(draw.day, draw.bucket[0])] += draw.kg
    locations = StorageLocation.all_objects.select_related('site').in_bulk({location for _day, location in draws})
    fed = sorted(((day, locations[location], kilos) for (day, location), kilos in draws.items()),
                 key=lambda row: row[0])
    return lines, fed


def count_variances(operation):
    """[(lot, book, counted, difference)] of a count: the book just before it (what happened before it that day, the
    feeding given before it included), every lot it lists or the book had there (none that was and stays 0)."""
    return variances_of([operation])[operation.pk]


def variances_of(operations):
    """{count id: its rows, as `count_variances` gives them} of these counts, the store folded once for them all (the
    Counts tab: a page of 20 folded it 20 times, INV-4)."""
    found = {operation.pk: [] for operation in operations}
    items = InventoryItem.all_objects.filter(
        lots__lines__location__in={operation.location_id for operation in operations}).distinct()
    for fold in folds(items).values():
        for variance in fold.variances:
            if variance.op.id in found and (variance.book or variance.counted):
                found[variance.op.id].append(variance)
    lots = InventoryLot.all_objects.select_related('item__feed', 'item__medicine').in_bulk(
        {variance.bucket[1] for rows in found.values() for variance in rows})
    return {pk: sorted(((lots[variance.bucket[1]], variance.book, variance.counted, variance.difference) for variance in rows),
                       key=lambda row: (str(row[0].item), row[0].number)) for pk, rows in found.items()}
