"""Copernicus Marine's map service (WMTS, no account): what a product has (its layers, days and depths), a tile, a value at
a point, the colours. Only layers of the catalogue are asked for, and only with numbers this module writes itself."""
import json
import logging
import math
import re
from dataclasses import dataclass
from datetime import timedelta
from urllib.parse import urlencode
from xml.etree import ElementTree

from core.dates import read_day

from . import client
from .catalogue import UNITS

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


def published(product, wait=30):
    """What `product` has now ([Published]), asked once in six hours and by one thread at a time (a tile does not wait for
    it, `wait` 0: it is asked for again)."""
    def ask():
        answer = _ask(f'/{product}', timeout=20, REQUEST='GetCapabilities')
        if answer.status != 200:
            raise client.Unavailable('down')
        try:
            found = parse(answer.body)
        except (ElementTree.ParseError, ValueError, AttributeError, TypeError) as error:
            raise client.Unavailable('down') from error
        return found, 6 * HOUR, len(answer.body) // 4
    return facts.once(('product', product), ask, wait)


def versions(layer, wait=30):
    """The published versions of a catalogue layer, the newest first. One stored in another unit than the catalogue counts
    on is left out; with none left, Unavailable('changed')."""
    found, changed = [], False
    for each in published(layer.product, wait):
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


def for_day(layer, day, wait=30):
    """The newest version of the layer that has `day`, or None."""
    return next((each for each in versions(layer, wait) if each.has(day)), None)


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


NOTHING = (None, None, None)


def value(layer, found, latitude, longitude, day, level, today):
    """(value, latitude, longitude) of the cell a place falls in, in the unit shown; (None, None, None) on land, in a hole
    or on a day the product does not have. The service is asked for a pixel of a tile, at most about a quarter of a cell
    wide (under 1.6 km for the coarsest model, some 25 m for Sentinel-2), never by the place's own coordinates."""
    zoom = max(6, min(13, round(math.log2(40075 * math.cos(math.radians(latitude)) / TILE_PIXELS / (layer.grid_km / 4)))))
    column, row, i, j = pixel(latitude, longitude, zoom)
    key = ('value', found.identifier, day, level, zoom, column, row, i, j)
    kept = facts.get(key)
    if kept is None:
        query = {'LAYER': found.identifier, 'TILEMATRIXSET': 'EPSG:3857', 'TILEMATRIX': zoom, 'TILEROW': row,
                 'TILECOL': column, 'I': i, 'J': j, 'INFOFORMAT': 'application/json', 'time': f'{day.isoformat()}T00:00:00Z'}
        if level is not None:
            query['elevation'] = level
        answer = _ask(REQUEST='GetFeatureInfo', **query)
        kept = NOTHING
        if answer.status == 200:
            try:
                facts_of = json.loads(answer.body)['features'][0]['properties']
                stored = facts_of.get('value')
                if isinstance(stored, (int, float)) and not isinstance(stored, bool) and math.isfinite(stored):
                    kept = (stored * layer.scale + layer.offset, facts_of.get('lat'), facts_of.get('lon'))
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
