"""The open sea's temperature for the units of a site that is fed by it (Site.temperature_source, Copernicus Marine; the
owner, 28.12.2026: a farm chooses its sensors or Copernicus). The app that keeps the sea's days registers a reader (seamap,
`history.temperatures`); the farm never imports it, and without one no site has sea days.

- The ration of a day reads that day's own figure, a past day's as well as today's and the days ahead a model has (about a
  week), in place of the measured temperature (farm/feeding/ration.py, Policy.basis). It is a model's figure for the open
  water at the site, never said to be measured, and it caps growth as a temperature profile's does.
- Past the last of them the plan ahead reads the temperature profile in force, else holds the last one and says so.
- A day without a figure (Copernicus left it out, or it is not read yet) is fed as if the site read its own measurements,
  and says that Copernicus has none. A figure read some days ago stands, with the day it was read.
- What a medicine withdrawal and a purging fast count their degree-days from never reads it (farm/water/degree_days.py)."""
from dataclasses import replace
from datetime import timedelta

from farm.models import Site

from .ration import NO_SEA_DAY, SeaTemperature

_reader = None
# A figure of today or a day ahead read longer ago than this says when it was read (the server reads them every day).
READ_LATELY = timedelta(days=1)


def register(reader):
    """`reader(sites, since)` -> {site id: {day: (value °C, the day it was read, the depth in m)}}, no question abroad."""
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
        self.days = _reader(list(by_site.values()), first) if by_site and _reader is not None else {}

    def at(self, unit_id, day):
        """None for a unit whose site reads its own measurements; else the ration.SeaTemperature of the day, or NO_SEA_DAY."""
        if unit_id not in self.site_of:
            return None
        days, today = self.days.get(self.site_of[unit_id], {}), self.today[unit_id]
        if day in days:
            value, read_on, depth = days[day]
            old = day >= today and today - read_on > READ_LATELY
            return SeaTemperature(value, day, depth, read_on if old else None)
        return NO_SEA_DAY

    def held(self, unit_id, day):
        """What a day ahead past the figures reads where no temperature profile is in force: the last figure of today or
        after, held; None without one."""
        days = self.days.get(self.site_of.get(unit_id), {})
        last = max(days, default=None)
        if last is None or not self.today[unit_id] <= last < day:
            return None
        return replace(self.at(unit_id, last), held=True)
