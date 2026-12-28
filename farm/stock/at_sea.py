"""The law's rule for the fish of one unit at sea (Site type sea cage), asked about where the stock is written and never
refused, as a unit's max density is; the number is the platform owner's, seeded with the law's (core.platform):

- **Fish in one unit** (LAW-9; akvakulturdriftsforskriften § 47a: "Antall fisk per produksjonsenhet i sjø skal ikke overstige
  200 000"): `most_fish`, asked by services `_questions` of a write that brings production fish into the unit (a stocking,
  an opening balance, a transfer, a grading, a recount up, the void of a loss) on the tick of its capacity. `room` is what
  the unit's drawer says. Cleaner fish are not counted, as they are not in the biomass (D-2): the law's text does not say."""
from dataclasses import dataclass

from django.utils.translation import gettext as _

from core import platform

from ..templatetags.stock import number, percent
from . import read

def most_fish(units):
    """{unit id: the most production fish it holds without a question} of those of `units` ({id: unit}) at sea."""
    sea = read.sea_units(units)
    return dict.fromkeys(sea, platform.sea_unit_max_fish()) if sea else {}


@dataclass(frozen=True)
class Room:
    """What a unit at sea holds now of the fish it may."""
    fish: int
    most: int

    @property
    def is_over(self):
        return self.fish > self.most

    @property
    def said(self):
        return _('%(fish)s of at most %(most)s fish (%(percent)s)') % {
            'fish': number(self.fish), 'most': number(self.most), 'percent': percent(100 * self.fish / self.most)}


def room(unit, stock):
    """The `Room` of a unit with fish the person may read (`stock`: its read.UnitStock); None on land and without fish."""
    most = most_fish({unit.pk: unit}).get(unit.pk) if stock is not None else None
    return None if most is None else Room(stock.count, most)
