"""The words of the water-chemistry core's codes (owner amendment B2: the core is language-free; the browser receives
finished words). One table: code -> the msgid the chart always used, so the EN, TR and NB catalogues carry over
unchanged. farm/tests/test_native_geometry.py checks that every code the core gives has its words here.

What an alarm says too is a sentence of parts (core.sentences.say), so the alarm keeps its parts and says it in its
reader's language: give `say` the figures themselves (a Decimal), never a text already written for one language."""
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal

from django.utils import timezone
from django.utils.formats import number_format
from django.utils.translation import gettext_lazy as _, ngettext

from core.dates import pass_of
from core.sentences import age, joined, say, small
from core.text import first_named, lower

from . import native, parameters
from .evaluate import Status

NOTES = {
    'co2.no_limit': _('CO₂: no limit given.'),
    # With a phosphate the judged CO₂ curve is drawn in the water's own DIC, which near an alkalinity of 0 falls before
    # it rises (chemcore/core/src/geometry.rs co2_curve_judged, bends_back; the independent review of 2026-11-16, R9).
    'co2.bends_back': _('CO₂: near an alkalinity of 0 the curve bends back. With the phosphate given the water’s own '
                        'DIC falls before it rises there (a pH under about 4.7, where the phosphate holds negative '
                        'alkalinity); no fish water is in that corner.'),
    'safe.no_band': _('Safe zone: not drawn without the alkalinity band.'),
    'safe.empty_band': _('Safe zone: not drawn, the alkalinity band is empty (its high end is not above its low end).'),
    'safe.no_tan': _('Safe zone: not drawn without the TAN.'),
    'safe.no_nh3_limit': _('Safe zone: not drawn without the NH₃ limit.'),
    'safe.no_co2_limit': _('Safe zone: not drawn without the CO₂ limit.'),
    'safe.no_h2s_limit': _('Safe zone: not drawn without the H₂S limit, a total sulfide being given.'),
    'safe.h2s_not_assessed': _('Safe zone: H₂S not assessed, no total sulfide given.'),
    'safe.no_safe_ph': _('Safe zone: no pH in the alkalinity band is inside every limit.'),
    'omega.out_of_range': _('Ω: needs the calcium and a salinity of 5 to 44 ‰, the range of Mucci (1983).'),
    'nh3.no_tan': _('NH₃: give the TAN.'),
    'nh3.no_limit': _('NH₃: no limit given.'),
    'nh3.not_reached': _('NH₃: the limit is not reached anywhere on this chart.'),
    'nh3.cannot_reach': _('NH₃: the TAN cannot give the limit at any pH (the limit is not below the TAN).'),
    'h2s.no_sulfide': _('H₂S: give the total sulfide.'),
    'h2s.no_limit': _('H₂S: no limit given.'),
    'h2s.not_reached': _('H₂S: the limit is not reached anywhere on this chart.'),
    'h2s.cannot_reach': _('H₂S: the total sulfide cannot give the limit at any pH.'),
}


def note(code):
    """The words of a note's code (lazy: said in the language active when shown). KeyError for an unknown code."""
    return NOTES[code]


DOSING_NOTES = {
    'dosing.cannot_reach': _('Dosing path: these two reagents cannot reach the target.'),
    'dosing.tick_one_or_two': _('Dosing path: tick one reagent to draw its line, or two to draw their path to the target.'),
}


def dosing_note(code):
    """The words of the dosing layer's note ('' when it has none). KeyError for an unknown code."""
    return '' if code is None else DOSING_NOTES[code]


# Why the core refuses a water, by the class of its refusal (chemcore/py/src/lib.rs, `err`): what does not go together,
# and what to look at. The core's own text is English and for its readers; these are the words a page says. Each class of
# a refusal has its own words (farm/tests/test_core_refusal.py lists them: a new one without words goes red there).
CORE_REFUSALS = {
    native.OutOfRangeError: _('ionic strength above 0.5, outside what the fresh-water formulas hold for: check the '
                              'conductivity and its unit (µS/cm), and give the salinity if it is sea water'),
    native.ImpossibleWaterError: _('no water has this pH with so little alkalinity: check the pH, the alkalinity and, '
                                   'where it is given, the phosphate'),
    native.SeawaterScaleError: _('a pH on the total, the seawater or the free scale is taken for sea water of 5 ‰ or '
                                 'more only: check the salinity, or give the pH on the NBS scale'),
    native.ChartTooLargeError: _('the values are too large for the chart: check the alkalinity, the pH and the target'),
    native.NonFiniteError: _('a value is missing or is no number: check what was entered'),
    ValueError: _('a value is outside what the formulas hold for: check the temperature, the salinity, the alkalinity '
                  'and the conductivity'),
    ArithmeticError: _('these values give no result together: check the temperature, the salinity, the pH and the '
                       'alkalinity'),
}


def why_refused(error):
    """Why the core refuses a water (the ValueError or arithmetic error a call of farm/water/native.py raised), in the
    words after "Cannot be worked out:" or "cannot be evaluated:": its class's, else those of the nearest class it is
    one of (CORE_REFUSALS). A sentence of parts: an alarm that repeats it says it in its reader's language too."""
    return say(next(CORE_REFUSALS[kind] for kind in type(error).__mro__ if kind in CORE_REFUSALS))


def refused(error):
    """A refusal of the core as the sentence a page says in the place of the value, the chart or the result. The one
    wording of it: a sample's NH₃ (read._ammonia) and the gate of every chart and calculation (deffeyes.unworkable)."""
    return _('Cannot be worked out: %(why)s.') % {'why': why_refused(error)}


# A judged NH₃ the core refuses to work out, judged on the safe-side basis alone (read.Context._ammonia_on_basis; the
# re-check of 2026-11-18, RC-3): the sentence beside the refusal, and the few visible words beside the number.
ON_BASIS = _('Judged on the safe-side basis alone, which needs no conductivity: the judged value is at least this; the '
             'best estimate is not known.')
BASIS_ONLY = _('at least: the safe-side basis')


# A fish's "critical above" of 0 for NH₃-N or CO₂ (parameters.BORDERS; WAT-5): why the chart has no border for it.
NO_BORDER_AT_0 = _('critical above 0: every water is above it, so no border can be drawn')

# Why nothing is judged for a person who reads the water of a trial and not its fish (read.Context.fish_withheld).
FISH_WITHHELD = _('The fish here are in confidential work that is not shared with you: nothing is judged for them.')

# Whose water the volume the calculator was given is (calculation.volume_of).
UNIT_VOLUME = _('the unit’s water volume, from its size and water depth')
UNIT_VOLUME_ON_A_LOOP = _('the unit’s own water volume, from its size and water depth: the water of its system is more')
SYSTEM_VOLUME = _('the total volume stated for the system')

# Why an oxygen value cannot be put in its other unit where the fish's limit is (read.Context._in_other_unit).
NO_TEMPERATURE_AT_ITS_TIME = _('no temperature is fresh at its time')


def basis_voided(code, value):
    """That the temperature or the salinity an oxygen was worked out with was voided since (read.Context.trace)."""
    if code == parameters.TEMPERATURE:
        said = _('The temperature it was worked out with (%(value)s °C) was voided: it is worked out again without it.')
    else:
        said = _('The salinity it was worked out with (%(value)s ‰) was voided: it is worked out again without it.')
    return said % {'value': rounded(value, 1)}


def salinity_not_assumed(days, salted=(), unsalted=(), unstated=()):
    """Why a value that needs a salinity is refused where none was measured and none is assumed (read.assumed_salinity):
    the words after "cannot be evaluated:", naming the units of its water salt was added to (review 2 of
    water-owner-keys, R2-7), so a person knows why a fresh-water unit takes no 0; for a salted unit of a loop whose
    salinity does not serve it, the units with none added that keep it off (review 5, R5-5); and the systems whose
    water flow is not stated, where stating it (flow-through) would keep the salt in its tank (review 6, N5)."""
    if salted and unsalted:
        said = say(_('no salinity was measured here in the %(days)d days before, and the loop’s salinity does not serve '
                     'it: salt was added to %(units)s in this water but not to %(others)s; measure the salinity here'),
                   days=days, units=', '.join(salted), others=', '.join(unsalted))
    elif salted:
        said = say(_('no salinity was measured here in the %(days)d days before, and none is assumed: salt was added to '
                     '%(units)s in this water; measure the salinity'), days=days, units=', '.join(salted))
    else:
        return say(_('no salinity was measured here in the %(days)d days before and none is assumed; measure the '
                     'salinity'), days=days)
    if unstated:
        said = say(_('%(said)s, or state the water flow of %(systems)s: salt counts as reaching every unit of a system '
                     'whose water flow is not stated'), said=said, systems=', '.join(unstated))
    return said


def judged_within(bounds, decimals, unit):
    """What a value worked out within bounds says (read.Context._oxygen_within, _ammonia_within): "Judged at every value
    it can have, from 3.15 to 4.31 mg/L." """
    step = Decimal(1).scaleb(-decimals)                       # rounded outwards: the range said holds the range
    if bounds[1] is None:                                     # at least, no high bound (on its basis somewhere)
        return say(_('Judged at every value it can have, %(low)s %(unit)s or more.'),
                   low=bounds[0].quantize(step, rounding=ROUND_FLOOR), unit=unit)
    low, high = (bound.quantize(step, rounding=rounding) for bound, rounding in zip(bounds, (ROUND_FLOOR, ROUND_CEILING)))
    return say(_('Judged at every value it can have, from %(low)s to %(high)s %(unit)s.'), low=low, high=high, unit=unit)


# The few visible words beside an NH₃ judged on its bounds because its salinity is not known (read._ammonia_within).
WITHIN_SALINITY = _('at least: no salinity measured')


NAMED = 5          # the points a round names, and how many more there are


def oxygen_without_salinity(samples):
    """What is said of the samples just recorded whose oxygen has no salinity to be worked out in its other unit with (the sea, salt added:
    the veterinarian's finding 16): kept as measured, what is then not known, and what to do. Never a hint of fresh water's 0, as a typed
    value is stored as a measurement. '' where there is none."""
    places = {}
    for sample in samples:
        kept = [code for code in parameters.SAME_QUANTITY if getattr(sample, code) is not None]
        if len(kept) == 1 and sample.salinity_ppt is None and sample.oxygen_basis_salinity_ppt is None:
            places.setdefault(parameters.SAME_QUANTITY[kept[0]], []).append(str(sample.point))
    return ' '.join(str(_('%(value)s is not known at %(points)s: there is no salinity to work it out with. Enter a measured salinity: it is '
                          'used from its own time on.')
                        % {'value': parameters.get(code).short, 'points': first_named(points[:NAMED], len(points))})
                    for code, points in places.items())


# What a fresh-water unit's value worked out with the salinity its own conductivity proves says (read.CONDUCTIVITY_SAYS_SALT;
# review 6 of water-owner-keys, R6-1): the fresh water's 0 is not assumed, and the unit's water origin is to be set.
CONDUCTIVITY_SAYS_SALT = _('The conductivity says salt in this unit marked fresh water: a bath is a treatment and is '
                           'not counted; if salt is added continuously, set the unit’s water origin.')

# The alarm of a unit marked fresh water whose own conductivity keeps proving salt (alarms/sources.py
# `_salted_subjects`; the owner's decision of 2026-12-02, review 10 of water-salinity-followups, R10-2): never a value.
LOOKS_SALTED = _('This unit looks continuously salted; if salt is added continuously, set its water origin (a bath is a '
                 'treatment and is not counted); a salt-free conductivity measured here ends this warning.')

# What a value worked out with a measured salinity says where the place's own conductivity disagrees with it (read
# Context.disagrees; review 8 of water-salinity-followups, R8-2): a data-quality note, never a change of value.
SALINITY_CONDUCTIVITY_DISAGREE = _('The salinity and the conductivity measured here disagree: check both.')


# What a value whose salinity is not known says where the conductivity measured with it lies beyond PSS-78's range
# (42 ‰: read.BEYOND_PSS78; review 7 of water-owner-keys, N4).
CONDUCTIVITY_BEYOND_PSS78 = _('the conductivity measured here is beyond the range of PSS-78 (more than 42 ‰), so no '
                              'salinity is worked out from it; measure the salinity')


def conductivity_maybe_uncompensated(ratio):
    """A conductivity probe's value beside a typed one (read._say_if_uncompensated; review 7, R7-5): a data-quality note."""
    return _('The probe’s conductivity is %(ratio)s× the one typed at this point, as an uncompensated one would be at '
             'this temperature: check that the probe sends its value compensated to 25 °C.') % {
        'ratio': rounded(ratio, 2)}


def typed_conductivity_maybe_uncompensated(ratio):
    """A typed conductivity beside a probe's (read._say_if_uncompensated; review 8, R8-3): a data-quality note."""
    return _('The conductivity typed at this point is %(ratio)s× the probe’s, as an uncompensated one would be at this '
             'temperature: check that the typed value is compensated to 25 °C.') % {'ratio': rounded(ratio, 2)}


def salinity_from_conductivity(salinity):
    """What a value worked out with a salinity from the conductivity says (read.Context._from_conductivity, PSS-78;
    review 5 of water-owner-keys, R5-4)."""
    return _('The salinity, %(salinity)s ‰, is worked out from the conductivity (PSS-78).') % {
        'salinity': rounded(salinity, 1)}


# The input a value within bounds would need to be known exactly (read.Reading.bounds_for).
MEASURE_WORDS = {'salinity_ppt': _('measure the salinity'), 'temperature_c': _('measure the temperature')}


def may_be_worse(judged, worse, inputs):
    """What a value judged within bounds at least `judged` and `worse` at some value it can have says, beside it and in
    its alarm (read.Context.judge; review 5 of water-owner-keys, R5-6): "at least warning, may be critical: measure the
    salinity"."""
    from .evaluate import Status
    return say(_('at least %(judged)s, may be %(worse)s: %(measure)s'), judged=small(Status(judged).label),
               worse=small(Status(worse).label),
               measure=joined('; ', [MEASURE_WORDS[code] for code in inputs if code in MEASURE_WORDS]
                              or [MEASURE_WORDS['salinity_ppt']]))


def limit_unchecked(code, why):
    """Why an oxygen value judged by a row of its own unit cannot be evaluated for a row of its other unit it cannot be
    put in exactly (read.Reading.refusal; review 4 of water-owner-keys, R4-4): the words after "cannot be evaluated:"."""
    return say(_('its limit in %(limit)s cannot be checked: %(why)s'), limit=parameters.get(code).label, why=why)


def limit_in_other_unit(code, why):
    """Why an oxygen value the fish's limit is set in the other unit only for cannot be evaluated (read.Context.judge;
    coordinator 2026-11-29: never "no limit", which is silent): the reason after "cannot be evaluated:"."""
    return say(_('the fish’s limit is set in %(limit)s only, and this value cannot be put in it: %(why)s'),
               limit=parameters.get(code).label, why=why)


# Why a value of a point is not judged (read.PointWater.not_judged).
NO_LIMIT, OLD, UNWORKED = 'no_limit', 'old', 'unworked'


def point_said(status, old, not_judged, borrowed=False):
    """A point's status in words (read.PointWater.said): `old`: its critical or warning comes only from old values;
    `not_judged`: how many of its values are not judged, said where the rest is OK; `borrowed`: eggs or alevins are judged by the limits of
    the grown fish, which an OK says too."""
    if old:
        return _('%(status)s, no recent data') % {'status': Status(status).label}
    if status == Status.PARTLY:
        return ngettext('OK, %(count)d value not judged', 'OK, %(count)d values not judged', not_judged) % {
            'count': not_judged}
    if status == Status.OK and borrowed:
        return _('OK, by the limits of grown fish')
    return str(Status(status).label)


def borrowed(readings, stages):
    """What a page says of eggs or alevins that the species' own limits judge (read.PointWater.why_borrowed): the values and the stages
    (evaluate.EGGS_ALEVINS) that have no limit of their own."""
    from farm.models.water import FishStage         # (which reads this package's parameters)
    return _('Eggs or alevins in the unit: %(values)s judged by the limits of grown fish. No limit is set for: %(stages)s. '
             'They need limits of their own: ask your vet.') % {
        'values': ', '.join(str(reading.parameter.label) for reading in readings),
        'stages': ', '.join(str(FishStage(stage).label) for stage in stages)}


def not_judged(reading, why, moment=None):
    """One value that is not judged, with its reason (read.PointWater.why_not_judged); `moment`: what the water was read at."""
    label = reading.parameter.label
    if why == NO_LIMIT:
        return str(_('%(label)s: no limit for these fish') % {'label': label})
    if why == OLD:
        return str(say(_('%(label)s: old, %(age)s'), label=label, age=age(reading.at, moment or timezone.now())))
    said = _('%(label)s: cannot be worked out') % {'label': label}
    return f'{said}. {reading.note}' if reading.note else str(said)


def needs(labels):
    """Why the CO₂ cannot be worked out: what was not measured (worked_co2.of)."""
    return _('Needs the %(values)s.') % {'values': ', '.join(str(label) for label in labels)}


def calculated_from(inputs):
    """'pH 6.85, Alkalinity (mg/L) 100, Temp. (°C) 12.0, Salinity (‰) 0.0 (assumed)': what a CO₂ is worked out from
    (calculation.ChartInput), an old value named as one."""
    from .parameters import get
    said = []
    for item in inputs:
        text = f'{get(item.field).short} {rounded(item.value, get(item.field).decimals)}'
        said.append(_('%(value)s (assumed)') % {'value': text} if item.assumed
                    else _('%(value)s (old)') % {'value': text} if item.old else text)
    return ', '.join(str(each) for each in said)


# Which limit a calculated CO₂ is past (read.crossed gives the bound's name).
CALCULATED = {'critical_high': _('Calculated CO₂ %(value)s mg/L, above the critical limit %(bound)s.'),
              'warning_high': _('Calculated CO₂ %(value)s mg/L, above the warning limit %(bound)s.'),
              'warning_low': _('Calculated CO₂ %(value)s mg/L, below the warning limit %(bound)s.'),
              'critical_low': _('Calculated CO₂ %(value)s mg/L, below the critical limit %(bound)s.')}


def calculated_past(reading):
    """'Calculated CO₂ 34.6 mg/L, above the critical limit 15.0.'"""
    from .read import crossed, said_value
    _source, name, bound = crossed(reading)
    return str(CALCULATED[name] % {'value': said_value(reading), 'bound': rounded(bound, reading.parameter.decimals)})


def co2_against(measured, since):
    """'CO₂ was measured at 5.0 mg/L on 30.12.2026 10:12, but what was measured since does not fit that: pH 6.85 (02.01.2027 08:12).' of a
    fresh measured CO₂ and the newer values (Readings) that a worse one is worked out from (worked_co2.of)."""
    from farm.models.water_point import local_time

    from .read import said_value

    def when(reading):
        return local_time(reading.at, reading.point).strftime('%d.%m.%Y %H:%M')
    return str(_('CO₂ was measured at %(value)s mg/L on %(time)s, but what was measured since does not fit that: %(since)s.') % {
        'value': said_value(measured), 'time': when(measured),
        'since': ', '.join(f'{each.parameter.short} {said_value(each)} ({when(each)})' for each in since)})


def calculated(reading):
    """What a page says of a calculated CO₂ past a limit (read.PointWater.why_calculated): the figure, the limit, that nobody
    measured it, or what was measured before the values it is worked out from (`Reading.against`), those values and what to do."""
    return ' '.join(str(each) for each in (
        calculated_past(reading),
        *((reading.against, _('The calculated one is worked out from %(inputs)s. Measure the CO₂ again.') % {'inputs': reading.provenance})
          if reading.against else
          (_('No CO₂ is measured here: it is worked out from %(inputs)s. Measure it.') % {'inputs': reading.provenance},))))


def not_judged_of(waters):
    """'Water values no limit says anything of now: NO₂-N (mg/L), TGP (%).' of several points (read.PointWater), '' where none has any."""
    found = list(dict.fromkeys(str(reading.parameter.short) for water in waters for reading, _why in water.not_judged))
    return _('Water values no limit says anything of now: %(values)s.') % {'values': ', '.join(found)} if found else ''


def borrowed_of(waters):
    """'Eggs or alevins judged by the limits of grown fish: Temp. (°C). They need limits of their own: ask your vet.' of several points
    (read.PointWater.borrowed), '' where none has any."""
    found = list(dict.fromkeys(str(reading.parameter.short) for water in waters for reading in water.borrowed))
    return _('Eggs or alevins judged by the limits of grown fish: %(values)s. They need limits of their own: ask your vet.') % {
        'values': ', '.join(found)} if found else ''


def unevaluated(reading):
    """What a page and an alarm say of a value the limits would judge that the core refused to work out
    (read.Reading.refused, its reason): the one wording of it (the verification of 2026-11-18, V-A)."""
    return say(_('%(label)s cannot be evaluated: %(why)s.'), label=reading.parameter.label, why=reading.refusal)


# The scales a pH may be measured on besides NBS, as a sentence says them (the core's codes, chemcore/core/src/scale.rs).
PH_SCALES = {
    'total': _('total scale'),
    'sws': _('seawater scale (SWS)'),
    'free': _('free scale'),
}
PH_NOT_SEA = _('A pH on this scale is taken for sea water of 5 ‰ or more only (not fresh water with salt added): give '
               'the pH a meter calibrated with NBS/NIST buffers reads.')
PH_NEEDED = _('Needed with a pH on another scale than NBS: the conversion takes the temperature and the salinity of the '
              'same sample.')
# The calculator: another scale chosen on the unchanged pH a unit or a loop gave it (farm/forms/water.py
# CalculatorForm.unchanged_loaded; the independent review of 2026-11-16, R2).
PH_LOADED = _('pH %(ph)s is the value loaded from %(point)s: it is on the NBS scale already (a stored pH always is) and '
              'is not converted again. Leave the scale at NBS, or type the pH as it was measured with its scale.')


def ph_measured_words(value, scale):
    """'measured 7.95 on the total scale': a pH measured on another scale than NBS, as the few visible words beside the
    NBS number (a typed sample's, `ph_measured_short`, and a sensor's)."""
    return _('measured %(value)s on the %(scale)s') % {'value': rounded(value, 2), 'scale': PH_SCALES[scale]}


def ph_measured_short(sample):
    """What a sample's pH was measured as, when on another scale than NBS, as the few visible words beside the NBS
    number ('' for an NBS pH); `ph_measured` is the whole sentence."""
    if not sample.ph_scale:
        return ''
    return ph_measured_words(sample.ph_as_measured, sample.ph_scale)


# A sensor's pH on another scale than NBS (owner decision 1 of 2026-11-17; the water-chemistry audit of 2026-11-19, F1;
# farm/water/read.py Context.sensor_ph): put on the NBS scale where the water is read, or why not, in the words a page
# says after "pH (NBS scale) cannot be evaluated:" (`unevaluated`).
PH_SENSOR_REFUSED = {
    'unconverted': _('a pH on the %(scale)s is not put on the NBS scale here'),
    'temperature': _('a pH on the %(scale)s is put on the NBS scale with a temperature of its moment, a sensor’s or a '
                     'sample’s, and none is fresh then'),
    'salinity': _('a pH on the %(scale)s is put on the NBS scale with the salinity of the same moment, and none was '
                  'measured here in the days before'),
    'not_sea': _('a pH on the %(scale)s is taken for sea water of 5 ‰ or more only (not fresh water with salt added); '
                 'set the channel’s pH scale to NBS if the probe is calibrated with NBS/NIST buffers'),
    # The core refused the water itself (read.OnNbs; the review of the water-chemistry audit, C5): its reason.
    'core': _('a pH on the %(scale)s is put on the NBS scale by the chemistry core, which cannot work this water out: '
              '%(why)s'),
}


def ph_sensor_refused(why, scale, error=None):
    """Why a sensor's pH on `scale` was not put on the NBS scale (PH_SENSOR_REFUSED's key `why`; `error`, the core's
    refusal of the water where that is why: 'core')."""
    return say(PH_SENSOR_REFUSED[why], scale=PH_SCALES[scale], **({} if error is None else {'why': why_refused(error)}))


def ph_scale_changed(moment):
    """Why a sensor's pH measured before its channel's pH scale was changed (at `moment`, on the site's clock) is used
    nowhere: the scale it was measured on is not known any more."""
    return say(_('measured before the channel’s pH scale was changed (%(time)s): the scale it was measured on is not '
                 'known'), time=moment.strftime('%d.%m.%Y %H:%M'))


def unevaluated_ph(why):
    """Why a moment of a replay has no diagram: its sensor pH could not be put on the NBS scale."""
    return _('No diagram: the sensor’s pH cannot be put on the NBS scale (%(why)s).') % {'why': why}


def ph_not_converted(why):
    """The note of a sensor's pH that was not put on the NBS scale (`why`: ph_sensor_refused or ph_scale_changed)."""
    return _('Not shown: %(why)s.') % {'why': why}


def nh3_ph_not_converted(why):
    """The note of an NH₃ not worked out because the sensor's pH could not be put on the NBS scale."""
    return _('Not worked out: the sensor’s pH cannot be used (%(why)s).') % {'why': why}


def ph_sensor_converted(ph):
    """What a sensor's pH put on the NBS scale says beside it (read.SensorPh, converted), and where its temperature came
    from when not a fresh sensor's (`temperature_from`: a sample's, as the oxygen's basis says it)."""
    said = _('Measured %(value)s on the %(scale)s by the sensor; put on the NBS scale by formula %(formula)d with '
             '%(temperature)s °C and %(salinity)s ‰ of the same moment.') % {
        'value': rounded(ph.as_measured, 2), 'scale': PH_SCALES[ph.scale], 'formula': ph.formula,
        'temperature': rounded(ph.temperature, 1), 'salinity': rounded(ph.salinity, 1)}
    if not ph.temperature_from:
        return said
    source = _('The temperature is %(source)s.') % {'source': ph.temperature_from}
    return f'{said} {source}'


def ph_stored(sample):
    """A converted pH where its stored value is given on (the calculator's values from a unit): "measured 7.95 on the
    total scale, stored as 8.08 NBS"; '' for an NBS pH."""
    if not sample.ph_scale:
        return ''
    return _('%(measured)s, stored as %(nbs)s NBS') % {'measured': ph_measured_short(sample),
                                                       'nbs': number_format(sample.ph, 2)}


# The calculator: another unit chosen on the unchanged phosphate a unit or a loop gave it (as PH_LOADED).
PHOSPHATE_LOADED = _('Phosphate %(value)s is the value loaded from %(point)s: it is as P already (a stored phosphate '
                     'always is) and is not converted again. Leave the unit at P, or type the phosphate as it was '
                     'reported with its unit.')
# The calculator: another scale or unit on a value that a unit or a loop may have given, where the address does not
# carry what was loaded (an old or hand-made link) and the unit offers another value now: it is not taken for typed
# (CalculatorForm.loaded_unsaid; the verification of 2026-11-18, V-B).
LOADED_UNSAID = _('%(value)s may be the value stored for %(point)s, already converted: this address does not say it '
                  'was typed. Leave the scale or the unit as loaded, or choose %(point)s again under “Values from” and '
                  'type the value as it was measured.')


def rounded(value, decimals):
    """A number as the language writes it, ROUNDED to `decimals` (number_format alone cuts the further digits off, a float's
    too: 5.0062 would read 5.00, 15.3499 15.34, and 0.11648 0.1164 beside a table's 0.1165). Never for degree-days, whose
    sum is cut on purpose: 55.96 is not yet a withdrawal of 56 (degree_days.py)."""
    return number_format(Decimal(value).quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP), decimals)


def phosphate_range(as_p):
    """Why a phosphate is refused once it is put on P: the range is the phosphorus's whatever unit it was typed in."""
    parameter = parameters.get(parameters.PHOSPHATE)
    return _('As P this is %(value)s mg/L: a phosphate is between %(low)s and %(high)s mg/L as P (up to %(most)s as '
             'PO₄). Check the value and its unit.') % {
        'value': rounded(as_p, 2), 'low': parameter.low, 'high': parameter.high,
        'most': rounded(parameters.PO4_HIGH, 2)}


def phosphate_measured_short(sample):
    """What a sample's phosphate was entered as, when not as P, as the few visible words beside the stored P ('' for a
    phosphate entered as P); `phosphate_measured` is the whole sentence."""
    if not sample.phosphate_unit:
        return ''
    return _('entered as %(value)s mg/L PO₄') % {'value': number_format(sample.phosphate_as_measured, 2)}


def phosphate_measured(sample):
    """What a sample's phosphate was entered as, when not as P, in words ('' for a phosphate entered as P): said beside
    the P wherever it is shown (a reading's provenance)."""
    if not sample.phosphate_unit:
        return ''
    return _('Entered as %(value)s mg/L as PO₄; stored as phosphorus (PO₄-P), divided by %(factor)s (the molar masses '
             'of PO₄ and P).') % {'value': number_format(sample.phosphate_as_measured, 2),
                                  'factor': rounded(parameters.PO4_PER_P, 3)}


def phosphate_used(equilibria):
    """The sentence beside every recipe and simulator step worked out with a phosphate: which phosphate, as P and as
    PO₄ (the two numbers a kit may show: a reader sees at once whether the right one went in), and that a wrong one
    changes the dose; '' for a water without one (the independent review of 2026-11-16, R3)."""
    if not equilibria.phosphate > 0:
        return ''
    as_p = Decimal(repr(equilibria.phosphate * 1000 * native.MG_P_PER_MMOL))
    return _('Worked out with phosphate %(p)s mg/L as P (%(po4)s as PO₄): a wrong phosphate changes this dose.') % {
        'p': rounded(as_p, 2), 'po4': rounded(parameters.phosphate_as_po4(as_p), 2)}


def ph_measured(sample):
    """What a sample's pH was measured as, when on another scale than NBS, in words ('' for an NBS pH): said beside the
    NBS pH wherever it is shown (a reading's provenance)."""
    if not sample.ph_scale:
        return ''
    return _('Measured %(value)s on the %(scale)s; put on the NBS scale by formula %(formula)d with the sample’s '
             '%(temperature)s °C and %(salinity)s ‰.') % {
        'value': number_format(sample.ph_as_measured, 2), 'scale': PH_SCALES[sample.ph_scale],
        'formula': sample.ph_converted_formula, 'temperature': number_format(sample.temperature_c, 1),
        'salinity': number_format(sample.salinity_ppt, 1)}


# Where a water's ionic strength came from (the core's codes, chemcore/core/src/chemistry.rs Source).
STRENGTH_SOURCES = {
    'conductivity': _('from the conductivity at 25 °C'),
    'hardness': _('at least that of the hardness and the alkalinity'),
    'salinity': _('from the salinity'),
    'alkalinity': _('at least that of the alkalinity'),
    'seawater': _('of sea water of this salinity'),
    'none': _('none measured, taken as 0 (the safe side)'),
}


# The plausibility warnings of a water's inputs (cross review F5; chemcore/core/src/fresh.rs plausibility): said beside
# the value, never a refusal. 'nh3_past_guard' is the K_NH4 panel's (2026-11-10, row 3), its words formula 4's: the
# numbers are the core's NH3_GUARD_MAX_TEMP_C and NH3_GUARD_MAX_SALINITY, the range formula 4 was checked over (its
# margin holds past it: chemcore/core/tests/formula4.rs), which farm/tests/test_plausibility.py holds them to.
WARNINGS = {
    'conductivity_salinity': _('Check the conductivity and the salinity: they disagree beyond what any water from NaCl '
                               'brine to a hard fresh water allows (one of them mistyped, uncompensated, or from '
                               'another point?).'),
    'conductivity_above_ions': _('Check the conductivity: it gives over 30 times the ions the hardness and the '
                                 'alkalinity account for (salt added, or mS/cm typed as µS/cm?).'),
    'conductivity_below_ions': _('Check the conductivity: it gives fewer ions than the hardness and the alkalinity need '
                                 '(not compensated to 25 °C, or in the wrong unit?); theirs is used.'),
    'seawater_conductivity': _('Check the salinity: the conductivity is that of sea water of 5 ‰ or more (PSS-78) on '
                               'a water without a salinity; give the salinity, or the unit’s water origin.'),
    'nh3_past_guard': _('NH₃ and CO₂: above 30 °C or a salinity of 35 ‰ the water is outside the range the formula '
                        'was checked over (0 to 30 °C, up to 35 ‰): the judged values keep their margin over the best '
                        'estimate, but the best estimate itself was not checked there. Keep a margin to the limit.'),
    # The water-chemistry audit of 2026-11-19, F10 (chemcore/core/src/fresh.rs FITTED_FROM_TEMP_C).
    'below_fitted_temp': _('Below 0 °C: the chemistry’s constants are fitted from 0 °C or above, so these values are '
                           'extrapolated. The judged NH₃ and CO₂ stay on the safe side there (they read high, not low).'),
}


def provenance(equilibria):
    """What a value worked out from a water's equilibria was worked out by, in words: the formula version, the ionic
    strength and where it came from, and the share of the seawater constants (1 to 5 ‰). Every worked-out value shown
    says it (chemcore/findings/I2-comparison.md); KeyError for an unknown source code."""
    said = _('Formula %(formula)d: ionic strength %(strength)s, %(source)s') % {
        'formula': equilibria.formula, 'strength': rounded(equilibria.ionic_strength, 4),
        'source': STRENGTH_SOURCES[equilibria.strength_source]}
    if 0 < equilibria.sea_weight < 1:
        said = _('%(said)s; %(share)d %% seawater constants') % {'said': said, 'share': round(100 * equilibria.sea_weight)}
        if equilibria.water_origin == '':
            # Cross review F3: the band takes sea water's ions; a fresh water salted with NaCl would read low CO2.
            said = _('%(said)s (assumes sea water’s ion composition; salt-added fresh water may read low CO₂: say the '
                     'unit’s water origin)') % {'said': said}
    if equilibria.phosphate > 0:
        said = _('%(said)s; phosphate %(phosphate)s mg/L as P counted in the alkalinity') % {
            'said': said, 'phosphate': rounded(equilibria.phosphate * 1000 * native.MG_P_PER_MMOL, 2)}
    if equilibria.water_origin == 'salt_added':
        said = (_('%(said)s; salt-added fresh water, its ions taken as NaCl') if equilibria.sea_weight == 0
                else _('%(said)s; salt-added fresh water past the Davies range, worked out as sea water')) % {'said': said}
    return ' '.join([f'{said}.', *(str(WARNINGS[code]) for code in equilibria.warnings)])


# What judged a water's NH3 or CO2 against its limits (chemcore/core/src/chemistry.rs Basis): formula 4's Rule S (the
# water-chemistry audit of 2026-11-19 and the owner's decision; chemcore/core/src/formula4.rs): the safe side, the larger
# of it and the best estimate. Up to 1 ‰ the ideal water as formula 3 had it; from 5 ‰ the best estimate at the pH + 0.03
# (NH3) or − 0.03 (CO2), native.PH_UNCERTAINTY (farm/tests/test_formula_v4.py holds the words to it); blended between.
# The CO₂'s margin over the best estimate is 10^0.03 − 1 (7.152 %) only while the alkalinity is all bicarbonate: the
# lower pH also takes borate and hydroxide out of the alkalinity, so the carbonate's share grows. As the core works it
# out from 5 ‰ over everything the program accepts (T −3 to 40 °C, S 5 to 50 ‰, pH 2 to 12, alkalinity 0 to 1000 mg/L:
# a sweep of 1.3 million waters, none of them on the best estimate): never below +7.1535 %, falling with the alkalinity
# at every temperature, salinity and pH, and with no ceiling worth naming (+11 % at pH 8.2 and +19 % at pH 9 with 50
# mg/L, +171 000 % beside the alkalinity floor), so the words give the floor and the direction and name no maximum
# (farm/tests/test_formula_v4.py WordsTests runs the sweep, coarser, and holds the words to it).
# The NH₃'s 10^0.03 is the ratio [NH₃]/[NH₄⁺] = r, not the NH₃-N: the share is r / (1 + r), so the judged NH₃-N is
# (10^0.03 − 1) / (1 + 10^0.03 r) above the best estimate's (chemistry.rs nh3_share_corrected: K / (K + [H⁺]) at the pH +
# 0.03). That is below +7.152 % wherever any of the TAN is NH₃ and falls as r grows with the pH, so the words say "up to
# about 7 %, less the higher the pH" (a sweep of 241 595 waters, S 5 to 50, T −3 to 40 °C, pH 2 to 12: +7.1519 % at
# pH 2, +0.013 % at pH 12, never rising with the pH, none off the best estimate's basis, the program within 3e-15 of
# the closed form); the same for a pH put on the NBS scale (JUDGED_ON_NBS), which only moves the pH it starts from.
JUDGED = {
    ('nh3', 'limits'): _('NH₃ judged on the safe side (to 1 ‰ the ideal water, every activity 1, as Emerson et al. 1975; '
                         'from 5 ‰ the best estimate at the pH + 0.03, the uncertainty of a pH reading (US EPA 1989), '
                         'up to about 7 %% above it, less the higher the pH; blended between; salt-added water: the ideal '
                         'throughout), the larger of it and the best estimate; best estimate %(value)s mg/L.'),
    ('nh3', 'corrected'): _('NH₃ judged on its best estimate, the larger here.'),
    ('co2', 'limits'): _('CO₂ judged on the safe side (to 1 ‰ the ideal water, every activity 1, as Standard Methods '
                         '4500-CO₂ D; from 5 ‰ the best estimate at the pH − 0.03, the uncertainty of a pH reading (US EPA '
                         '1989), at least 7 %% above it and more the lower the alkalinity; blended between; salt-added '
                         'water: the ideal throughout), the larger of it and the best estimate; best estimate %(value)s '
                         'mg/L.'),
    ('co2', 'corrected'): _('CO₂ judged on its best estimate, the larger here.'),
}
JUDGED_DECIMALS = {'nh3': 4, 'co2': 2}
# With a phosphate given (chemcore/core/src/chemistry.rs Equilibria::co2_judged): the judged CO₂ is the water's without
# it, the water's own with it is said beside it.
JUDGED_WITHOUT_PHOSPHATE = _('CO₂ judged without the phosphate: the larger of the safe side and the best estimate, '
                             'neither counting the phosphate’s alkalinity (Standard Methods '
                             '4500-CO₂ D takes all the alkalinity as carbonate’s), so it is never below what it was '
                             'before the phosphate was given. With the phosphate counted, the water’s own CO₂ is '
                             '%(value)s mg/L.')


# What the best estimate of an NH₃ with seawater constants rests on (formula 4; chemcore/core/src/formula4.rs): the NBS
# pH taken by Millero's (1986) measured step and the ammonium constant of Clegg & Whitfield (1995). Formula 3's own
# conversion read up to 16 % below the references in cold sea water (the audit of 2026-11-19, F6); formula 4 replaced it.
BEST_SEA = _('In salt water the best estimate takes the NBS pH by Millero’s (1986) measured step and the ammonium '
             'constant of Clegg & Whitfield (1995).')
# An NH₃ worked out from a pH measured on the total, seawater or free scale (the audit of 2026-11-19, F11; a typed
# sample's or a sensor's): put on the NBS scale by the same step and judged as every salt-water NH₃ is (`JUDGED`).
JUDGED_ON_NBS = _('The pH was measured on the %(scale)s and put on the NBS scale by Millero’s (1986) step: the NH₃ is '
                  'judged at that pH + 0.03, the uncertainty of a pH reading, up to about 7 %% above its best estimate, '
                  'less the higher the pH.')


def judged(kind, basis, corrected, equilibria):
    """Which value judged a water's NH3 ('nh3') or CO2 ('co2'), with the best estimate beside it, in words; '' for formula
    1 (its own value is the limits' basis), for the ideal water (an ionic strength of 0 in fresh water: the two are one,
    within 0.5 %) or without a value. An NH₃ of a water with seawater constants says what its best estimate rests on
    (`BEST_SEA`). KeyError for an unknown kind or basis."""
    if kind == 'co2' and equilibria.formula != 1 and equilibria.phosphate > 0 and corrected is not None:
        return str(JUDGED_WITHOUT_PHOSPHATE % {'value': rounded(corrected, JUDGED_DECIMALS[kind])})
    words = JUDGED[kind, basis]
    ideal = equilibria.ionic_strength == 0 and equilibria.sea_weight == 0
    if equilibria.formula == 1 or ideal or corrected is None:
        return ''
    said = str(words % {'value': rounded(corrected, JUDGED_DECIMALS[kind])} if basis == 'limits' else words)
    if kind == 'nh3' and equilibria.sea_weight > 0:
        said = f'{said} {BEST_SEA}'
    return said


def judged_on_nbs(scale):
    """What an NH₃ worked out from a pH measured on another scale than NBS says beside it (`JUDGED_ON_NBS`)."""
    return str(JUDGED_ON_NBS % {'scale': PH_SCALES[scale]})


def ionic_strength_unit(equilibria):
    """The unit of a water's ionic strength as a page says it (the audit of 2026-11-19, F8): per kg of water where it
    is the salinity's (DOE 1994, molal: sea water, and a fresh water given only its salinity), per litre where it is
    the fresh path's estimate from the conductivity, the hardness or the alkalinity (taken as per kg)."""
    return 'mol/kg H₂O' if equilibria.strength_source in ('salinity', 'seawater') else 'mol/L'


def last_own(reading):
    """What the page, the card and the alarm say of a unit's own last value that keeps its status while a value of its
    system stands in (read.last_own; decision of 2026-11-19 on the verification's F3-9): "last own value 0.8924
    critical on 02.11.2026 10:00, no recent data: measure this unit". A worked-out value judged unrounded is said as the
    card's reason says it (read.said_value): "last own value 59.99 critical", never 60.0 beside "critical below 60.0"."""
    from ..models.water_point import local_time
    from .evaluate import Status
    from .read import said_figure
    return say(_('last own value %(value)s %(status)s on %(time)s, no recent data: measure this unit'),
               value=said_figure(reading), status=small(Status(reading.judged).label),
               time=local_time(reading.at, reading.point).strftime('%d.%m.%Y %H:%M'))


def from_system(place):
    """What a value of a unit with no sampling point of its own says (farm/water/read.py `latest`, `units`): it is its
    system's, read at `place` (the loop point, else the system)."""
    return _('From its system, %(place)s: the unit has no sampling point of its own.') % {'place': place}


def no_fresh_oxygen_short():
    """The same in short, as a chip says it ("O₂ (mg/L): no recent data"): the band's chip, the company overview's Water
    cell (owner decision of 2026-11-23)."""
    return _('%(label)s: no recent data') % {'label': parameters.get(parameters.OXYGEN_MG_L).short}


def no_fresh_oxygen(silence):
    """What a unit with fish whose oxygen has no fresh value says (read.Silence; owner decision of 2026-11-23, critical):
    'Dissolved oxygen (mg/L O₂): no recent data, 3 hours old', or without an age when it has no oxygen value at all.
    The card's own words for a value missing or old (monitoring.read)."""
    reading = silence.reading
    if reading is None:
        return say(_('%(label)s: no recent data'), label=parameters.get(parameters.OXYGEN_MG_L).label)
    return say(_('%(label)s: no recent data, %(age)s old'), label=reading.parameter.label,
               age=age(reading.at, silence.now))


def waits_for(place):
    """What a place waits for (farm/water/due.py Waiting), a line a parameter: "Temp. (°C): last 02.11.2026 10:00"."""
    from ..models.water_point import local_time
    return tuple(str(_('%(label)s: last %(time)s') if wait.last else _('%(label)s: none in the last year')) % {
        'label': wait.parameter.short,
        'time': local_time(wait.last, place.owner).strftime('%d.%m.%Y %H:%M') if wait.last else ''} for wait in place.waits)


def sampled_every(intervals):
    """How often the farm samples what it is reminded of (farm/water/due.py intervals: {parameter: days})."""
    if not intervals:
        return _('No parameter has a sampling interval (Reference data › Water value age limits), so no unit is said to wait.')
    return _('Units with fish and their loops, by the farm’s own intervals (Reference data › Water value age limits): %(rules)s.') % {
        'rules': ', '.join(ngettext('%(label)s every day', '%(label)s every %(days)d days', days)
                           % {'label': parameters.get(code).short, 'days': days} for code, days in intervals.items())}


def last_at_point(reading):
    """What the page, the card and the alarm say of a worked-out value at one of the unit's own points that keeps its
    status after it went stale (farm/water/judge.py place_verdict `held`; the review of 2026-11-26, F1): only a fresh worked-out value at THAT
    point ends it, so the point is named: "Last value at Outlet 0.8924 critical on 02.11.2026 10:00, no recent data:
    measure there"."""
    from ..models.water_point import local_time
    from .evaluate import Status
    from .read import said_value
    return _('Last value at %(point)s %(value)s %(status)s on %(time)s, no recent data: measure there') % {
        'point': reading.point.shown_name, 'value': said_value(reading),
        'status': lower(Status(reading.judged).label),
        'time': local_time(reading.at, reading.point).strftime('%d.%m.%Y %H:%M')}


def lacking_newer(reading):
    """What a worked-out value says of a point's sample newer than its evidence value that gives none (farm/water/judge.py
    `said`; reviews 4 and 5 of the branch): it never takes a worked-out value's place, it is said, with why:
    "The sample of 03.11.2026 08:00 at Outlet gives no value (Needs the pH and the temperature of the same sample):
    measure there again." """
    from ..models.water_point import local_time
    return _('The sample of %(time)s at %(point)s gives no value (%(why)s): measure there again.') % {
        'time': local_time(reading.at, reading.point).strftime('%d.%m.%Y %H:%M'), 'point': reading.point.shown_name,
        'why': str(reading.note).rstrip('.')}


# The words of an input a worked-out value was ended by (`ended_by`).
INPUT_WORDS = {'tan_mg_l': _('TAN'), 'ph': _('pH'), 'temperature_c': _('temperature'), 'salinity_ppt': _('salinity')}


def ended_by(code, end, point):
    """What a worked-out value no longer fresh because an input ended says (read.Context._say_ended; review 4 of the
    branch, M5): "Stale since 26.11.2026 10:12: its pH ended." """
    from ..models.water_point import local_time
    said = _('Stale since %(time)s: its %(input)s ended') % {
        'time': local_time(end, point).strftime('%d.%m.%Y %H:%M'), 'input': INPUT_WORDS.get(code, code)}
    return f'{said}.'


# What a unit's own-water point read on its own says of its live TAN when its unit's place works out the TAN of another of
# its points (the newest: A9), so nothing is worked out here (read._resolve `worked`).
WORKED_AT_UNIT = _('Not worked out here: the unit works out its newest TAN at another point (see the unit).')


# What an outlet read on its own says of its worked-out value when its unit's sensors, which work it out, could not be read
# (read.latest; review 12, R12-4): its own sensors' failure is its own `sensors_failed`.
UNIT_SENSORS_FAILED = _('Not known here: the unit’s sensors that work this value out could not be read.')


def worked_with(elsewhere):
    """Which pH and temperature a value worked out in its unit's place used, when not its own point's (reviews 12, R12-3
    and 13, R13-2): "Worked out with the pH and temperature of T-01 › Middle.", "… of its system, RAS 2." (a system's
    own probe, never named by the point it is observed at). `elsewhere`: {input code: (where it belongs, a system's, its
    name)}: said as one only when both belong to one place, so two points of one name are never one (review 14,
    R14-3)."""
    if len(set(elsewhere.values())) == 1 and len(elsewhere) == 2:
        _where, system, name = next(iter(elsewhere.values()))
        both = (_('Worked out with the pH and temperature of its system, %(name)s.') if system
                else _('Worked out with the pH and temperature of %(name)s.'))
        return both % {'name': name}
    return ' '.join(str((_('Worked out with the %(input)s of its system, %(name)s.') if system
                         else _('Worked out with the %(input)s of %(name)s.')) % {
        'input': INPUT_WORDS.get(code, code), 'name': name}) for code, (_where, system, name)
        in sorted(elsewhere.items()))


# What a superseded result is said as, by the judge's word (farm/water/judge.py `PointVerdict.said_as`): THE one table,
# for the page, its history row and the activity log (review 10, F3).
RESULT_SAID = {
    'late': _('Late result: %(status)s %(value)s at %(point)s on %(time)s, superseded by %(newer)s on %(newer_time)s.'),
    'earlier': _('Earlier result: %(status)s %(value)s at %(point)s on %(time)s, superseded by %(newer)s on '
                 '%(newer_time)s.'),
    'unchecked': _('Superseded result: %(status)s %(value)s at %(point)s on %(time)s, superseded by %(newer)s on '
                   '%(newer_time)s; whether it was entered late could not be checked.'),
    'counted': _('Result of %(time)s: %(status)s %(value)s at %(point)s, still counted until %(until)s; the analyser '
                 'reads %(newer)s on %(newer_time)s.'),
}


def result_said(word, value, newer):
    """A superseded result as the judge's `word` says it (RESULT_SAID): "Late result: critical 0.8924 at Outlet on
    25.11.2026 10:00, superseded by 0.0110 on 25.11.2026 18:00." (entered after a newer value at its point existed),
    "Earlier result: …" (entered on time, overtaken later by the analyser), "Superseded result: …; whether it was entered
    late could not be checked." (the analyser's history could not be read), "Result of 27.11.2026 09:00: critical 0.8924
    at Middle, still counted until 27.11.2026 21:00; the analyser reads 0.0011 on 27.11.2026 10:00." (still counted:
    never called superseded). Said on the point and in the activity log, never an alarm."""
    from ..models.water_point import local_time
    from .evaluate import Status
    from .read import said_value

    def when(moment, point):
        return local_time(moment, point).strftime('%d.%m.%Y %H:%M')

    return RESULT_SAID[word] % {
        'status': lower(Status(value.judged).label), 'value': said_value(value), 'point': value.point.shown_name,
        'time': when(value.at, value.point), 'until': when(value.fresh_until, value.point),
        'newer': said_value(newer), 'newer_time': when(newer.at, newer.point)}


def late_more(count):
    """What a place says of its late results judged critical or a warning that it does not say one by one (read.LATE_SAID
    are said, the worst first): exactly how many more there are (review 8, N6)."""
    return ngettext('And %(count)d more late critical or warning result: see the history.',
                    'And %(count)d more late critical or warning results: see the history.', count) % {'count': count}


def late_unread(count):
    """What a place says of the late results past read.LATE_READ: never read, so never judged: how many, and where they
    are (they may hold a critical)."""
    return ngettext('%(count)d older late result was not read: see the history.',
                    '%(count)d older late results were not read: see the history.', count) % {'count': count}


def older_at_system(older, shown):
    """What a unit says of a stale critical or warning of its system's tier that is OLDER than the unit's own value shown
    (farm/water/judge.py `older`): never held, never called late (it may have been entered on time): "Older value at
    Loop: critical 0.8924 on 23.11.2026 10:00, before this unit's own 0.0011 of 25.11.2026 09:00." """
    from ..models.water_point import local_time
    from .evaluate import Status
    from .read import said_value
    return _('Older value at %(point)s: %(status)s %(value)s on %(time)s, before this unit’s own %(newer)s of '
             '%(newer_time)s.') % {
        'point': older.point.shown_name, 'status': lower(Status(older.judged).label), 'value': said_value(older),
        'time': local_time(older.at, older.point).strftime('%d.%m.%Y %H:%M'), 'newer': said_value(shown),
        'newer_time': local_time(shown.at, older.point).strftime('%d.%m.%Y %H:%M')}


def pass_taken(moment, zone):
    """Which of the two times a sample's typed time was taken as, when the clocks showed it twice that night (WAT-7: else an
    assumption nobody sees); '' for every other time."""
    taken = pass_of(moment, zone)
    if taken is None:
        return ''
    said = (_('%(time)s came twice that night (the clocks went back): it was taken as the second, winter time.')
            if taken == 2 else
            _('%(time)s comes twice this night (the clocks go back): it was taken as the first, summer time.'))
    return said % {'time': timezone.localtime(moment, zone).strftime('%H:%M')}


def look_back_ceiling(point, count):
    """What a place says of a point whose newest `count` samples (judge.CEILING) hold no evaluable value: it cannot be
    evaluated, and what was read is never taken for the whole."""
    return _('%(point)s cannot be evaluated: none of its newest %(count)d samples gives an evaluable value.') % {
        'point': point, 'count': count}


# What a sample's log entry says under "Late result" when the late check of its point failed (services._late_words): the
# record itself says the check did not run, never silence.
LATE_UNCHECKED = _('could not be checked')
