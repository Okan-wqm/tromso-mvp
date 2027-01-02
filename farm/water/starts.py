"""Starting values for the water limits a farm has not set: published figures with their source, offered on Setup › Reference data › Water
limits for the fish kept today that no limit judges (read.missing_limits). An offer is a link that opens the new limit's form with the
values typed in; nothing is saved, and nothing is judged by them, until a person who may add a limit has looked and saved. From then on
the row is the farm's own, edited like any other.

They are for salmon, trout and char (`SALMONIDS`), the fish the sources are about; another species is offered only what its source says of
every fish. A parameter without a start is not forgotten: TAN does its harm as NH₃, which its own limit judges, and how much nitrite does
depends on the chloride of the water, so one figure for every farm would be a guess (`NITRITE`)."""
from dataclasses import dataclass
from decimal import Decimal
from urllib.parse import urlencode

from django.urls import reverse
from django.utils.translation import gettext_lazy as _

from core import text

from . import parameters
from .evaluate import ALEVINS, ANY_WATER, EGGS

SALMONIDS = {'Salmo', 'Oncorhynchus', 'Salvelinus'}         # the genera of salmon, trout and char
# What a link gives the form (farm/resources/water_limit.py): the limit's fields.
NAMES = ('species', 'parameter', 'water_type', 'stage', 'critical_low', 'warning_low', 'warning_high', 'critical_high', 'reference')
NITRITE = _('Nitrite has no start here: what it does depends on the chloride of the water. Gutiérrez et al. (2019) kept salmon parr safe '
            'with at least 104 times as much chloride as nitrite-N. Ask your vet for the figure for your water.')


@dataclass(frozen=True)
class Start:
    parameter: str
    bounds: dict                # {bound's name: Decimal}
    reference: str              # the source as the limit keeps it: a name and a year, the same in every language
    water_type: str = ANY_WATER
    every_fish: bool = False    # the source is about fish in general, not salmonids alone
    stage: str = ''             # the life stage it is for (farm.models.water.FishStage), '' for every stage
    genera: frozenset = frozenset(SALMONIDS)

    def suits(self, species):
        return self.every_fish or species.genus in self.genera


STARTS = (
    Start('tgp_pct', {'warning_high': Decimal('105'), 'critical_high': Decimal('110')},
          'US EPA criterion: 110 %; Oregon OAR 340-041-0031: 105 % in hatchery water and water under 2 ft', every_fish=True),
    Start('co2_mg_l', {'warning_high': Decimal('12'), 'critical_high': Decimal('15')},
          'Mota et al. 2019: post-smolts grew less from 12 mg/L; Fivelstad 2013: harm suggested from 15 to 20 mg/L'),
    Start('nh3_n_mg_l', {'warning_high': Decimal('0.0103')},
          '0.0125 mg/L NH₃ as N: Piper et al. 1982, Fish Hatchery Management'),
    Start('nitrate_n_mg_l', {'warning_high': Decimal('100'), 'critical_high': Decimal('150')},
          'Davidson et al. 2017: post-smolts unharmed at 100 mg/L NO₃-N; later trial: faster heart rate above 150'),
)
BY_CODE = {start.parameter: start for start in STARTS}
# For the eggs and alevins of a species that only the limits of its grown fish judge (read.borrowed_limits).
OVA = 'Atlantic salmon eggs and alevins at 8 °C or below: Benchmark Genetics, management manual for eggs and fry'
YOUNG = tuple(Start('temperature_c', {'warning_high': Decimal('8')}, OVA, stage=stage, genera=frozenset({'Salmo'}))
              for stage in (EGGS, ALEVINS))


@dataclass(frozen=True)
class Offer:
    """A start for one species kept in one water type today, which no limit judges the parameter for there."""
    species: object
    start: Start

    @property
    def url(self):
        """The new limit's form with the start typed in."""
        given = {'species': self.species.pk, 'parameter': self.start.parameter, 'water_type': self.start.water_type,
                 **({'stage': self.start.stage} if self.start.stage else {}), 'reference': self.start.reference, **self.start.bounds}
        return f'{reverse("farm:waterlimit_create")}?{urlencode(given)}'

    @property
    def said(self):
        """'Atlantic salmon: CO₂ (mg/L), warning above 12, critical above 15'; 'Atlantic salmon, eggs: Temp. (°C), warning above 8'."""
        from ..models.water import FishStage
        words = {'critical_low': _('critical below %(value)s'), 'warning_low': _('warning below %(value)s'),
                 'warning_high': _('warning above %(value)s'), 'critical_high': _('critical above %(value)s')}
        from django.utils.formats import localize
        stage = f', {text.lower(FishStage(self.start.stage).label)}' if self.start.stage else ''
        return ', '.join([f'{self.species.shown_name}{stage}: {parameters.get(self.start.parameter).short}',
                          *(str(words[bound]) % {'value': localize(value)} for bound, value in self.start.bounds.items())])


def offered(missing=None, borrowed=None):
    """[Offer] of the fish kept today and the parameters no limit judges for them (`missing`: read.missing_limits' answer), each species
    and parameter once, in that answer's order, then of the eggs and alevins that the limits of the grown fish judge (`borrowed`:
    read.borrowed_limits'). A deleted species is offered none: its limits judge nothing."""
    from . import read
    missing = read.missing_limits() if missing is None else missing
    borrowed = read.borrowed_limits() if borrowed is None else borrowed
    found = {}
    for entry in missing:
        if entry.species.is_deleted:
            continue
        for parameter in entry.parameters:
            start = BY_CODE.get(parameter.code)
            if start is None or not start.suits(entry.species):
                continue
            if start.water_type in (ANY_WATER, entry.water_type):
                found.setdefault((entry.species.pk, start.parameter), Offer(entry.species, start))
    for entry in borrowed:
        for start in YOUNG:
            if start.parameter in {parameter.code for parameter in entry.parameters} and start.suits(entry.species):
                found.setdefault((entry.species.pk, start.parameter, start.stage), Offer(entry.species, start))
    return list(found.values())
