"""The history and the days ahead of the sea's temperature and oxygen at a site, which its feeding is planned from: two years
back and as far ahead as the model goes (about a week), at the site's own depth (Site.sea_depth_m), each day read from
Copernicus Marine once and kept (models.SeaPlace, models.SeaDay).

- `fill` reads: it finds the site's cell (once a day), then at most BATCH days that are not kept yet, the newest first (the
  service answers one day a question). The page asks until none is left; the server's jobs do so for every sea cage site by
  themselves (`manage.py sea_history`), so a site given its coordinates has its history without anyone opening the page.
- `kept` only reads the database: what the page shows, and what the rations read (`temperatures`, farm/feeding/sea.py), with
  Copernicus unreachable too. A figure carries the day it was read.
- The days just past are worked out again by Copernicus: a day read less than SETTLED days after it is read again, once a
  day, and so is every day ahead.
- One cell and one version of the product for the whole history: two versions of a model differ (0.4 mg/L of oxygen off
  Norway in October 2026), so a history joined from two would have a step nobody measured. The days before the version
  begins are said, not filled."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from . import client, read, wmts
from .catalogue import BY_KEY
from .models import SeaDay, SeaPlace
from .services import CELL, complete, keep_days, keep_place

KEYS = ('temperature', 'oxygen')
DAYS_BACK = 730
BATCH = 90
SETTLED = 30        # days; our own margin over the one or two weeks the models work out again
# A day the product lacks today says nothing of the place: an earlier one finds the cell.
REFERENCE = (0, 10, 20)


def _place(site, key):
    """The kept place of the site as it stands now; None when it was looked for at other coordinates or another depth."""
    return SeaPlace.objects.filter(site=site, quantity=key, site_latitude=site.latitude, site_longitude=site.longitude,
                                   depth_m=site.sea_depth_m).first()


def _rows(place, since):
    return SeaDay.objects.filter(**{name: getattr(place, name) for name in CELL}, day__gte=since)


def _look(pool, site, key, today):
    """Finds the site's cell and keeps it. Unavailable when Copernicus does not answer: a place kept before then stands."""
    for behind in REFERENCE:
        found = read.at(pool, BY_KEY[key], float(site.latitude), float(site.longitude), today - timedelta(days=behind),
                        site.sea_depth_m, today)
        if isinstance(found, read.Found):
            break
        if found.reason in (read.DOWN, read.CHANGED):
            raise client.Unavailable(found.reason)
    held = _place(site, key)
    if isinstance(found, read.Missing):
        if found.reason == read.NO_DAY and held is not None and held.dataset:       # days left out, not another place
            return keep_place(site, key, today, {name: getattr(held, name) for name in (*CELL, 'begins', 'ends')})
        return keep_place(site, key, today, {'reason': found.reason})
    cell = {'dataset': found.published.identifier, 'level': found.published.level(site.sea_depth_m) or '',
            'latitude': Decimal(f'{found.latitude:.4f}'), 'longitude': Decimal(f'{found.longitude:.4f}')}
    return keep_place(site, key, today, {
        **cell, 'begins': min(first for first, _last in found.published.spans),
        'ends': max(last for _first, last in found.published.spans),
        'complete_on': held.complete_on if held is not None and all(getattr(held, n) == v for n, v in cell.items()) else None})


def _wanted(place, today):
    """The days of a found place that are to be read (the newest first): not kept yet, or read before they were settled and
    not today."""
    since = max(place.begins, today - timedelta(days=DAYS_BACK))
    kept_well = {row.day for row in _rows(place, since).only('day', 'read_on')
                 if row.read_on == today or (row.read_on - row.day).days >= SETTLED}
    days = (place.ends - timedelta(days=back) for back in range((place.ends - since).days + 1))
    return [day for day in days if day not in kept_well]


def left(site, key, today):
    """How many days of the site's `key` are still to be read today, from the database alone; the whole history where its
    place has not been looked for."""
    place = _place(site, key)
    if place is None:
        return DAYS_BACK
    if place.complete_on == today or place.looked_on == today and place.reason:
        return 0
    return max(1, len(_wanted(place, today))) if place.dataset else 1


def fill(site, key, today, batch=BATCH):
    """Reads at most `batch` days of the site's `key` that are not kept yet; how many are still not. 0 at once, and no
    question abroad, when all were read today already. Unavailable when Copernicus does not answer."""
    place = _place(site, key)
    if place is not None and (place.complete_on == today or place.looked_on == today and place.reason):
        return 0
    with client.slot('data'), ThreadPoolExecutor(read.WORKERS) as pool:
        if place is None or place.looked_on != today:
            place = _look(pool, site, key, today)
        if place.reason:
            return 0
        layer, published = _published(place, key)
        wanted = [day for day in _wanted(place, today) if published.has(day)]

        def ask(day):
            try:
                return day, wmts.value(layer, published, float(place.latitude), float(place.longitude), day,
                                       place.level or None, today)[0], True
            except client.Unavailable:
                return day, None, False
        rows = list(pool.map(ask, wanted[:batch]))
    fresh = {day: value for day, value, arrived in rows if arrived}
    if fresh:
        keep_days(place, fresh, today)
    if rows and not fresh:
        raise client.Unavailable('down')
    if len(wanted) == len(fresh):
        complete(place, today)
    return len(wanted) - len(fresh)


def _layer(place, key):
    """The catalogue's layer a kept place's dataset is of (one product has a layer for Marmara and one for the Black Sea)."""
    product, dataset, _variable = place.dataset.split('/')
    name = wmts.VERSIONED.match(dataset)['name']
    return next((each for each in BY_KEY[key].layers if each.product == product and name in each.datasets), None)


def _published(place, key):
    """The layer and the dataset a kept place names, as published now; found again tomorrow if it is gone."""
    layer = _layer(place, key)
    each = next((each for each in wmts.versions(layer) if each.identifier == place.dataset), None) if layer else None
    if each is None:
        raise client.Unavailable('changed')
    return layer, each


@dataclass(frozen=True)
class Kept:
    """What is kept of a site's quantity: `place` (None: not looked for yet), its layer, and {day: SeaDay} from the first
    day asked on."""
    place: SeaPlace
    layer: object
    days: dict


def kept(site, key, today, back=DAYS_BACK):
    place = _place(site, key)
    layer = _layer(place, key) if place is not None and not place.reason else None
    if layer is None:                       # not looked for, none there, or of a dataset the catalogue no longer has
        return Kept(place, None, {})
    return Kept(place, layer, {row.day: row for row in _rows(place, today - timedelta(days=back))})


def temperatures(sites, since):
    """{site id: {day: (value °C, the day it was read, the depth in m)}} of the sites' sea from `since` on: what their
    rations read (farm.feeding.sea.register). The database alone; a site moved since its place was found has none."""
    found = {}
    for site in sites:
        place = _place(site, 'temperature')
        if place is None or place.reason:
            continue
        found[site.pk] = {row.day: (Decimal(str(round(row.value, 2))), row.read_on, abs(Decimal(place.level or '0')))
                          for row in _rows(place, since) if row.value is not None}
    return found


@dataclass(frozen=True)
class Span:
    """The figures of some days: their mean, lowest and highest (None without one), how many of the `asked` days had one."""
    mean: float | None
    lowest: float | None
    highest: float | None
    known: int
    asked: int


def span(days, first, last):
    """The Span of {day: SeaDay} from `first` to `last`."""
    asked = [first + timedelta(days=step) for step in range((last - first).days + 1)]
    values = [days[day].value for day in asked if day in days and days[day].value is not None]
    return Span(sum(values) / len(values), min(values), max(values), len(values), len(asked)) if values else \
        Span(None, None, None, 0, len(asked))
