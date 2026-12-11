"""Every rule of the store, checked from scratch over the whole ledger (storage §3.6). The write path holds
these on every write; this finds a row that got past it (a hand edit in the database, a bug).
`manage.py check_inventory` prints what it finds; the test suite runs it after its store tests. Its messages
are for the developer, in English."""
from collections import Counter, defaultdict

from farm.stock.dates import site_today
from farm.templatetags.feeding import amount

from . import read
from .fold import ZERO, physical
from .models import InventoryItem, InventoryLine, InventoryLot, InventoryOperation, LineKind, OperationKind
from .models import StorageLocation
from .services import LOT_REQUIRED

ONE_OUT = (OperationKind.ISSUE, OperationKind.WRITE_OFF, OperationKind.RETURN)


def _operation_problems(operation, lines):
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
    return problems


def problems():
    """Every broken rule of the store, as sentences; empty when it adds up."""
    found = []
    lines_of = defaultdict(list)
    for line in InventoryLine.objects.filter(operation__is_deleted=False).select_related('lot__item'):
        lines_of[line.operation_id].append(line)
    for operation in InventoryOperation.objects.select_related('supplier'):
        found += _operation_problems(operation, lines_of.get(operation.pk, []))
    for item in InventoryItem.all_objects.all():
        if item.feed_id is None:
            found.append(f'Item {item.pk} links to nothing.')
    for lot in InventoryLot.objects.select_related('item'):
        if lot.item.category in LOT_REQUIRED and (not lot.number or lot.expiry_date is None):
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


def changed_at():
    """When the store began to read a day in the order things happened: the moment inventory 0003 was applied here."""
    from django.db.migrations.recorder import MigrationRecorder
    return MigrationRecorder.Migration.objects.filter(app='inventory', name='0003_operation_place').values_list(
        'applied', flat=True).first()


def _signed(value, unit):
    return f'{"+" if value > 0 else "-" if value < 0 else ""}{amount(abs(value))} {unit}'


def reading_changes(as_of=None):
    """['Grower 4 (GR-4) in SI-1: 500 kg read before, 300 kg now (-200 kg).', 'Grower 4 (GR-4), lot L1, in WH-1, counted
    22.11.2026: a variance of +400 kg read before, 0 kg now.']: what the whole book (its lines, the feeding drawn from
    them, the counts' variances, the feeding beyond the book) reads otherwise than before 5-G3 (inventory/fold.py
    `legacy`: a day's moves, then its counts), where an entry dated a count's day was typed after it (M2 of REVIEW-1,
    H2-4 of REVIEW-2 of core-fixes-3): each location's balance at its site's today, each count's variance, each site's
    feeding beyond the book. Read over the operations entered before the change (`changed_at`, or `as_of`), so a
    correct entry made since, its time said, is never listed. Not a broken rule: each is read by a person before
    go-live (docs/ops/GO-LIVE-CHECKLIST.md) and corrected on the side of its count where it is wrong."""
    cutoff = as_of or changed_at()
    if cutoff is None:
        return []
    items = list(InventoryItem.all_objects.select_related('feed'))
    now, before = read.folds(items, entered_before=cutoff), read.folds(items, entered_before=cutoff, legacy=True)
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
