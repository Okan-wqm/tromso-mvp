"""The water temperature a ration is read at, picked by the water's one rule (owner rule A9, `farm.water.read.choose`)
from the places a unit's water is read from (`tiers`, the points of the unit's own water, then its system's
loop, then the loops of the systems that system is nested in) and the lookup in them, `Series`, which takes the sensors
too (a sensor value counts as fresh for its channel's own `fresh_s`: its heartbeat times its fresh heartbeats, 3 unless
the farm set another). The ration only ever sees a Temperature.

- The candidates are the values with a temperature at the unit's own-water points (its sensors and its samples), at
  the loop point of its system and of that system's parents (the sensors on the loop point and on the system, and the
  loop's samples; a system without a loop point: its sensors, as the water page reads them), measured at or before the
  moment asked.
- The newest fresh value of the unit's own points wins; else the newest fresh value of the nearest system that has one;
  with nothing fresh, the newest of the unit's own, else of the nearest system's, marked stale: exactly what the unit's
  water shows (`farm.water.read.latest`). Fresh is the temperature parameter's freshness (24 h,
  farm/water/parameters.py).
- **However old, the newest temperature gives the ration** (owner amendment A11, 2026-11-08, the one explicit exception
  to A9.3 "a stale value never enters a calculation"; it replaced the 7-day cut-off of decision Q5): a stale one says
  so, "Based on the temperature from dd.mm.yyyy HH:MM (5 days old)" (`Temperature.warning`). **Unless a temperature
  profile is in force** for the fish and the measured one is older than the platform owner's limit (REVIEW-06-08 L8:
  PlatformSettings.ration_temperature_max_age_hours, 48 h until they set another): the profile then gives the ration
  and the pages say the measured one is too old (farm/feeding/ration.py, Policy.basis). This book still returns the
  measured one, which the Water column shows.
- No temperature ever recorded: None here. The ration then reads the temperature profile in force, else a stand-in
  the farm chose and the page names (the species' optimum, else the platform's default temperature for rations: the
  owner, 2026-12-01, farm/feeding/ration.py StandIn); never a silent one (the source fed the full ration at an
  unknown temperature without saying so, FP-02), and feed above a ration read at a stand-in still counts as growth.

The moment is now for the meal board and today, and the end of the day for a past day (farm/feeding/ration.py)."""
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from django.utils.translation import ngettext

from farm.models.site import zone_of
from farm.models.water_point import local_time
from farm.water import parameters, read
from farm.water.read import Series

TEMPERATURE = parameters.get(parameters.TEMPERATURE)
# The days the samples of a ration's range are read for at once; an older one is found by Series' `carry`.
READ_DAYS = timedelta(days=7)


@dataclass(frozen=True)
class Temperature:
    """A temperature for a unit at a moment: its value, when and where it was measured (the unit, or the system named
    by `point`; `sampling_point` the point itself, None for a system's own sensor), how old it was at that moment and
    whether it was still fresh."""
    value_c: Decimal
    measured_at: datetime
    point: object
    via: str
    age: timedelta
    fresh: bool
    sampling_point: object = None

    @property
    def when(self):
        """When it was measured, on its place's clock: 08.12.2026 09:30."""
        if self.sampling_point is not None:
            when = local_time(self.measured_at, self.sampling_point)
        else:
            when = self.measured_at.astimezone(zone_of(getattr(self.point, 'site', None)))
        return f'{when:%d.%m.%Y %H:%M}'

    @property
    def warning(self):
        """'' for a fresh temperature; else what the ration is based on and how old it is (owner amendment A11)."""
        if self.fresh:
            return ''
        days = int(self.age / timedelta(days=1))
        return ngettext('Based on the temperature from %(when)s (%(days)d day old)',
                        'Based on the temperature from %(when)s (%(days)d days old)', days) % {
            'when': self.when, 'days': days}


class TemperatureBook:
    """The temperatures of a set of units between two moments, read once (one query for all their points, one for the
    newest before them); `at(unit, moment)` is the lookup."""

    def __init__(self, units, since, until):
        # Where each unit's water is read (owner rule A9's tiers) at each moment: farm.water.read.tiers_over, the one
        # resolver, by the system the unit was in then (FAC-1: a ration of last week keeps the water it was read at).
        self.timelines = read.tiers_over(units, since, nested=True)
        everywhere = [tier for found in self.timelines.values() for tier in found.everywhere]
        points = {point.pk: point for tier in everywhere for point in tier.points}
        # A system without a loop point stands in through its own sensors, as on the water page (read._places).
        bare = {tier.owner.pk for tier in everywhere if not tier.points}
        self.series = Series(points.values(), TEMPERATURE.code, since - READ_DAYS, until, live=True, carry=True,
                             systems=list(bare))

    def prefetch(self, moments):
        """Reads the sensors at every moment of `moments` at once (Series.prefetch): the moments `at` will be asked."""
        self.series.prefetch(moments)

    def tiers(self, unit, moment):
        """[[(key, owner, via)]] at `moment`: the unit's own points, then the system it was in (its loop, or its own
        sensors without one), then each parent system's loop, nearest first: the tiers `choose` reads
        (farm.water.read.tiers_over)."""
        timeline = self.timelines.get(unit.pk)
        return [[(key, tier.owner, tier.via) for key in tier.keys] for tier in (timeline.at(moment) if timeline else ())]

    def at(self, unit, moment):
        """The Temperature the unit's ration reads at `moment`, or None when none was ever recorded there."""
        where, candidates = {}, []
        for tier in self.tiers(unit, moment):
            candidates.append([])
            for key, owner, via in tier:
                for found in self.series.candidates(key, moment, None):
                    where[id(found)] = (owner, via)
                    candidates[-1].append(found)
        found = read.choose(candidates, moment, lambda each: self.series.fresh(each, moment))
        if found is not None and not self.series.fresh(found, moment):
            # A11 (owner, 2026-11-08): with nothing fresh, the MOST RECENTLY entered temperature across every tier
            found = read.newest_shown([each for tier in candidates for each in tier], moment)
        if found is None:
            return None
        owner, via = where[id(found)]
        return Temperature(found.value, found.at, owner, via, moment - found.at, self.series.fresh(found, moment),
                           found.point)


def temperature_for(units, at):
    """{unit id: Temperature or None} of the units at the moment `at`."""
    book = TemperatureBook(units, at, at)
    return {unit.pk: book.at(unit, at) for unit in units}
