"""A Copernicus Marine for the tests: answers `client.fetch` in the service's own formats (a capabilities document, a value
at a tile's pixel, a legend, a tile), from a sea a test describes. Nothing of a test leaves the machine: any other address
raises."""
import itertools
import json
import math
import struct
import zlib
from datetime import date
from unittest import mock
from urllib.parse import parse_qsl, urlsplit

from seamap import client, wmts
from seamap.catalogue import QUANTITIES, SATELLITE, UNITS

TODAY = date(2026, 12, 28)
PNG = b'\x89PNG\r\n\x1a\n-a-tile'


def picture(raw, side=256):
    """An RGBA PNG of rows that each begin with their filter."""
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', side, side, 8, 6, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b''))


LEVELS = ('-50', '-20', '-10', '-5', '-1.0182366371154785')


def every_layer():
    return {(layer.product, layer.datasets[0], layer.variable): layer for quantity in QUANTITIES for layer in quantity.layers}


class Service:
    """`sea(product, variable, latitude, longitude, day, depth)` gives the stored value there, or None (land, a hole).
    `spans[product]` replaces the days a product has, `units[variable]` its unit, `down` the products that fail; every value
    question is refused (a 400) while `refuses`, and those `loses(number of the question)` names get no answer.
    `cell`: (degrees of latitude, of longitude) a cell is wide: the value is then that of the cell's middle."""

    def __init__(self, sea=lambda *_place: None, spans=None, units=None, down=(), versions=('202611',), refuses=False,
                 loses=lambda _number: False, cell=None):
        self.sea, self.spans, self.units, self.down, self.versions = sea, spans or {}, units or {}, set(down), versions
        self.refuses, self.loses, self.values, self.cell = refuses, loses, itertools.count(1), cell
        self.asked = []

    def fetch(self, url, timeout=10, limit=0):
        parts = urlsplit(url)
        assert parts.hostname in client.HOSTS, url
        self.asked.append(url)
        if parts.hostname == client.BASE_MAP:
            return client.Answer(200, 'image/png', PNG)
        query = dict(parse_qsl(parts.query))
        return getattr(self, query['REQUEST'])(parts.path.rsplit('/', 1)[-1], query)

    def GetCapabilities(self, product, _query):
        if product in self.down:
            raise client.Unavailable('down')
        rows = []
        for (of, dataset, variable), layer in every_layer().items():
            if of != product:
                continue
            first, last = self.spans.get(product) or (
                ('2026-11-10', '2026-12-27') if layer.kind == SATELLITE else ('2024-10-26', '2027-01-05'))
            west, south, east, north = layer.area
            levels = '' if layer.kind == SATELLITE else (
                '<Dimension><ows:Identifier>elevation</ows:Identifier>'
                + ''.join(f'<Value>{level}</Value>' for level in LEVELS) + '</Dimension>')
            unit = self.units.get(variable) or sorted(UNITS[variable])[0]
            rows += [f'<Layer><ows:Identifier>{product}/{dataset}_{version}/{variable}</ows:Identifier><ows:WGS84BoundingBox>'
                     f'<ows:LowerCorner>{west} {south}</ows:LowerCorner><ows:UpperCorner>{east} {north}</ows:UpperCorner>'
                     f'</ows:WGS84BoundingBox>{levels}<Dimension><ows:Identifier>time</ows:Identifier><Value>{first}T00:00:00Z/'
                     f'{last}T00:00:00Z/P1D</Value></Dimension><ows:Metadata><VariableInformation><Unit>{unit}</Unit>'
                     f'</VariableInformation></ows:Metadata></Layer>' for version in self.versions]
        body = ('<Capabilities xmlns="http://www.opengis.net/wmts/1.0" xmlns:ows="http://www.opengis.net/ows/1.1"><Contents>'
                + ''.join(rows) + '</Contents></Capabilities>')
        return client.Answer(200, 'text/xml', body.encode())

    def GetFeatureInfo(self, _path, query):
        product, _dataset, variable = query['LAYER'].split('/')
        if product in self.down or self.loses(next(self.values)):
            raise client.Unavailable('timeout')
        if self.refuses:
            return client.Answer(400, 'text/xml', b'<ExceptionReport/>')
        assert query['TILEMATRIXSET'] == 'EPSG:4326', 'the service reads a pixel of the other tiles in the wrong latitude'
        count = 2 ** int(query['TILEMATRIX'])
        across = (int(query['TILECOL']) + (int(query['I']) + .5) / 256) / count
        down = (int(query['TILEROW']) + (int(query['J']) + .5) / 256) / count
        latitude, longitude = self.middle(90 - down * 180, across * 180 - 180)
        value = self.sea(product, variable, latitude, longitude, date.fromisoformat(query['time'][:10]),
                         -float(query.get('elevation', 0)))
        return client.Answer(200, 'application/json', json.dumps({'type': 'FeatureCollection', 'features': [{
            'type': 'Feature', 'properties': {'lat': latitude, 'lon': longitude, 'value': value}}]}).encode())

    def middle(self, *place):
        return tuple(round(at / side) * side for at, side in zip(place, self.cell)) if self.cell else place

    def GetLegend(self, _path, _query):
        return client.Answer(200, 'application/json', json.dumps(
            {'continuous': {'cmap': {'colorMap': [[68, 1, 84], [33, 145, 140], [253, 231, 37]]}}}).encode())

    def GetTile(self, _path, query):
        """A picture opaque where the sea has a value, a value for four pixels each way."""
        product, _dataset, variable = query['LAYER'].split('/')
        if product in self.down or self.loses(next(self.values)):
            raise client.Unavailable('timeout')
        zoom, column, row = (int(query[name]) for name in ('TILEMATRIX', 'TILECOL', 'TILEROW'))
        day, depth = date.fromisoformat(query['time'][:10]), -float(query.get('elevation', 0))
        rows = []
        for y in range(0, 256, 4):
            line = b''.join((b'\x00' * 4 if self.sea(product, variable, *self.middle(*wmts.place(column, row, x + 1.5, y + 1.5, zoom)), day, depth)
                             is None else b'\x20\x20\x20\xff') * 4 for x in range(0, 256, 4))
            rows += [b'\x00' + line] * 4
        return client.Answer(200, 'image/png', picture(b''.join(rows)))

    def questions(self, kind):
        return [url for url in self.asked if f'REQUEST={kind}' in url]


class ServiceMixin:
    """Every question of the test goes to `self.service` (set it with `serve`); the memory and the rests start empty."""

    def setUp(self):
        super().setUp()
        client.rest_over()
        for kept in (wmts.facts, wmts.pictures):
            kept.clear()
            self.addCleanup(kept.clear)
        self.serve(Service())

    def serve(self, service):
        self.service = service
        patch = mock.patch.object(client, 'fetch', service.fetch)
        patch.start()
        self.addCleanup(patch.stop)
        return service
