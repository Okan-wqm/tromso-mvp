"""The CO₂ of a water nobody measured it in (the science audit of 2027-01-01, finding 1: a unit at pH 6.85 and an alkalinity of
100 mg/L read "OK" while the calculator said 34.6 mg/L beside a limit of 15).

Where the place has a pH and an alkalinity and no fresh CO₂, it is worked out as the calculator does, from the same values
(calculation.taken) by the same core (deffeyes.analyse: its judged, safe-side figure), and judged by the fish's CO₂ limit. It is
kept apart from the measured values (read.PointWater.calculated), so no page shows it as one, and it is said as a WARNING at
most: whether it may be critical by itself, as the worked-out NH₃ is, is the platform owner's to set
(core.platform.calculated_co2_counts).

A fresh measured CO₂ stands before it until a pH or an alkalinity measured LATER gives a worse answer (the independent check of
2027-01-02, 5: 5 mg/L measured 70 hours ago hid the 34.6 of today's pH): then the calculated one is judged as well, by the same
setting, and says both figures with their times (`Reading.against`). One that is past a limit and no worse than the measured stays
unsaid. A CO₂ probe's fresh value is the water's now, so nothing counts as later than it: a pH probe's value of some seconds after
would else turn the status back and forth.

Its time is the newer of its pH's and its alkalinity's, so an alarm of it ends on a newer one of them, never on a temperature
alone; it is fresh as long as every value it was worked out from (`inputs_until`)."""
from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace

from . import calculation, deffeyes, messages, parameters, read
from .evaluate import ALERTS, RANK, Status

CO2, CO2_CALC = parameters.CO2, parameters.CO2_CALC
TURNS_ON = (parameters.PH, 'alkalinity_mg_l')       # without one of them there is nothing to say of its CO₂


def of(context, place, water, day, moment):
    """The Reading of a place's calculated CO₂ for the fish of `day`, judged, or None: a fresh measured one stands (`_stands`), it has
    no pH or no alkalinity, or it cannot be worked out and no limit would judge it. One that cannot, where a limit would, has no value
    and is `unworked`, its note saying why. `water`: the place's read.PointWater, or a sample's values (`of_sample`), judged."""
    measured = water.get(CO2)
    if measured is not None and (measured.value is None or not measured.fresh(moment)):
        measured = None
    turns_on = [water.get(code) for code in TURNS_ON]
    if any(each is None or each.value is None for each in turns_on):
        return None
    since = turns_on if measured is None else [] if measured.origin in read.LIVE else [each for each in turns_on if each.at > measured.at]
    if not since:
        return None
    exposures = context.exposures(place, day)
    found = calculation.offers(place, moment, place, water, {})
    got = calculation.taken(found, water, moment, lambda: context.assumed_salinity_at(place, day),
                            lambda source: read.origin_with(source, context.water_origin(place, day)))
    newest = max(turns_on, key=lambda each: each.at)
    reading = read.Reading(CO2_CALC, None, newest.sample, derived=True)
    if got.missing or got.impossible:
        if measured is not None:
            return None
        reading.unworked = bool(context.limits.rows_for(CO2, exposures))
        reading.note = str(got.impossible or messages.needs(got.missing))
        return reading if reading.unworked else None
    reading.inputs_until = {code: _until(got.inputs[code], water) for code in CO2_CALC.inputs}
    reading.exact = Decimal(deffeyes.analyse(**calculation.inputs_from(got.values)).co2_mg_l)
    reading.value = reading.exact.quantize(CO2_CALC.step)
    reading.provenance = messages.calculated_from([got.inputs[code] for code in CO2_CALC.inputs])
    judged, reading.limits = context.limits.assess(CO2, reading.exact, exposures)
    reading.uncovered = context.limits.uncovered(CO2, exposures)
    if measured is not None and judged in ALERTS:
        if _stands(measured, judged, reading.exact):
            return None
        reading.against = messages.co2_against(measured, since)
    reading.capped = judged == Status.CRITICAL and not context.calculated_co2_counts
    reading.judged = Status.WARNING if reading.capped else judged
    reading.status = reading.judged if reading.fresh(moment) else Status.STALE
    return reading


def _stands(measured, judged, value):
    """Whether a fresh measured CO₂ stands before a calculated one of newer values, past a limit as `judged` at `value`: this one is no
    worse. (One inside the limits is given all the same: nothing is said of it, and it ends its own alarm.)"""
    return (RANK[judged], -value) >= (RANK[measured.judged], -measured.judged_value)


def _until(item, water):
    """When an input stops being fresh: its reading's end, the conductivity's where the salinity is worked out from it, None for
    fresh water's 0 assumed."""
    if item.reading is not None:
        return item.reading.fresh_until
    return water.salinity_rule[1] if item.said else None


def of_sample(context, sample, readings, day):
    """A stored sample's calculated CO₂ (`of`), from its own values and the salinity the read's rule finds for it."""
    observation = read.observe(sample)
    rule = context.salinity_found(observation)
    readings = dict(readings)
    if parameters.SALINITY not in readings and rule[0] is not None and rule[2] == '':
        # (one from the conductivity is offered by the rule itself: calculation.offers)
        readings[parameters.SALINITY] = read.Reading(
            parameters.get(parameters.SALINITY), rule[0], replace(observation, measured={parameters.SALINITY: rule[0]}))
    return of(context, sample.point, SimpleNamespace(get=readings.get, salinity_rule=rule), day, sample.measured_at)
