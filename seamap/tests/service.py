"""A Copernicus Marine for the tests: answers `client.fetch` in the service's own formats (a capabilities document, a value
at a tile's pixel, a legend, a tile), from a sea a test describes. Nothing of a test leaves the machine: any other address
raises."""
import json
import math
from datetime import date
from unittest import mock
from urllib.parse import parse_qsl, urlsplit

from seamap import client, wmts
from seamap.catalogue import QUANTITIES, SATELLITE, UNITS

TODAY = date(2026, 12, 28)
PNG = b'\x89PNG\r\n\x1a\n-a-tile'
LEVELS = ('-50', '-20', '-10', '-5', '-1.0182366371154785')


def every_layer():
    return {(layer.product, layer.datasets[0], layer.variable): layer for quantity in QUANTITIES for layer in quantity.layers}


class Service:
    """`sea(product, variable, latitude, longitude, day, depth)` gives the stored value there, or None (land, a hole).
    `spans[product]` replaces the days a product has, `units[variable]` its unit, `down` the products that fail."""

    def __init__(self, sea=lambda *_place: None, spans=None, units=None, down=(), versions=('202611',)):
        self.sea, self.spans, self.units, self.down, self.versions = sea, spans or {}, units or {}, set(down), versions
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
        if product in self.down:
            raise client.Unavailable('timeout')
        count = 2 ** int(query['TILEMATRIX'])
        across = (int(query['TILECOL']) + (int(query['I']) + .5) / 256) / count
        down = (int(query['TILEROW']) + (int(query['J']) + .5) / 256) / count
        latitude = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * down))))
        longitude = across * 360 - 180
        value = self.sea(product, variable, latitude, longitude, date.fromisoformat(query['time'][:10]),
                         -float(query.get('elevation', 0)))
        return client.Answer(200, 'application/json', json.dumps({'type': 'FeatureCollection', 'features': [{
            'type': 'Feature', 'properties': {'lat': latitude, 'lon': longitude, 'value': value}}]}).encode())

    def GetLegend(self, _path, _query):
        return client.Answer(200, 'application/json', json.dumps(
            {'continuous': {'cmap': {'colorMap': [[68, 1, 84], [33, 145, 140], [253, 231, 37]]}}}).encode())

    def GetTile(self, _path, _query):
        return client.Answer(200, 'image/png', PNG)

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
