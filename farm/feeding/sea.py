"""The open sea's temperature for the units of a site that is fed by it (Site.temperature_source, Copernicus Marine; the
owner, 28.12.2026: a farm chooses its sensors or Copernicus). The app that keeps the sea's days registers a reader (seamap,
`history.temperatures`); the farm never imports it, and without one no site has sea days.

- The ration of a day reads that day's own figure, a past day's as well as today's and the days ahead a model has (about a
  week), in place of the measured temperature (farm/feeding/ration.py, Policy.basis). It is a model's figure for the open
  water at the site, never said to be measured, and it caps growth as a temperature profile's does.
- Past the last of them the plan ahead reads the temperature profile in force, else holds the last one and says so.
- A day without a figure (Copernicus left it out, or it is not read yet) is fed as if the site read its own measurements,
  and says which. While days before it are still being read, a figure says so too: the estimate it stands on read something
  else for them and will move. A figure read some days ago, or read before its own day (a forecast nobody could read
  again), stands and says the day it was read.
- Every figure says how far from the site its water is (the model's cell, Site.sea_reach_km at most).
- What a medicine withdrawal and a purging fast count their degree-days from never reads it (farm/water/degree_days.py)."""
from dataclasses import dataclass, replace
from datetime import timedelta
from decimal import Decimal

from farm.models import Site

from .ration import NO_SEA_DAY, SEA_UNREAD, SeaTemperature

_reader = None
# A figure of today or a day ahead read longer ago than this says when it was read (the server reads them every day).
READ_LATELY = timedelta(days=1)


@dataclass(frozen=True)
class SeaWater:
    """What is kept of a site's sea: `days` {day: (value °C, the day it was read)}, of the cell `km` from the site at
    `depth_m` metres; `unread`: some of the days asked for are still to be read."""
    days: dict
    depth_m: Decimal = None
    km: Decimal = None
    unread: bool = False


def register(reader):
    """`reader(sites, since, today)` -> {site id: SeaWater} from `since` on, no question abroad; a site without sea near
    enough is left out."""
    global _reader
    _reader = reader


class SeaBook:
    """The sea's days of the units' sites from `first` on, read once; nothing is read when no site is fed by them."""

    def __init__(self, units, first, today):
        """`units`: Tank by id; `today`: {unit id: its today}."""
        self.today = today
        sites = {pk: unit.production_department.site for pk, unit in units.items() if unit.production_department_id}
        fed = {pk: site for pk, site in sites.items()
               if site is not None and site.temperature_source == Site.TemperatureSource.COPERNICUS}
        self.site_of = {pk: site.pk for pk, site in fed.items()}
        by_site = {site.pk: site for site in fed.values()}
        self.waters = (_reader(list(by_site.values()), first, max(today.values())) if by_site and _reader is not None else {})

    def _water(self, unit_id):
        return self.waters.get(self.site_of.get(unit_id), SeaWater({}))

    def at(self, unit_id, day):
        """None for a unit whose site reads its own measurements; else the ration.SeaTemperature of the day, or the
        ration.NoSeaDay that says why there is none."""
        if unit_id not in self.site_of:
            return None
        water, today = self._water(unit_id), self.today[unit_id]
        if day not in water.days:
            return SEA_UNREAD if water.unread else NO_SEA_DAY
        value, read_on = water.days[day]
        old = read_on < day if day < today else today - read_on > READ_LATELY
        return SeaTemperature(value, day, water.depth_m, water.km, read_on if old else None, water.unread)

    def held(self, unit_id, day):
        """What a day ahead past the figures reads where no temperature profile is in force: the last figure of today or
        after, held; None without one."""
        last = max(self._water(unit_id).days, default=None)
        if last is None or not self.today[unit_id] <= last < day:
            return None
        return replace(self.at(unit_id, last), held=True)
