"""Every rule of the store, checked from scratch over the whole ledger (storage §3.6). The write path holds
these on every write; this finds a row that got past it (a hand edit in the database, a bug).
`manage.py check_inventory` prints what it finds; the test suite runs it after its store tests. Its messages
are for the developer, in English."""
from collections import Counter, defaultdict

from core import sealing
from farm.models.site import zone_of
from farm.stock.dates import site_today
from farm.templatetags.feeding import amount

from . import read
from .fold import ZERO, physical
from .models import InventoryItem, InventoryLine, InventoryLot, InventoryOperation, LineKind, OperationKind
from .models import IssueReason, StorageLocation, TreatmentDraw, WriteOffReason
from .services import NOT_FOR_MEDICINES, lot_required

ONE_OUT = (OperationKind.ISSUE, OperationKind.WRITE_OFF, OperationKind.RETURN)


def _draw_problems(name, operation, lines, draw):
    """A taking's rules the write path holds (SPEC 2.7; draw_for_treatment): an issue for a treatment with no notes, of
    its treatment's medicine, on a day of its course, for a live treatment whose medicine came from the store (N1)."""
    if draw is None:
        return [f'{name} is for a treatment with no taking.'] if operation.reason == IssueReason.TREATMENT else []
    treatment = draw.treatment
    problems = []
    if operation.kind != OperationKind.ISSUE or operation.reason != IssueReason.TREATMENT:
        problems.append(f'{name} is drawn for a treatment but is not an issue for a treatment.')
    if operation.notes:
        problems.append(f'{name} is drawn for a treatment with notes: a taking has none.')
    if any(line.lot.item.medicine_id != treatment.medicine_id for line in lines):
        problems.append(f'{name}: its line is not of {treatment.medicine}, its treatment\'s medicine.')
    if not treatment.start_date <= operation.date <= treatment.end_date:
        problems.append(f'{name} is outside the days of its treatment ({treatment.start_date} to '
                        f'{treatment.end_date}).')
    if treatment.is_deleted:
        problems.append(f'{name} is drawn for a voided treatment.')
    if treatment.medicine_source != 'store':
        problems.append(f'{name} is drawn for a treatment whose medicine was not from the store.')
    return problems


def _operation_problems(operation, lines, draw=None):
    name = f'{operation.get_kind_display()} {operation.pk} of {operation.date}'
    kinds = Counter(line.kind for line in lines)
    problems = []
    if operation.kind == OperationKind.RECEIPT:
        if not lines or set(kinds) != {LineKind.IN}:
            problems.append(f'{name} must be delivered lines only, at least one.')
        for line in lines:
            if line.lot.item.category not in operation.supplier.supplies:
                problems.append(f'{name}: {operation.supplier.code} does not supply {line.lot.item.category}.')
    elif operation.kind in ONE_OUT:
        if len(lines) != 1 or lines[0].kind != LineKind.OUT:
            problems.append(f'{name} must be one line out.')
        if operation.kind == OperationKind.RETURN:
            for line in lines:
                if line.lot.item.category not in operation.supplier.supplies:
                    problems.append(f'{name}: {operation.supplier.code} does not supply {line.lot.item.category}.')
    elif operation.kind == OperationKind.TRANSFER:
        pairs = defaultdict(list)
        for line in lines:
            pairs[line.pair].append(line)
        if not pairs or set(kinds) - {LineKind.TRANSFER_OUT, LineKind.TRANSFER_IN}:
            problems.append(f'{name} must be pairs of lines moved out and in.')
        for pair, members in pairs.items():
            if sorted(line.kind for line in members) != [LineKind.TRANSFER_IN, LineKind.TRANSFER_OUT] \
                    or sum(line.quantity for line in members) != 0 or len({line.lot_id for line in members}) != 1 \
                    or len({line.location_id for line in members}) != 2:
                problems.append(f'{name}: pair {pair} does not move one lot from one location to another.')
    elif operation.kind == OperationKind.COUNT:
        if set(kinds) - {LineKind.COUNT}:
            problems.append(f'{name} has lines other than counted ones.')
        if any(line.location_id != operation.location_id for line in lines):
            problems.append(f'{name} counts lines outside its location.')
    if any(line.unit_cost is not None for line in lines) and operation.kind != OperationKind.RECEIPT:
        problems.append(f'{name} has a unit cost but is not a delivery.')
    problems += _draw_problems(name, operation, lines, draw)
    taking = draw is not None and operation.kind == OperationKind.ISSUE
    if operation.kind in NOT_FOR_MEDICINES and not taking and any(line.lot.item.medicine_id for line in lines):
        problems.append(f'{name} takes out a medicine: a medicine leaves only for a treatment, as a write-off, a '
                        f'transfer or a count.')
    if operation.reason == WriteOffReason.RETURNED_TO_PHARMACY and any(not line.lot.item.medicine_id for line in lines):
        problems.append(f'{name} returns something other than a medicine to the pharmacy.')
    return problems


@sealing.reads_as_system('the store')    # the store's check: every row, a taking for confidential work too
def problems():
    """Every broken rule of the store, as sentences; empty when it adds up."""
    found = []
    lines_of = defaultdict(list)
    for line in InventoryLine.objects.filter(operation__is_deleted=False).select_related('lot__item'):
        lines_of[line.operation_id].append(line)
    draws = {draw.operation_id: draw for draw in TreatmentDraw.objects.select_related('treatment__medicine')}
    for operation in InventoryOperation.objects.select_related('supplier'):
        found += _operation_problems(operation, lines_of.get(operation.pk, []), draws.get(operation.pk))
    for item in InventoryItem.all_objects.all():
        if (item.feed_id is None) == (item.medicine_id is None):
            found.append(f'Item {item.pk} links to {"nothing" if item.feed_id is None else "a feed and a medicine"}.')
    # nothing is written on a retired item (services._commit; REVIEW-slice1 L2)
    retired = {line.lot.item for lines in lines_of.values() for line in lines if line.lot.item.is_deleted}
    for item in sorted(retired, key=lambda each: each.pk):
        found.append(f'Item {item.pk} ({item.product}, {item.unit}) is retired but has live lines.')
    for lot in InventoryLot.objects.select_related('item'):
        if lot_required(lot.item) and (not lot.number or lot.expiry_date is None):
            found.append(f'Lot {lot.pk} of {lot.item.category} has no number or no expiry.')
        if lot.number != lot.number.strip():
            found.append(f'Lot {lot.pk} has spaces around its number.')
    lines, counts = read.physical_lines(None)
    for item_id, item_lines in lines.items():
        shortfall = physical(item_lines, counts)
        if shortfall is not None:
            line = shortfall.line
            found.append(f'Item {item_id}: line {line.id} ({line.kind} {line.quantity} on {line.op.day}) takes its '
                         f'lot below 0; {shortfall.available} was there.')
    deleted = StorageLocation.all_objects.filter(is_deleted=True).select_related('site').in_bulk()
    if deleted:
        for fold in read.folds().values():
            for bucket in fold.segments:
                place = deleted.get(bucket[0])
                if place is not None and fold.balance(bucket, site_today(place.site)):
                    found.append(f'Location {place.code} is deleted but holds stock.')
    return found




def placement_changes(as_of=None):
    """['Issue · WH-1 · GR-4 L1 · 2026-12-09: now after the count of WH-1 at 00:00 (time not given); before 5-G3 it was
    read before it.']: every operation written before the change (the migration's mark, or entered before `as_of`)
    whose side of a count of its
    day at one of its locations is not the side main read it on (main: a day's moves, then its counts, each in the order
    entered), and every two counts of one location and day read in the other order. inventory 0004 places the rows it
    found in main's order, so for them it lists nothing; a row named here is a fault to report (REVIEW-3 and REVIEW-4 of
    core-fixes-3)."""
    from django.utils import timezone

    from .services import label
    rows = InventoryOperation.objects.filter(**({'created_at__lt': as_of} if as_of else {'legacy': True}))
    counts = defaultdict(list)          # (day, location) -> its counts, in the order entered
    for count in rows.filter(kind=OperationKind.COUNT).select_related('location__site').order_by('entered'):
        counts[(count.date, count.location_id)].append(count)

    def at(count):
        said = timezone.localtime(count.ordered_at, zone_of(count.location.site)).strftime('%H:%M')
        return said if count.time_given else f'{said} (time not given)'
    found = []
    for operation in (rows.exclude(kind=OperationKind.COUNT).order_by('date', 'entered')
                      .prefetch_related('lines__location', 'lines__lot__item__feed')):
        for place in sorted({line.location_id for line in operation.lines.all()}, key=str):
            for count in counts.get((operation.date, place), []):
                if (count.ordered_at, count.entered) < (operation.ordered_at, operation.entered):
                    found.append(f'{label(operation)}: now after the count of {count.location.code} at {at(count)}; '
                                 f'before 5-G3 it was read before it.')
    for (_day, _place), same in sorted(counts.items(), key=lambda entry: (entry[0][0], str(entry[0][1]))):
        for index, first in enumerate(same):
            for later in same[index + 1:]:
                if (later.ordered_at, later.entered) < (first.ordered_at, first.entered):
                    found.append(f'{label(later)} at {at(later)}: now before {label(first)} at {at(first)}, which was '
                                 f'entered first; before 5-G3 it was read after it.')
    return found


def _signed(value, unit):
    return f'{"+" if value > 0 else "-" if value < 0 else ""}{amount(abs(value))} {unit}'


def reading_changes(as_of=None):
    """['Grower 4 (GR-4) in SI-1: 500 kg read before, 300 kg now (-200 kg).', 'Grower 4 (GR-4), lot L1, in WH-1, counted
    22.11.2026: a variance of +400 kg read before, 0 kg now.']: what the whole book (its lines, the feeding drawn from
    them, the counts' variances, the feeding beyond the book) reads otherwise than before 5-G3 (inventory/fold.py
    `legacy`: a day's moves, then its counts), where an entry dated a count's day was typed after it (M2 of REVIEW-1,
    H2-4 of REVIEW-2 of core-fixes-3): each location's balance at its site's today, each count's variance, each site's
    feeding beyond the book. Read over the operations and the feeding written before the change (the migrations' mark,
    or entered before `as_of`), so a
    correct entry made since, its time said, is never listed. Not a broken rule: each is read by a person before
    go-live (docs/ops/GO-LIVE-CHECKLIST.md) and corrected on the side of its count where it is wrong."""
    written = as_of or read.LEGACY
    items = list(InventoryItem.all_objects.select_related('feed'))
    now, before = read.folds(items, written=written), read.folds(items, written=written, legacy=True)
    places = StorageLocation.all_objects.select_related('site').in_bulk()
    lots = InventoryLot.all_objects.in_bulk()
    sites = read.sites()
    found = []
    for item in sorted(items, key=str):
        new, old = now[item.pk], before[item.pk]
        unit = item.get_unit_display()
        held, had = defaultdict(lambda: ZERO), defaultdict(lambda: ZERO)
        for bucket in set(new.segments) | set(old.segments):
            today = site_today(places[bucket[0]].site)
            held[bucket[0]] += new.balance(bucket, today)
            had[bucket[0]] += old.balance(bucket, today)
        for location in sorted(set(held) | set(had), key=lambda pk: places[pk].code):
            difference = held[location] - had[location]
            if difference:
                found.append(f'{item} in {places[location].code}: {amount(had[location])} {unit} read before, '
                             f'{amount(held[location])} {unit} now ({_signed(difference, unit)}).')
        variances = defaultdict(lambda: [ZERO, ZERO])     # (count, bucket) -> [before, now]
        days = {}
        for index, fold in enumerate((old, new)):
            for variance in fold.variances:
                variances[(variance.op.id, variance.bucket)][index] = variance.difference
                days[variance.op.id] = variance.op.day
        for (op, bucket), (was, is_) in sorted(variances.items(), key=lambda entry: (
                days[entry[0][0]], places[entry[0][1][0]].code, lots[entry[0][1][1]].number)):
            if was != is_:
                found.append(f'{item}, lot {lots[bucket[1]].number or "-"}, in {places[bucket[0]].code}, counted '
                             f'{days[op].strftime("%d.%m.%Y")}: a variance of {_signed(was, unit)} read before, '
                             f'{_signed(is_, unit)} now.')
        beyond = defaultdict(lambda: [ZERO, ZERO])          # site -> [before, now]
        for index, fold in enumerate((old, new)):
            for site, _day, kilos in fold.uncovered:
                beyond[site][index] += kilos
        for site, (was, is_) in sorted(beyond.items(), key=lambda entry: sites[entry[0]].name):
            if was != is_:
                found.append(f'{item} fed at {sites[site].name} beyond the book: {amount(was)} {unit} read before, '
                             f'{amount(is_)} {unit} now.')
    return found
