"""What the sea chemistry map says of a place: the value of a quantity there on a day and at a depth, every quantity at
once, a quantity day by day. Everything comes from Copernicus Marine at the moment it is asked and is shown with what it
is: the product, satellite or model, the day, the depth, how far the cell is from the place. Nothing here feeds an alarm
or a limit, and what is missing is said with its reason, never filled in. What is kept of the temperature and the oxygen is
seamap/history.py's, which finds its cell here (`cell`)."""
import math
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, timedelta

from . import client, wmts
from .catalogue import OPEN_SEA, SATELLITE, Layer

EARTH_KM = 6371.0
WORKERS = 12                            # questions out at once for one request (they wait, they do not work)
CLOSEST = 8                             # cells asked, at most, to say which is the nearest
LOOK_BACK = 10                          # days a satellite value is looked for behind the day asked
# why there is no value
NO_PRODUCT, NO_DAY, NO_SEA, NO_VIEW, DOWN = 'no_product', 'no_day', 'no_sea', 'no_view', 'down'
CHANGED = 'changed'                     # the product's unit is not the one the catalogue counts on


@dataclass(frozen=True)
class Found:
    """A value with what it is: `layer`'s, on `day`, at `depth` metres (None: the surface as a satellite sees it), from
    the cell at (latitude, longitude), `km` from the place in the direction `bearing` (degrees). `beside`: it is not the cell
    the place lies in, which is land to the product, but the nearest one with sea. `passed`: the products that come before
    `layer` here and had nothing for the day, or did not answer."""
    value: float
    layer: Layer
    published: wmts.Published
    day: date
    depth: float
    latitude: float
    longitude: float
    km: float
    bearing: float
    beside: bool = False
    passed: tuple = ()


@dataclass(frozen=True)
class Missing:
    reason: str
    last: date = None        # the product's newest day, when the day asked is what is missing
    first: date = None       # its first day, when the day asked is before it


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


def _found(row, layer, published, day, level, latitude, longitude, beside=False, passed=()):
    cell_lat, cell_lon = _cell(row, latitude, longitude)
    return Found(row[0], layer, published, day, None if level is None else max(0.0, -float(level)), cell_lat, cell_lon,
                 distance_km(latitude, longitude, cell_lat, cell_lon), bearing(latitude, longitude, cell_lat, cell_lon),
                 beside, tuple(passed))


def _no_day(day, spans):
    """Why a product that has `spans` has nothing on `day`: with its newest day, or the first when it begins later."""
    first, last = min(first for first, _last in spans), max(last for _first, last in spans)
    return Missing(NO_DAY, first=first) if day < first else Missing(NO_DAY, last)


def _nearest(pool, layer, published, latitude, longitude, day, level, today, reach):
    """A point in the nearest cell with a value within `reach` km of a place on land for the product, or None: the sea is
    read off the picture of the water round it (wmts.sea), then the nearest cells are asked where their middles are. A
    product's quantities share its grid, so it is looked for once for all of them."""
    def look():
        points = list(_sea_round(pool, layer, published, latitude, longitude, day, level, today, reach))
        best, half = None, layer.grid_km / 2
        for _question in range(CLOSEST):
            near = min(points, default=None)
            if near is None or best is not None and near[0] >= best[0]:
                break                                   # no cell left whose middle could be nearer
            row = wmts.value(layer, published, near[1], near[2], day, level, today)
            middle = _cell(row, near[1], near[2])
            km = distance_km(latitude, longitude, *middle)
            if row[0] is not None and km <= reach and (best is None or km < best[0]):
                best = km, (near[1], near[2])
            east = 111.2 * math.cos(math.radians(latitude))
            points = [each for each in points if each is not near and (abs(each[1] - middle[0]) * 111.2 > half
                                                                      or abs(each[2] - middle[1]) * east > half)]
        return best[1] if best else (), wmts.DAY, 200
    key = ('nearest', layer.product, layer.grid_km, published.version, level, reach, round(latitude, 3), round(longitude, 3))
    return wmts.facts.once(key, look) or None


def _sea_round(pool, layer, published, latitude, longitude, day, level, today, reach):
    """(km, latitude, longitude) of every pixel with a value within `reach` km of a place, off the layer's tiles."""
    zoom = wmts.sea_zoom(layer, latitude)
    west, north = wmts.pixel(*away(latitude, longitude, reach * 1.42, 315), zoom)[:2]
    east, south = wmts.pixel(*away(latitude, longitude, reach * 1.42, 135), zoom)[:2]
    tiles = [(column, row) for row in range(north, south + 1) for column in range(west, east + 1)]
    pictures = pool.map(lambda tile: wmts.sea(layer, published, zoom, *tile, day, level, today), tiles)
    for (column, row), picture in zip(tiles, pictures):
        at = picture.find(b'\xff')
        while at >= 0:
            point = wmts.place(column, row, at % wmts.TILE_PIXELS, at // wmts.TILE_PIXELS, zoom)
            km = distance_km(latitude, longitude, *point)
            if km <= reach:
                yield km, *point
            at = picture.find(b'\xff', at + 1)


def _is_hole(layer, published, day, depth, today):
    """Whether a model has nothing at all on `day`, a day inside its own span: no value either at a place that is open sea
    for it (catalogue.OPEN_SEA). Copernicus leaves such days out (22 to 27.10.2026 in the Arctic oxygen); without this
    question the place itself would pass for land."""
    return wmts.value(layer, published, *OPEN_SEA[layer.product, layer.grid_km], day, published.level(depth), today)[0] is None


def _satellite(pool, layer, latitude, longitude, day, today):
    """A satellite layer's newest value at the place on `day` or the days behind it, or a Missing."""
    held = wmts.versions(layer)
    spans = [span for each in held for span in each.spans if each.covers(latitude, longitude)]
    if not spans:
        return Missing(NO_PRODUCT)
    start = min(day, max(last for _first, last in spans))
    if (day - start).days > LOOK_BACK:
        return _no_day(day, spans)
    asked = []
    for back in range(LOOK_BACK + 1):
        behind = start - timedelta(days=back)
        published = wmts.for_day(layer, behind)
        if (day - behind).days <= LOOK_BACK and published is not None and published.covers(latitude, longitude):
            asked.append((behind, published))
    if not asked:
        return _no_day(day, spans)
    # the day itself first: most often it has the value and the rest is never asked
    for part in (asked[:1], asked[1:]):
        rows = list(pool.map(lambda each: wmts.value(layer, each[1], latitude, longitude, each[0], None, today), part))
        for (behind, published), row in zip(part, rows):
            if row[0] is not None:
                return _found(row, layer, published, behind, None, latitude, longitude)
    return Missing(NO_VIEW)


# What a person is told when several products miss, the most telling first.
TELLING = (CHANGED, DOWN, NO_VIEW, NO_DAY, NO_SEA, NO_PRODUCT)


def at(pool, quantity, latitude, longitude, day, depth, today, reach, sure=False):
    """A quantity at a place: Found, or Missing with the most telling reason. A product that does not answer or lacks the day
    is passed over for the next one, and the answer says whose it is. `sure`: it is not (`cell`): one that does not answer
    raises Unavailable, one that lacks the day is a Missing NO_DAY at once."""
    misses, models, passed = [], [], []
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
                spans = [span for each in wmts.versions(layer) if each.covers(latitude, longitude) for span in each.spans]
                misses.append(_no_day(day, spans) if spans else Missing(NO_PRODUCT))
                if sure and spans:
                    return misses[-1]
                passed += [layer] if spans else []
                continue
            if not published.covers(latitude, longitude):
                misses.append(Missing(NO_PRODUCT))
                continue
            level = published.level(depth)
            row = wmts.value(layer, published, latitude, longitude, day, level, today)
            if row[0] is not None:
                return _found(row, layer, published, day, level, latitude, longitude, passed=passed)
            if _is_hole(layer, published, day, depth, today):
                misses.append(Missing(NO_DAY))
                if sure:
                    return misses[-1]
                passed.append(layer)
                continue
            models.append((layer, published, level))
        except client.Unavailable as error:
            if sure:
                raise
            misses.append(Missing(CHANGED if error.reason == 'changed' else DOWN))
            passed.append(layer)
    near = []
    for layer, published, level in models:
        try:
            at = _nearest(pool, layer, published, latitude, longitude, day, level, today, reach)
            row = wmts.value(layer, published, *at, day, level, today) if at else wmts.NOTHING
            if row[0] is not None:
                near.append(_found((row[0], *_cell(row, *at)), layer, published, day, level, latitude, longitude, beside=True,
                                   passed=passed))
        except client.Unavailable as error:
            if sure:
                raise
            misses.append(Missing(CHANGED if error.reason == 'changed' else DOWN))
    if near:
        return min(near, key=lambda found: found.km)
    if models:
        misses.append(Missing(NO_SEA))
    return min(misses, key=lambda miss: TELLING.index(miss.reason))


# The days, behind today, a place is looked for on: a product left out up to five weeks (the Arctic oxygen, 3.9 to 6.10.2026).
REFERENCE = (0, 10, 20, 60, 180, 365)


def cell(pool, quantity, latitude, longitude, depth, today, reach):
    """Where a quantity is read at a place from now on (seamap/history.py): the Found of a day the product has, or Missing. Only
    a definite answer: were a product that fails, or lacks today, passed over for the next one as on the map, one lost
    question would move a site to another model and change its whole history. Unavailable when one does not answer."""
    for behind in REFERENCE:
        found = at(pool, quantity, latitude, longitude, today - timedelta(days=behind), depth, today, reach, sure=True)
        if isinstance(found, Found) or found.reason != NO_DAY:
            break
    return found


def everything_at(quantities, latitude, longitude, day, depth, today, reach):
    """{quantity key: Found or Missing}: the water of a place, every quantity of the map. Where the place is land to a
    model (a farm at the coast), its nearest sea cell within `reach` km, its distance with it."""
    with client.slot('data'), ThreadPoolExecutor(WORKERS) as pool, ThreadPoolExecutor(len(quantities)) as each:
        # the products first, each once: the quantities share them
        products = {layer.product for quantity in quantities for layer in quantity.layers
                    if layer.reaches(latitude, longitude)}
        list(pool.map(_try_product, products))
        rows = each.map(lambda quantity: at(pool, quantity, latitude, longitude, day, depth, today, reach), quantities)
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


def day_by_day(quantity, latitude, longitude, day, depth, today, back, reach):
    """The quantity at the place over the `back` days before `day` and to it, from today or a day ahead also the forecast
    (the `back` days are then those before today); from the one dataset (and the one cell) that has it on `day`, never joined
    to another, whose figures step where they meet: a day it lacks has no value. Missing when none has."""
    with client.slot('data'), ThreadPoolExecutor(WORKERS) as pool:
        found = at(pool, quantity, latitude, longitude, day, depth, today, reach)
        if isinstance(found, Missing):
            return found
        last = max(end for _start, end in found.published.spans)
        until = min(day, today)
        if day < today:
            last = min(last, day)
        days = [until - timedelta(days=back - step) for step in range(back + (last - until).days + 1)]

        def one(each):
            published = found.published
            if not published.has(each):
                return None, False
            level = None if found.depth is None else published.level(found.depth)
            try:
                return wmts.value(found.layer, published, found.latitude, found.longitude, each, level, today)[0], False
            except client.Unavailable:
                return None, True
        rows = list(pool.map(one, days))
        return Days(found, days, [value for value, _failed in rows], sum(failed for _value, failed in rows))
