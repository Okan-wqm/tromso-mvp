"""Copernicus Marine's map service (WMTS, no account): what a product has (its layers, days and depths), a tile, a value at
a point, the colours. Only layers of the catalogue are asked for, and only with numbers this module writes itself."""
import json
import logging
import math
import re
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import timedelta
from urllib.parse import urlencode
from xml.etree import ElementTree

from core.dates import read_day

from . import client, png
from .catalogue import FILLED, LIMITS, UNITS

logger = logging.getLogger(__name__)

SERVICE = f'https://{client.COPERNICUS}/teroWmts'
OWS, WMTS = '{http://www.opengis.net/ows/1.1}', '{http://www.opengis.net/wmts/1.0}'
VERSIONED = re.compile(r'^(?P<name>.+?)(?:_(?P<version>[0-9]{6}))?$')
HOUR, DAY = 3600, 86400
SETTLED = timedelta(days=10)            # older than this, a day is not worked out again: kept a day instead of an hour
TILE_PIXELS = 256

facts = client.Kept(16 * 1024 * 1024)       # what products have, values at points, colours
pictures = client.Kept(48 * 1024 * 1024)    # tiles


@dataclass(frozen=True)
class Published:
    """A dataset's variable as the service publishes it now."""
    identifier: str
    version: str
    bounds: tuple            # west, south, east, north
    spans: tuple             # ((first day, last day), ...)
    levels: tuple            # the depths as the service writes them ('-1.0182366371154785'), () for a surface product
    unit: str = ''           # what its values are stored in, as the service writes it

    def has(self, day):
        return any(first <= day <= last for first, last in self.spans)

    def covers(self, latitude, longitude):
        west, south, east, north = self.bounds
        return west <= longitude <= east and south <= latitude <= north

    def level(self, depth):
        """The level nearest `depth` metres down, as the service writes it; None for a surface product."""
        return min(self.levels, key=lambda text: abs(-float(text) - depth)) if self.levels else None


def _ask(path='', timeout=10, **query):
    return client.fetch(f'{SERVICE}{path}?{urlencode({"SERVICE": "WMTS", "VERSION": "1.0.0", **query})}', timeout)


def _spans(texts):
    found = []
    for text in texts:
        parts = text.strip().split('/')
        first, last = read_day(parts[0][:10]), read_day(parts[1 if len(parts) > 1 else 0][:10])
        if first and last:
            found.append((first, last))
    return tuple(found)


def _corner(text):
    longitude, latitude = text.split()
    return float(longitude), float(latitude)


def parse(body):
    """[Published] of a product's capabilities document: every dataset's variable with its days, depths and extent."""
    found = []
    for layer in ElementTree.fromstring(body).iter(f'{WMTS}Layer'):
        identifier = (layer.findtext(f'{OWS}Identifier') or '').strip()
        box = layer.find(f'{OWS}WGS84BoundingBox')
        if identifier.count('/') != 2 or box is None:
            continue
        west, south = _corner(box.findtext(f'{OWS}LowerCorner'))
        east, north = _corner(box.findtext(f'{OWS}UpperCorner'))
        dimensions = {(d.findtext(f'{OWS}Identifier') or '').strip(): [(v.text or '').strip() for v in d.findall(f'{WMTS}Value')]
                      for d in layer.findall(f'{WMTS}Dimension')}
        dataset = VERSIONED.match(identifier.split('/')[1])
        found.append(Published(identifier, dataset['version'] or '', (west, south, east, north),
                               _spans(dimensions.get('time', [])), tuple(dimensions.get('elevation', [])),
                               (layer.findtext(f'.//{WMTS}Unit') or '').strip()))
    return found


def published(product, wait=30, lane=None):
    """What `product` has now ([Published]), asked once in six hours and by one thread at a time (a tile does not wait for
    it, `wait` 0: it is asked for again). `lane`: the slot the question takes when it has to be asked; None: the caller
    holds one already."""
    def ask():
        with client.slot(lane) if lane else nullcontext():
            answer = _ask(f'/{product}', timeout=20, REQUEST='GetCapabilities')
        if answer.status != 200:
            raise client.Unavailable('down')
        try:
            found = parse(answer.body)
        except (ElementTree.ParseError, ValueError, AttributeError, TypeError) as error:
            raise client.Unavailable('down') from error
        return found, 6 * HOUR, len(answer.body) // 4
    return facts.once(('product', product), ask, wait)


def versions(layer, wait=30, lane=None):
    """The published versions of a catalogue layer, the newest first. One stored in another unit than the catalogue counts
    on is left out; with none left, Unavailable('changed')."""
    found, changed = [], False
    for each in published(layer.product, wait, lane):
        _product, dataset, variable = each.identifier.split('/')
        if variable != layer.variable or VERSIONED.match(dataset)['name'] not in layer.datasets:
            continue
        if each.unit in UNITS[variable]:
            found.append(each)
        else:
            changed = True
            logger.error('%s is now stored in "%s", not in %s: left out', each.identifier, each.unit, sorted(UNITS[variable]))
    if changed and not found:
        raise client.Unavailable('changed')
    return sorted(found, key=lambda each: each.version, reverse=True)


def for_day(layer, day, wait=30, lane=None):
    """The newest version of the layer that has `day`, or None."""
    return next((each for each in versions(layer, wait, lane) if each.has(day)), None)


def _keep(day, today):
    return DAY if day < today - SETTLED else HOUR


def style(quantity, layer, low, high):
    """The colours, with their ends in the unit the service stores."""
    ends = '/'.join(f'{(end - layer.offset) / layer.scale:.6g}' for end in (low, high))
    return f'cmap:{quantity.colours},range:{ends}' + (',logScale' if quantity.log else '')


def tile(quantity, layer, found, zoom, x, y, day, depth, low, high, today):
    """The PNG of one map tile (256 px, land and holes transparent), or None where the service has none."""
    query = {'LAYER': found.identifier, 'STYLE': style(quantity, layer, low, high), 'FORMAT': 'image/png',
             'TILEMATRIXSET': 'EPSG:3857', 'TILEMATRIX': zoom, 'TILEROW': y, 'TILECOL': x,
             'time': f'{day.isoformat()}T00:00:00Z'}
    level = found.level(depth)
    if level is not None:
        query['elevation'] = level
    key = tuple(sorted(query.items()))
    body = pictures.get(key)
    if body is None:
        with client.slot('tile'):
            answer = _ask(REQUEST='GetTile', **query)
        if answer.status != 200 or answer.type != 'image/png':
            return None
        body = answer.body
        pictures.put(key, body, _keep(day, today), len(body))
    return body


def base_tile(zoom, x, y):
    """The PNG of the base map under the layers: EMODnet Bathymetry's land and sea floor."""
    key = ('base', zoom, x, y)
    body = pictures.get(key)
    if body is None:
        with client.slot('tile'):
            answer = client.fetch(f'https://{client.BASE_MAP}/2020/baselayer/web_mercator/{zoom}/{x}/{y}.png')
        if answer.status != 200 or answer.type != 'image/png':
            return None
        body = answer.body
        pictures.put(key, body, DAY, len(body))
    return body


def pixel(latitude, longitude, zoom):
    """(column, row, i, j) of a place in the Web Mercator tiles of `zoom`."""
    count = 2 ** zoom
    across = (longitude + 180) / 360 * count
    down = (1 - math.asinh(math.tan(math.radians(latitude))) / math.pi) / 2 * count
    column, row = min(int(across), count - 1), min(int(down), count - 1)
    return column, row, int((across - column) * TILE_PIXELS), int((down - row) * TILE_PIXELS)


def cell_zoom(layer):
    """The zoom at which a pixel of a tile is about a cell (half a cell to a whole one, in the middle of the layer's part of
    our coasts): nearer than this the tiles only repeat each cell as a square, so the page draws from these (seatiles.ts)."""
    south, north = max(layer.area[1], 35), min(layer.area[3], 72)
    side = 40075 * math.cos(math.radians((south + north) / 2)) / TILE_PIXELS
    return max(0, min(14, math.ceil(math.log2(side / layer.grid_km))))


def degree_pixel(latitude, longitude, zoom):
    """(column, row, i, j) of a place in the tiles of whole degrees (EPSG:4326: two tiles across at zoom 0)."""
    count = 2 ** zoom
    across, down = (longitude + 180) / 180 * count, (90 - latitude) / 180 * count
    column, row = min(int(across), 2 * count - 1), min(int(down), count - 1)
    return column, row, min(int((across - column) * TILE_PIXELS), 255), min(int((down - row) * TILE_PIXELS), 255)


def place(column, row, i, j, zoom):
    """(latitude, longitude) of the middle of a pixel of the Web Mercator tiles."""
    count = 2 ** zoom
    down = (row + (j + .5) / TILE_PIXELS) / count
    return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * down)))), (column + (i + .5) / TILE_PIXELS) / count * 360 - 180


def sea_zoom(layer, latitude):
    """The zoom at which a pixel is a quarter to half a cell at `latitude`: every cell has pixels of its own there."""
    side = 40075 * math.cos(math.radians(latitude)) / TILE_PIXELS
    return max(0, min(14, math.ceil(math.log2(side / (layer.grid_km / 2)))))


def sea(layer, found, zoom, column, row, day, level, today):
    """Where a tile has a value on `day`: TILE_PIXELS rows of as many bytes in one bytes, 0 where it has none."""
    query = {'LAYER': found.identifier, 'STYLE': 'cmap:gray', 'FORMAT': 'image/png', 'TILEMATRIXSET': 'EPSG:3857',
             'TILEMATRIX': zoom, 'TILEROW': row, 'TILECOL': column, 'time': f'{day.isoformat()}T00:00:00Z'}
    if level is not None:
        query['elevation'] = level
    key = ('sea', *sorted(query.items()))
    kept = pictures.get(key)
    if kept is None:
        answer = _ask(REQUEST='GetTile', **query)
        try:
            if answer.status != 200:
                raise ValueError(answer.status)
            kept = png.alpha(answer.body, TILE_PIXELS)
        except ValueError as error:
            logger.warning('Copernicus Marine gave no picture of %s on %s: %s', found.identifier, day, error)
            raise client.Unavailable('down') from error
        pictures.put(key, kept, _keep(day, today), len(kept))
    return kept


NOTHING = (None, None, None)
FINEST = 13                     # the nearest zoom a value is asked at


def value(layer, found, latitude, longitude, day, level, today):
    """(value, latitude, longitude) of the cell a place falls in, in the unit shown; (None, None, None) on land, in a hole
    or on a day the product left out: the service then answers 200 with an empty value. Any other answer says nothing of
    the sea (it refuses a question, a 400, for a day past the end or a version it no longer has): Unavailable, never
    "none". A value no sea has (catalogue.LIMITS: a file's own filler) is none, and logged; so is the value of a cell that is no
    result of the model's (catalogue.FILLED).

    The service is asked for a pixel of a tile, at most a sixteenth of a cell wide (400 m for the coarsest model), never by
    the place's own coordinates, and in the tiles of whole degrees (EPSG:4326). In the map's own (EPSG:3857) it reads a pixel
    up to 3 km too far south, as if latitude were spaced evenly over a tile, so a place got the next cell's figure and a cell
    on the coast none at all (found on 29.12.2026; the tiles' pictures are drawn right, `sea`)."""
    zoom = max(0, min(FINEST, math.ceil(math.log2(180 / TILE_PIXELS / (layer.grid_km / 111.2 / 16)))))
    column, row, i, j = degree_pixel(latitude, longitude, zoom)
    key = ('value', found.identifier, day, level, zoom, column, row, i, j)
    kept = facts.get(key)
    if kept is None:
        query = {'LAYER': found.identifier, 'TILEMATRIXSET': 'EPSG:4326', 'TILEMATRIX': zoom, 'TILEROW': row,
                 'TILECOL': column, 'I': i, 'J': j, 'INFOFORMAT': 'application/json', 'time': f'{day.isoformat()}T00:00:00Z'}
        if level is not None:
            query['elevation'] = level
        answer = _ask(REQUEST='GetFeatureInfo', **query)
        if answer.status != 200:
            logger.warning('Copernicus Marine refused a value of %s on %s: %s', found.identifier, day, answer.status)
            raise client.Unavailable('down')
        kept = NOTHING
        try:
            facts_of = json.loads(answer.body)['features'][0]['properties']
            stored = facts_of.get('value')
            if isinstance(stored, (int, float)) and not isinstance(stored, bool) and math.isfinite(stored):
                shown, (low, high) = stored * layer.scale + layer.offset, LIMITS[layer.variable]
                cell = facts_of.get('lat'), facts_of.get('lon')
                if any(math.dist(cell, each) < .005 for each in FILLED.get((layer.product, layer.grid_km), ()) if None not in cell):
                    pass
                elif low <= shown <= high:
                    kept = (shown, *cell)
                else:
                    logger.error('%s on %s gives %s, which no sea has: left out', found.identifier, day, shown)
        except (ValueError, KeyError, IndexError, TypeError, AttributeError) as error:
            raise client.Unavailable('down') from error
        facts.put(key, kept, _keep(day, today))
    return kept


def colours(quantity, layer, found, low, high):
    """The colour map the tiles are drawn with, lowest first, as '#rrggbb'."""
    key = ('colours', quantity.colours)
    kept = facts.get(key)
    if kept is None:
        answer = _ask(REQUEST='GetLegend', LAYER=found.identifier, STYLE=style(quantity, layer, low, high),
                      FORMAT='application/json')
        try:
            if answer.status != 200:
                raise ValueError(answer.status)
            rows = json.loads(answer.body)['continuous']['cmap']['colorMap']
            kept = ['#{:02x}{:02x}{:02x}'.format(*(int(part) for part in row[:3])) for row in rows]
        except (ValueError, KeyError, TypeError, IndexError) as error:
            raise client.Unavailable('down') from error
        facts.put(key, kept, DAY, 40 * len(kept))
    return kept
