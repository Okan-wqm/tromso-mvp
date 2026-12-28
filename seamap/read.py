"""What the sea chemistry map says of a place: the value of a quantity there on a day and at a depth, every quantity at
once, a quantity day by day. Everything comes from Copernicus Marine at the moment it is asked and is shown with what it
is: the product, satellite or model, the day, the depth, how far the cell is from the place. Nothing is stored, nothing
feeds an alarm or a limit, and what is missing is said with its reason, never filled in."""
import math
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, timedelta

from . import client, wmts
from .catalogue import OPEN_SEA, SATELLITE, Layer

EARTH_KM = 6371.0
WORKERS = 8                             # questions out at once for one request (they wait, they do not work)
NEAREST_KM = 30                         # how far from a place its nearest sea cell is looked for: further is other water
RINGS = (0.8, 1.6, 2.6, 4, 6, 9)        # in cells of the product
LOOK_BACK = 10                          # days a satellite value is looked for behind the day asked
# why there is no value
NO_PRODUCT, NO_DAY, NO_SEA, NO_VIEW, DOWN = 'no_product', 'no_day', 'no_sea', 'no_view', 'down'
CHANGED = 'changed'                     # the product's unit is not the one the catalogue counts on


@dataclass(frozen=True)
class Found:
    """A value with what it is: `layer`'s, on `day`, at `depth` metres (None: the surface as a satellite sees it), from
    the cell at (latitude, longitude), `km` from the place in the direction `bearing` (degrees)."""
    value: float
    layer: Layer
    published: wmts.Published
    day: date
    depth: float
    latitude: float
    longitude: float
    km: float
    bearing: float


@dataclass(frozen=True)
class Missing:
    reason: str
    last: date = None        # the product's newest day, when the day asked is what is missing


def distance_km(lat1, lon1, lat2, lon2):
    a = (math.sin(math.radians(lat2 - lat1) / 2) ** 2
         + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 2 * EARTH_KM * math.asin(math.sqrt(a))


def bearing(lat1, lon1, lat2, lon2):
    east = math.radians(lon2 - lon1)
    a, b = math.radians(lat1), math.radians(lat2)
    return math.degrees(math.atan2(math.sin(east) * math.cos(b),
                                   math.cos(a) * math.sin(b) - math.sin(a) * math.cos(b) * math.cos(east))) % 360


def away(latitude, longitude, km, degrees):
    """The place `km` from (latitude, longitude) in the direction `degrees`."""
    angle, a, turn = km / EARTH_KM, math.radians(latitude), math.radians(degrees)
    b = math.asin(math.sin(a) * math.cos(angle) + math.cos(a) * math.sin(angle) * math.cos(turn))
    east = math.atan2(math.sin(turn) * math.sin(angle) * math.cos(a), math.cos(angle) - math.sin(a) * math.sin(b))
    return math.degrees(b), (math.degrees(east) + longitude + 540) % 360 - 180


def _cell(row, latitude, longitude):
    """The middle of the cell a value is from, as the service gives it; the point asked where it does not."""
    return (latitude if row[1] is None else row[1]), (longitude if row[2] is None else row[2])


def _found(row, layer, published, day, level, latitude, longitude):
    cell_lat, cell_lon = _cell(row, latitude, longitude)
    return Found(row[0], layer, published, day, None if level is None else max(0.0, -float(level)), cell_lat, cell_lon,
                 distance_km(latitude, longitude, cell_lat, cell_lon), bearing(latitude, longitude, cell_lat, cell_lon))


def _nearest(pool, layer, published, latitude, longitude, day, level, today):
    """The nearest cell with a value round a place on land for the product, or None: rings of points, the first ring with
    one. A product's quantities share its grid, so it is looked for once for all of them."""
    def look():
        for number, cells in enumerate(RINGS):
            km = cells * layer.grid_km
            if km > NEAREST_KM:
                break
            count = 8 + 4 * number
            points = [away(latitude, longitude, km, 360 * step / count) for step in range(count)]
            rows = list(pool.map(lambda at: wmts.value(layer, published, *at, day, level, today), points))
            # the cell's own middle can lie half a cell from the point asked: the nearest middle wins
            hits = [(distance_km(latitude, longitude, *_cell(row, *at)), at) for at, row in zip(points, rows)
                    if row[0] is not None]
            if hits:
                return min(hits)[1], wmts.DAY, 200
        return (), wmts.DAY, 200
    key = ('nearest', layer.product, layer.grid_km, published.version, level, round(latitude, 3), round(longitude, 3))
    return wmts.facts.once(key, look) or None


def _is_hole(layer, published, day, depth, today):
    """Whether a model has nothing at all on `day`, a day inside its own span: no value either at a place that is open sea
    for it (catalogue.OPEN_SEA). Copernicus leaves such days out (22 to 27.10.2026 in the Arctic oxygen); without this
    question the place itself would pass for land."""
    return wmts.value(layer, published, *OPEN_SEA[layer.product, layer.grid_km], day, published.level(depth), today)[0] is None


def _satellite(pool, layer, latitude, longitude, day, today):
    """A satellite layer's newest value at the place on `day` or the days behind it, or a Missing."""
    held = wmts.versions(layer)
    lasts = [last for each in held for _first, last in each.spans if each.covers(latitude, longitude)]
    if not lasts:
        return Missing(NO_PRODUCT)
    start = min(day, max(lasts))
    if (day - start).days > LOOK_BACK:
        return Missing(NO_DAY, max(lasts))
    asked = []
    for back in range(LOOK_BACK + 1):
        behind = start - timedelta(days=back)
        published = wmts.for_day(layer, behind)
        if (day - behind).days <= LOOK_BACK and published is not None and published.covers(latitude, longitude):
            asked.append((behind, published))
    if not asked:
        return Missing(NO_DAY, max(lasts))
    # the day itself first: most often it has the value and the rest is never asked
    for part in (asked[:1], asked[1:]):
        rows = list(pool.map(lambda each: wmts.value(layer, each[1], latitude, longitude, each[0], None, today), part))
        for (behind, published), row in zip(part, rows):
            if row[0] is not None:
                return _found(row, layer, published, behind, None, latitude, longitude)
    return Missing(NO_VIEW)


# What a person is told when several products miss, the most telling first.
TELLING = (CHANGED, DOWN, NO_VIEW, NO_DAY, NO_SEA, NO_PRODUCT)


def _at(pool, quantity, latitude, longitude, day, depth, today):
    """A quantity at a place: Found, or Missing with the most telling reason."""
    misses, models = [], []
    for layer in quantity.layers:
        if not layer.reaches(latitude, longitude):
            misses.append(Missing(NO_PRODUCT))
            continue
        try:
            if layer.kind == SATELLITE:
                found = _satellite(pool, layer, latitude, longitude, day, today)
                if isinstance(found, Found):
                    return found
                misses.append(found)
                continue
            published = wmts.for_day(layer, day)
            if published is None:
                newest = [last for each in wmts.versions(layer) if each.covers(latitude, longitude) for _f, last in each.spans]
                misses.append(Missing(NO_DAY, max(newest)) if newest else Missing(NO_PRODUCT))
                continue
            if not published.covers(latitude, longitude):
                misses.append(Missing(NO_PRODUCT))
                continue
            level = published.level(depth)
            row = wmts.value(layer, published, latitude, longitude, day, level, today)
            if row[0] is not None:
                return _found(row, layer, published, day, level, latitude, longitude)
            if _is_hole(layer, published, day, depth, today):
                misses.append(Missing(NO_DAY))
                continue
            models.append((layer, published, level))
        except client.Unavailable as error:
            misses.append(Missing(CHANGED if error.reason == 'changed' else DOWN))
    near = []
    for layer, published, level in models:
        try:
            at = _nearest(pool, layer, published, latitude, longitude, day, level, today)
            row = wmts.value(layer, published, *at, day, level, today) if at else wmts.NOTHING
            if row[0] is not None:
                near.append(_found((row[0], *_cell(row, *at)), layer, published, day, level, latitude, longitude))
        except client.Unavailable as error:
            misses.append(Missing(CHANGED if error.reason == 'changed' else DOWN))
    if near:
        return min(near, key=lambda found: found.km)
    if models:
        misses.append(Missing(NO_SEA))
    return min(misses, key=lambda miss: TELLING.index(miss.reason))


def everything_at(quantities, latitude, longitude, day, depth, today):
    """{quantity key: Found or Missing}: the water of a place, every quantity of the map. Where the place is land to a
    model (a farm at the coast), its nearest sea cell within NEAREST_KM, its distance with it."""
    with client.slot('data'), ThreadPoolExecutor(WORKERS) as pool, ThreadPoolExecutor(len(quantities)) as each:
        # the products first, each once: the quantities share them
        products = {layer.product for quantity in quantities for layer in quantity.layers
                    if layer.reaches(latitude, longitude)}
        list(pool.map(_try_product, products))
        rows = each.map(lambda quantity: _at(pool, quantity, latitude, longitude, day, depth, today), quantities)
        return {quantity.key: row for quantity, row in zip(quantities, rows)}


def _try_product(product):
    try:
        wmts.published(product)
    except client.Unavailable:
        pass                                # said where the value is asked for


@dataclass(frozen=True)
class Days:
    """A quantity day by day at one cell: `values` has None on a day without one, `failed` how many days got no answer."""
    found: Found
    days: list
    values: list
    failed: int


def day_by_day(quantity, latitude, longitude, day, depth, today, back):
    """The quantity at the place over the `back` days before `day` and to it, from today or a day ahead also the forecast
    (the `back` days are then those before today); from the one product (and the one cell) that has it on `day`; Missing
    when none has."""
    with client.slot('data'), ThreadPoolExecutor(WORKERS) as pool:
        found = _at(pool, quantity, latitude, longitude, day, depth, today)
        if isinstance(found, Missing):
            return found
        held = wmts.versions(found.layer)
        last = max(end for each in held for _start, end in each.spans)
        until = min(day, today)
        if day < today:
            last = min(last, day)
        days = [until - timedelta(days=back - step) for step in range(back + (last - until).days + 1)]

        def one(each):
            published = wmts.for_day(found.layer, each)
            if published is None:
                return None, False
            level = None if found.depth is None else published.level(found.depth)
            try:
                return wmts.value(found.layer, published, found.latitude, found.longitude, each, level, today)[0], False
            except client.Unavailable:
                return None, True
        rows = list(pool.map(one, days))
        return Days(found, days, [value for value, _failed in rows], sum(failed for _value, failed in rows))
