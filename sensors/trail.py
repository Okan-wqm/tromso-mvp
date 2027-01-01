"""The trail of a unit's (or a system's) water on the Deffeyes diagram (owner amendment A4): where its point was hour by
hour over a range. Each hour takes, per input, by owner rule A9 (`farm.water.read.choose`, as the live view): the newest
fresh value of the owner's own places (the hour's mean of the sensors bound there, from the hour rollup, or a manual or
lab sample fresh at the hour's end), else of its system's, else (salinity only) the assumption for fresh water. An hour
without one of the four inputs is listed as
missing, never filled; an hour whose pH and alkalinity cannot go together (the pH's hydroxide alone is more alkalinity
than the water has: the core refuses such a water, chemistry.ImpossibleWaterError) is listed as impossible, never drawn;
an hour whose water the core refuses itself (a conductivity past the fresh path's range) is listed as unworkable with
the core's reason (deffeyes.unworkable, the gate a unit's chart asks; review R1: the whole trail raised). An hour's pH
from a channel on another scale than NBS is put on the NBS scale with the hour's temperature and salinity (the one
conversion, farm.water.read.ph_on_nbs; the water-chemistry audit of 2026-11-19, F1); where the water takes no such pH
the hour is unworkable with the reason. A pH channel's readings from before its scale changed are none.
The point is the diagram's: the dissolved inorganic carbon and the alkalinity
(farm/water/chemistry.py, the chart's own equilibria: formula 3, with the conductivity at 25 °C and the hardness of the
hour when there, IONS)."""
from dataclasses import dataclass, field
from datetime import timedelta

from farm.water import calculation, chemistry, deffeyes, messages, parameters, read as water_read, unshown

from . import read

HOUR = timedelta(hours=1)
INPUTS = (parameters.TEMPERATURE, parameters.PH, 'alkalinity_mg_l', parameters.SALINITY)
# Read when there, never required: the ions besides the alkalinity that give the water's ionic strength (formula 3).
IONS = ('conductivity_25_us_cm', 'hardness_mg_l', 'phosphate_p_mg_l')


@dataclass(frozen=True)
class TrailPoint:
    at: object                   # the hour's start
    temperature_c: float
    ph: float
    alkalinity_mg_l: float
    salinity_ppt: float
    dic: float                   # mmol/L
    alkalinity_meq: float        # meq/L


@dataclass
class Trail:
    owner: object
    start: object
    end: object
    points: list = field(default_factory=list)
    missing: list = field(default_factory=list)        # the hours without every input
    impossible: list = field(default_factory=list)     # the hours whose pH and alkalinity cannot go together
    # (hour, why) of the hours whose water the core refuses, or is not for the reader (sensors/withheld.py)
    unworkable: list = field(default_factory=list)


def hourly_means(owner, conditions, code, start, end):
    """{hour start: (mean, the hour's last reading's time, the channel's pH scale)} of the sensors bound by `conditions`
    (one tier's) for one quantity, from the hour tier, each hour by the charts' one rule (read.place_rows). A pH channel's
    scale is '' for NBS; its readings from before a change of scale are none (read.segments_for)."""
    rows, _beside = read.place_rows(read.segments_for(conditions, code, start, end), HOUR, read.tier_of(HOUR), read.zone_for(owner))
    return {begin: (total / n, last, segment.ph_scale) for begin, n, total, _low, _high, _first, last, segment, _every in rows}


@dataclass(frozen=True)
class Candidate:
    """A value of an hour for `water_read.choose`: when it was measured, the value and, for a sensor pH on another
    scale than NBS, that scale (the hour's mean is then put on the NBS scale with the hour's temperature and salinity)."""
    at: object
    value: float
    ph_scale: str = ''


def trail(owner, start, end):
    """The Trail of the owner's water from `start` (a whole hour) to `end`. Each input of an hour is picked by owner rule
    A9 through the live view's one function (`farm.water.read.choose`) at the hour's end, over the owner's tiers
    (`sensors.read.tiers`): the newest fresh value of its own places (an hour's sensor mean, at its last reading; a
    sample fresh then), else of its system's; else (salinity only) the fresh-water assumption; else the hour is missing.
    A stale sample never enters (PLAN A9.3)."""
    start = start.replace(minute=0, second=0, microsecond=0)
    hours = max(int((end - start) / HOUR), 1)
    end = start + hours * HOUR
    parts = read.tiers_during(owner, start, end)            # an hour reads the tiers of its own end (FAC-1)
    # Whether the system tier's salinity serves the unit: the read's one rule (farm.water.read.Context.salinity_serves;
    # review 5 of water-owner-keys, R5-1). Only a unit has a system tier.
    system_salinity = water_read.system_salinity_rule(owner, start)            # on each hour's day (R6-2)
    sensed_in = [[{code: hourly_means(owner, conditions, code, start, end) for code in (*INPUTS, *IONS)}
                  for conditions, _points in tiered] for _since, _until, tiered in parts]
    points = list({point.pk: point for _since, _until, tiered in parts for _conditions, found in tiered
                   for point in found}.values())
    series = {code: water_read.Series(points, code, start - water_read.WINDOW, end) for code in (*INPUTS, *IONS)}
    # what the units of the water say of it at the hour's end: the salinity assumed where none was measured, its origin,
    # and whether a pH on another scale is taken
    said_at = calculation.waters_of(owner, start)
    found = Trail(owner, start, end)
    hidden = unshown.times(owner, start, end)
    for index in range(hours):
        at = start + index * HOUR
        moment = at + HOUR
        if any(since <= at < until for since, until in hidden):
            found.unworkable.append((at, unshown.words()))
            continue
        part = next(index for index, (_since, until, _tiered) in enumerate(parts) if until is None or moment < until)
        tiered, sensed, said = parts[part][2], sensed_in[part], said_at(moment)
        values, scales, probe_conductivity = {}, {}, None
        for code in (*INPUTS, *IONS):
            candidates = []
            for rank, (_conditions, tier_points) in enumerate(tiered):
                tier = []
                if at in sensed[rank][code]:
                    mean, last, scale = sensed[rank][code][at]
                    tier.append(Candidate(last, float(mean), scale))
                for point in tier_points:
                    sample = series[code].latest(point.pk, moment, water_read.WINDOW)
                    if sample is not None and series[code].fresh(sample, moment):
                        tier.append(Candidate(sample.at, float(sample.value)))
                candidates.append(tier)
            if code == parameters.SALINITY and not system_salinity(moment):
                candidates[1:] = [[] for _tier in candidates[1:]]      # a system's salinity that does not serve it
            picked = water_read.choose(candidates, moment, lambda candidate: True)
            if picked is not None:
                values[code] = picked.value
                if picked.ph_scale:
                    scales[code] = picked.ph_scale
            elif code == parameters.SALINITY and said.assumed is not None:
                values[code] = float(said.assumed)
            if code == 'conductivity_25_us_cm':
                # the place's probe that hour (mean, last, scale), by owner rule A9: its own, else a serving system's,
                # as the read takes it (farm.water.read.Context.moment_probe; review 10, R10-5)
                probe_conductivity = water_read.by_a9(
                    sensed[0][code].get(at), sensed[1][code].get(at) if len(sensed) > 1 else None,
                    system_salinity(moment))
        # The read's one rule at the hour (farm.water.read.conductivity_rule; review 8, R8-4; review 9, R9-3): in a unit
        # taken as fresh water, its own probe's conductivity of that hour that proves salt gives the hour's salinity.
        by_rule = water_read.conductivity_rule(said.assumed is not None, probe_conductivity[0] if probe_conductivity else None)
        if by_rule is not None:
            if by_rule[0] is None:
                values.pop(parameters.SALINITY, None)
            else:
                values[parameters.SALINITY] = float(by_rule[0])
        if any(code not in values for code in INPUTS):
            found.missing.append(at)
            continue
        if parameters.PH in scales:
            # The hour's pH from a channel on another scale than NBS, put on it with the hour's temperature and salinity
            # (the one conversion, farm.water.read.ph_on_nbs); where it cannot be, the hour is not drawn and says why:
            # not sea water, or the core's own reason (the review of the audit, C5).
            converted = water_read.ph_on_nbs(values[parameters.PH], scales[parameters.PH],
                                             values[parameters.TEMPERATURE], values[parameters.SALINITY], said.scale)
            if converted.value is None:
                found.unworkable.append((at, str(messages.unevaluated_ph(converted.said(scales[parameters.PH])))))
                continue
            values[parameters.PH] = float(converted.value)
        water = (values[parameters.TEMPERATURE], values[parameters.SALINITY], values['alkalinity_mg_l'])
        ions = {**{code: values.get(code) for code in IONS}, 'water_origin': water_read.origin_with(by_rule[2] if by_rule is not None else '',
                                                                                                    said.origin)}
        try:
            equilibria = chemistry.water_equilibria(*water, **ions)
        except (ValueError, ArithmeticError):       # the core refuses the water: the gate's words for it
            found.unworkable.append((at, deffeyes.unworkable(*water, **ions)))
            continue
        alkalinity = values['alkalinity_mg_l'] / chemistry.MG_CACO3_PER_MEQ
        try:
            dic = equilibria.dic(alkalinity, values[parameters.PH])
        except chemistry.ImpossibleWaterError:      # the core's one rule, the one deffeyes.why_impossible asks
            found.impossible.append(at)
            continue
        found.points.append(TrailPoint(at, values[parameters.TEMPERATURE], values[parameters.PH],
                                       values['alkalinity_mg_l'], values[parameters.SALINITY], dic, alkalinity))
    return found
