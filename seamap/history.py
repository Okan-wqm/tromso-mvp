"""The history and the days ahead of the sea's temperature and oxygen at a site, which its feeding is planned from: two years
back and as far ahead as the model goes (about a week), at the site's own depth (Site.sea_depth_m), each day read from
Copernicus Marine once and kept (models.SeaPlace, models.SeaDay).

- `fill` reads: it finds the site's cell, then at most BATCH days that are not kept yet, the newest first (the service
  answers one day a question). The page asks until none is left; the server's jobs do so for every sea cage site by
  themselves (`manage.py sea_history`), so a site given its coordinates has its history without anyone opening the page.
- `kept` only reads the database: what the page shows, and what the rations read (`temperatures`, farm/feeding/sea.py), with
  Copernicus unreachable too. A figure carries the day it was read.
- The days just past are worked out again by Copernicus: a day read less than SETTLED days after it is read again, once a
  day, and so is every day ahead.
- One cell and one version of the product for the whole history: two versions of a model differ (0.4 mg/L of oxygen off
  Norway in October 2026), so a history joined from two would have a step nobody measured. The days before the version
  begins are said, not filled.
- **A found place stands.** It is looked for once, and only a definite answer counts (read.cell): a product that fails or
  lacks the day never hands the site to another model. It is left only when Copernicus replaces its dataset by a newer
  version: the new one is then read whole beside it (`coming`) and takes over when it is complete, or when the old one no
  longer has today and the new one does, and the activity log says so (services.take_over).
- Only Copernicus' own "none" is kept as an empty day; a refused or lost question is asked again (wmts.value), and an empty
  answer never takes a figure away (services.keep_days)."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from time import monotonic

from farm.feeding.sea import SeaWater
from farm.models import Site

from . import client, read, wmts
from .catalogue import BY_KEY
from .models import SeaDay, SeaPlace
from .services import CELL, asked, complete, keep_days, keep_place, look_again, take_over

KEYS = ('temperature', 'oxygen')
DAYS_BACK = 730
BATCH = 90
SETTLED = 30        # days; our own margin over the one or two weeks the models work out again


def keeps(site):
    """Whether the site's history is kept: a sea cage site that is not closed (with coordinates: it cannot be without)."""
    return site.type == Site.Type.SEA_CAGE and site.status != Site.Status.CLOSED


def _place(site, key, coming=False):
    """The kept place of the site as it stands now; None when it was looked for at other coordinates or another depth.
    `coming`: the one being read to replace it."""
    return SeaPlace.objects.filter(site=site, quantity=key, coming=coming, **asked(site)).first()


def _rows(place, since):
    return SeaDay.objects.filter(**{name: getattr(place, name) for name in CELL}, day__gte=since)


def _look(pool, site, key, today):
    """The fields of the place the site's `key` is read at: its cell, or why there is none. Unavailable when Copernicus does
    not answer every question of it."""
    found = read.cell(pool, BY_KEY[key], float(site.latitude), float(site.longitude), site.sea_depth_m, today, site.sea_reach_km)
    if isinstance(found, read.Missing):
        return {'reason': found.reason}
    return {'dataset': found.published.identifier, 'level': found.published.level(site.sea_depth_m) or '',
            'latitude': Decimal(f'{found.latitude:.4f}'), 'longitude': Decimal(f'{found.longitude:.4f}'), **_ends(found.published)}


def _ends(published):
    """A dataset's first and last day, as a place keeps them."""
    return {'begins': min(first for first, _last in published.spans), 'ends': max(last for _first, last in published.spans)}


def _look_at(pool, site, key, place, today):
    """The day's look at where the site is read: (its place, the one coming to replace it or None). A found place stands
    while its dataset is the newest Copernicus has for today."""
    if place is None or place.reason:
        return keep_place(site, key, today, _look(pool, site, key, today)), None
    layer, published = _published(place, key)
    newest = wmts.for_day(layer, today) if layer is not None else None
    if published is not None and newest in (None, published):
        look_again(place, today, **_ends(published))
        return place, None
    found = _look(pool, site, key, today)
    coming = _place(site, key, coming=True)
    if found.get('dataset') and any(found[name] != getattr(place, name) for name in CELL):
        if coming is not None and all(found[name] == getattr(coming, name) for name in CELL):
            look_again(coming, today, begins=found['begins'], ends=found['ends'])
        else:
            coming = keep_place(site, key, today, found, coming=True)
    look_again(place, today, **(_ends(published) if published is not None else {}))
    return place, coming


def _done(place, today):
    """Whether nothing of the place is left to read today."""
    return place is None or place.complete_on == today or place.looked_on == today and place.reason != ''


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
    place, coming = _place(site, key), _place(site, key, coming=True)
    if place is None:
        return DAYS_BACK
    return sum(0 if _done(each, today) else max(1, len(_wanted(each, today))) if each.dataset else 1 for each in (place, coming))


def fill(site, key, today, batch=BATCH, ends=None):
    """Reads at most `batch` days of the site's `key` that are not kept yet; how many are still not. 0 at once, and no
    question abroad, when all were read today already. `ends`: the moment (time.monotonic) past which no further day is
    asked for. Unavailable when Copernicus does not answer."""
    place, coming = _place(site, key), _place(site, key, coming=True)
    if place is not None and _done(place, today) and _done(coming, today):
        return 0
    arrived = lost = still = 0
    with client.slot('data'), ThreadPoolExecutor(read.WORKERS) as pool:
        if place is None or place.looked_on != today:
            place, coming = _look_at(pool, site, key, place, today)
        for each in (place, coming):                # what feeds the fish today first, then what is to replace it
            if _done(each, today):
                continue
            here, missed, rest = _read(pool, each, key, today, batch - arrived - lost, ends)
            arrived, lost, still = arrived + here, lost + missed, still + rest
    if lost and not arrived:
        raise client.Unavailable('down')
    if coming is not None and (_done(coming, today) or _has(coming, today) and not _has(place, today)):
        take_over(place, coming)
    return still


def _read(pool, place, key, today, batch, ends):
    """Asks for at most `batch` days of a place and keeps those that arrive: (how many arrived, how many were lost, how many
    are still to be read)."""
    layer, published = _published(place, key)
    if published is None:                           # Copernicus has it no more: what is kept of it stands
        complete(place, today)
        return 0, 0, 0
    wanted = [day for day in _wanted(place, today) if published.has(day)]

    def ask(day):
        if ends is not None and monotonic() >= ends:
            return None
        try:
            return day, wmts.value(layer, published, float(place.latitude), float(place.longitude), day, place.level or None,
                                   today)[0]
        except client.Unavailable:
            return day, client.Unavailable
    rows = [row for row in pool.map(ask, wanted[:max(0, batch)]) if row is not None]
    fresh = {day: value for day, value in rows if value is not client.Unavailable}
    if fresh:
        keep_days(place, fresh, today)
    if len(wanted) == len(fresh):
        complete(place, today)
    return len(fresh), len(rows) - len(fresh), len(wanted) - len(fresh)


def _has(place, day):
    return _rows(place, day).filter(day=day, value__isnull=False).exists()


def _layer(place, key):
    """The catalogue's layer a kept place's dataset is of (one product has a layer for Marmara and one for the Black Sea)."""
    product, dataset, _variable = place.dataset.split('/')
    name = wmts.VERSIONED.match(dataset)['name']
    return next((each for each in BY_KEY[key].layers if each.product == product and name in each.datasets), None)


def _published(place, key):
    """The layer and the dataset a kept place names, as published now; None for a layer the catalogue no longer has and for a
    dataset Copernicus no longer has. Unavailable when it does not answer: that says nothing of what it has."""
    layer = _layer(place, key)
    return layer, next((each for each in wmts.versions(layer) if each.identifier == place.dataset), None) if layer else None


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


def temperatures(sites, since, today):
    """{site id: farm.feeding.sea.SeaWater} of the sites' sea from `since` on: what their rations read (farm.feeding.sea.
    register). The database alone; a site moved since its place was found has no days yet, and says it is being read; one
    with no sea near enough is left out."""
    found = {}
    for site in sites:
        place = _place(site, 'temperature')
        if place is None:
            found[site.pk] = SeaWater({}, unread=True)
            continue
        if place.reason:
            continue
        rows = {row.day: row for row in _rows(place, since)}
        first, last = max(since, place.begins, today - timedelta(days=DAYS_BACK)), min(today, place.ends)
        found[site.pk] = SeaWater(
            {day: (Decimal(str(round(row.value, 2))), row.read_on) for day, row in rows.items() if row.value is not None},
            abs(Decimal(place.level or '0')), Decimal(str(round(km_away(site, place), 1))),
            any(first + timedelta(days=step) not in rows for step in range((last - first).days + 1)))
    return found


def km_away(site, place):
    """How far the place's cell is from the site."""
    return read.distance_km(float(site.latitude), float(site.longitude), float(place.latitude), float(place.longitude))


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
