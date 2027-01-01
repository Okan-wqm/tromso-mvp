"""Virtual H2S and CO2 sensors for fish tanks: the reference example of README.md, in one file with no dependencies.

One measuring station on the water that feeds the tanks reads temperature, salinity, pH, free CO2 and free H2S. Each
tank has only a temperature, a salinity and a pH probe. The station's reading gives the water's totals that a change of
pH does not move (alkalinity, total inorganic carbon, total sulfide); each tank's own pH, temperature and salinity share
those totals out again, which gives the tank's free H2S and free CO2 without a gas sensor in the tank.

    python3 virtual_sensors.py              the worked example: three tanks on one station
    python3 virtual_sensors.py what-if      what each pH would mean for the first tank
    python3 virtual_sensors.py event        a simulated failure of the degasser, minute by minute
    python3 virtual_sensors.py details      the numbers of README.md, "In detail"
    python3 virtual_sensors.py run          the same failure through the running loop: readings in, alarms out

The equation numbers are README.md's. Units: temperature degC, salinity g/kg, pH as a meter reads it (NBS buffers),
CO2 mg/L, H2S and total sulfide ug/L as H2S, alkalinity meq/L, inorganic carbon mmol/L, flow m3/h, volume m3, time h.
An illustration of a method, not a safety device: read README.md, "Limits", before using it near live fish.
"""
import sys
from dataclasses import dataclass
from math import exp, isfinite, log, log10, sqrt

MG_CO2 = 44.0095            # mg per mmol
MG_CACO3 = 50.04345         # mg CaCO3 per meq
MG_O2 = 31.9988             # mg per mmol
MG_CARBON = 12.0107         # mg per mmol
PH_LOW, PH_HIGH = 4.0, 10.0  # where a pH is searched


# ---- the constants of a water (README.md, "Constants") ---------------------------------------------------------------

@dataclass(frozen=True)
class Constants:
    """The dissociation constants of one water, mol/L on the free hydrogen ion scale."""
    offset: float    # pH(free) - pH(meter)
    k1: float        # CO2 + H2O = H + HCO3
    k2: float        # HCO3 = H + CO3
    kw: float        # H2O = H + OH
    kb: float        # B(OH)3 + H2O = H + B(OH)4
    boron: float     # total boron, mol/L
    kh2s: float      # H2S = H + HS

    def hydrogen(self, ph):
        return 10.0 ** -(ph + self.offset)


def _pk1(t, s):      # Millero et al. (2006)
    r = sqrt(s)
    return (-126.34048 + 6320.813 / t + 19.568224 * log(t) + 13.4191 * r + 0.0331 * s - 5.33e-5 * s * s
            + (-530.123 * r - 6.103 * s) / t - 2.06950 * r * log(t))


def _pk2(t, s):      # Millero et al. (2006)
    r = sqrt(s)
    return (-90.18333 + 5143.692 / t + 14.613358 * log(t) + 21.0894 * r + 0.1248 * s - 3.687e-4 * s * s
            + (-772.483 * r - 20.051 * s) / t - 3.3336 * r * log(t))


def _ln_kw(t, s):    # Millero (1995)
    r = sqrt(s)
    return 148.9802 - 13847.26 / t - 23.6521 * log(t) + (-5.977 + 118.67 / t + 1.0495 * log(t)) * r - 0.01615 * s


def _ln_kb(t, s):    # Dickson (1990a)
    r = sqrt(s)
    return ((-8966.90 - 2890.53 * r - 77.942 * s + 1.728 * s * r - 0.0996 * s * s) / t + 148.0248 + 137.1942 * r
            + 1.62142 * s + (-24.4344 - 25.085 * r - 0.2474 * s) * log(t) + 0.053105 * r * t)


def _ln_kh2s(t, s):  # Millero, Plese & Fernandez (1988)
    return 225.838 - 13275.3 / t - 34.6435 * log(t) + 0.3449 * sqrt(s) - 0.0274 * s


def _scales(t, s):
    """[H]total / [H]free and [H]seawater / [H]free: the hydrogen ion held by sulfate and fluoride."""
    i = 19.924 * s / (1000.0 - 1.005 * s)
    r = sqrt(i)
    ks = exp(-4276.1 / t + 141.328 - 23.093 * log(t) + (-13856.0 / t + 324.57 - 47.986 * log(t)) * r
             + (35474.0 / t - 771.54 + 114.723 * log(t)) * i - 2698.0 / t * i * r + 1776.0 / t * i * i
             + log(1.0 - 0.001005 * s))                                               # Dickson (1990b)
    kf = exp(1590.2 / t - 12.641 + 1.525 * r + log(1.0 - 0.001005 * s))                # Dickson & Riley (1979)
    sulfate, fluoride = 0.1400 / 96.062 * s / 1.80655, 0.000067 / 18.998 * s / 1.80655
    return 1.0 + sulfate / ks, 1.0 + sulfate / ks + fluoride / kf


def _sea(temp_c, s):
    t = temp_c + 273.15
    total, sws = _scales(t, s)
    total25, sws25 = _scales(298.15, s)
    if s >= 5.0:                                                                       # Millero (1986), table 7
        step = 0.1306 + 0.00073 * min(s, 35.0)
    elif s >= 2.5:
        step = 0.094 + (0.1306 + 0.00073 * 5.0 - 0.094) * (s - 2.5) / 2.5
    else:
        step = 0.053 + (0.094 - 0.053) * s / 2.5
    offset = -step - log10(1.0 - 0.001005 * s) + log10(total25) + 0.25 * (log10(sws) - log10(sws25))
    return Constants(offset, 10.0 ** -_pk1(t, s) / sws, 10.0 ** -_pk2(t, s) / sws, exp(_ln_kw(t, s)) / sws,
                     exp(_ln_kb(t, s)) / total, 0.000232 / 10.811 * s / 1.80655, exp(_ln_kh2s(t, s)) / total)


def _fresh(temp_c, s, alkalinity):
    t = temp_c + 273.15
    ionic = max(19.924 * s / (1000.0 - 1.005 * s), alkalinity / 1000.0)
    dielectric = 87.740 - 0.40008 * temp_c + 9.398e-4 * temp_c ** 2 - 1.410e-6 * temp_c ** 3
    a = 1.824812e6 * (dielectric * t) ** -1.5                                          # Debye-Hueckel, density 1
    one = -a * (sqrt(ionic) / (1.0 + sqrt(ionic)) - 0.3 * ionic)                       # Davies (1962), charge 1
    g1, g2 = 10.0 ** (2.0 * one), 10.0 ** (4.0 * one)
    return Constants(one, 10.0 ** -_pk1(t, 0.0) / g1, 10.0 ** -_pk2(t, 0.0) / g2, exp(_ln_kw(t, 0.0)) / g1,
                     exp(_ln_kb(t, 0.0)) / g1, 0.000232 / 10.811 * s / 1.80655, exp(_ln_kh2s(t, 0.0)) / g1)


def constants(temp_c, salinity, alkalinity=0.0):
    """Fresh water up to 1 g/kg, sea water's equations from 5, blended between. `alkalinity` (meq/L) only sets a fresh
    water's ionic strength."""
    if not (-2.0 <= temp_c <= 40.0 and 0.0 <= salinity <= 45.0):
        raise ValueError(f'no constants for {temp_c} degC and {salinity} g/kg')
    if salinity <= 1.0:
        return _fresh(temp_c, salinity, alkalinity)
    if salinity >= 5.0:
        return _sea(temp_c, salinity)
    w = (salinity - 1.0) / 4.0
    f, m = _fresh(temp_c, salinity, alkalinity), _sea(temp_c, salinity)

    def mix(x, y):
        return x ** (1.0 - w) * y ** w

    return Constants((1.0 - w) * f.offset + w * m.offset, mix(f.k1, m.k1), mix(f.k2, m.k2), mix(f.kw, m.kw),
                     mix(f.kb, m.kb), m.boron, mix(f.kh2s, m.kh2s))


# ---- free gas <-> totals ---------------------------------------------------------------------------------------------

def h2s_share(k, ph):
    """Eq. 1: the share of the total sulfide that is free H2S."""
    h = k.hydrogen(ph)
    return h / (h + k.kh2s)


def carbon_shares(k, ph):
    """Eq. 2: the shares of the inorganic carbon that are CO2, HCO3 and CO3."""
    h = k.hydrogen(ph)
    whole = h * h + k.k1 * h + k.k1 * k.k2
    return h * h / whole, k.k1 * h / whole, k.k1 * k.k2 / whole


def _other_alkalinity(k, ph):
    """The part of the alkalinity that is not carbon's, meq/L: borate, hydroxide and the hydrogen ion."""
    h = k.hydrogen(ph)
    return 1000.0 * (k.boron * k.kb / (k.kb + h) + k.kw / h - h)


def alkalinity_of(k, ph, carbon):
    """Eq. 3: the alkalinity (meq/L) of an inorganic carbon (mmol/L) at a pH."""
    _co2, hco3, co3 = carbon_shares(k, ph)
    return carbon * (hco3 + 2.0 * co3) + _other_alkalinity(k, ph)


def carbon_of(k, ph, alkalinity):
    """Eq. 3 turned round: the inorganic carbon of an alkalinity at a pH; no water has a negative one."""
    _co2, hco3, co3 = carbon_shares(k, ph)
    carbon = (alkalinity - _other_alkalinity(k, ph)) / (hco3 + 2.0 * co3)
    if carbon < 0.0:
        raise ValueError(f'no water of pH {ph} has an alkalinity of {alkalinity * MG_CACO3:.1f} mg/L CaCO3')
    return carbon


# ---- the method ------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Station:
    """One reading of the measuring station on the common supply."""
    temp_c: float
    salinity: float
    ph: float
    co2: float   # free, mg/L
    h2s: float   # free, ug/L


@dataclass(frozen=True)
class Totals:
    """What the water carries whatever its pH: made at the station, carried with the water, used in every tank."""
    alkalinity: float    # meq/L: unchanged by CO2 going in or out
    carbon: float        # mmol/L: unchanged by an acid or a base going in
    sulfide: float       # ug/L as H2S: unchanged by either


@dataclass(frozen=True)
class Probe:
    """What a tank measures itself."""
    temp_c: float
    salinity: float
    ph: float


@dataclass(frozen=True)
class Virtual:
    """What a tank's virtual sensors read."""
    h2s: float   # free, ug/L
    co2: float   # free, mg/L


def totals_of(station):
    """Step 1 (eq. 1 to 4): the totals of the station's water."""
    if not all(isfinite(read) for read in (station.ph, station.co2, station.h2s)):
        raise ValueError('a sensor sends no number')
    if station.co2 < 0.0 or station.h2s < 0.0:
        raise ValueError('a gas sensor reads below zero')
    alkalinity = 0.0
    for _round in range(60):     # a fresh water's constants depend a little on the alkalinity that is being sought
        k = constants(station.temp_c, station.salinity, alkalinity)
        carbon = station.co2 / MG_CO2 / carbon_shares(k, station.ph)[0]
        found = max(0.0, alkalinity_of(k, station.ph, carbon))
        done, alkalinity = abs(found - alkalinity) < 1e-12, found
        if done:
            break
    return Totals(alkalinity, carbon, station.h2s / h2s_share(k, station.ph))


def mixed(parts):
    """Step 2 for waters that meet (eq. 5): [(flow, Totals), ...] -> the totals of the mixture."""
    flow = sum(q for q, _t in parts)
    return Totals(*(sum(q * getattr(t, name) for q, t in parts) / flow for name in ('alkalinity', 'carbon', 'sulfide')))


def share_by_salinity(salinity, first, second):
    """Eq. 5: the share of the first water in a mixture of two, from the three salinities (salt as the tracer)."""
    if first == second:
        raise ValueError('two waters of one salinity cannot be told apart by it')
    return min(1.0, max(0.0, (salinity - second) / (first - second)))


def step(tank, inflow, flow, volume, hours, sulfide_made=0.0, sulfide_lost=0.0, alkalinity_made=0.0):
    """Step 2 over time (eq. 6): a fully mixed tank after `hours` of this inflow. `sulfide_made` ug/L/h, `sulfide_lost`
    1/h (oxidised or stripped), `alkalinity_made` meq/L/h. The carbon is not carried: the tank's pH gives it."""
    def towards(now, arriving, made, lost):
        rate = flow / volume + lost
        end = (flow / volume * arriving + made) / rate
        return end + (now - end) * exp(-rate * hours)

    return Totals(towards(tank.alkalinity, inflow.alkalinity, alkalinity_made, 0.0), tank.carbon,
                  towards(tank.sulfide, inflow.sulfide, sulfide_made, sulfide_lost))


def virtual(totals, probe, held='alkalinity'):
    """Step 3 (eq. 7 and 8): the free gases at a tank's own pH, temperature and salinity. `held` says what the pH moved
    against: 'alkalinity' where CO2 moved it (respiration, degassing: a tank's normal case), 'carbon' where an acid or
    a base did."""
    if not isfinite(probe.ph):
        raise ValueError('a pH probe sends no number')
    k = constants(probe.temp_c, probe.salinity, totals.alkalinity)
    carbon = carbon_of(k, probe.ph, totals.alkalinity) if held == 'alkalinity' else totals.carbon
    return Virtual(totals.sulfide * h2s_share(k, probe.ph), carbon * carbon_shares(k, probe.ph)[0] * MG_CO2)


def ph_at_h2s(totals, probe, limit):
    """Step 4 (eq. 9): the pH below which the free H2S passes `limit` (ug/L); None: at no pH, the sulfide is too little."""
    if totals.sulfide <= limit:
        return None
    k = constants(probe.temp_c, probe.salinity, totals.alkalinity)
    share = limit / totals.sulfide
    return -log10(k.kh2s * share / (1.0 - share)) - k.offset


def ph_at_co2(totals, probe, limit):
    """Step 4: the pH below which the free CO2 passes `limit` (mg/L) at the tank's alkalinity, by halving; None: not
    between pH 4 and 10."""
    def over(ph):
        try:
            return virtual(totals, Probe(probe.temp_c, probe.salinity, ph)).co2 > limit
        except ValueError:
            return False      # above the highest pH this alkalinity can have, there is no CO2
    low, high = PH_LOW, PH_HIGH
    if not over(low) or over(high):
        return None
    while high - low > 1e-9:
        middle = (low + high) / 2.0
        low, high = (middle, high) if over(middle) else (low, middle)
    return (low + high) / 2.0


def ph_of(totals, probe, co2):
    """The pH a water of this alkalinity has at a free CO2 (the simulated tank's pH probe)."""
    return ph_at_co2(totals, probe, co2)


def spread(station, probe, ph_error=0.05, co2_error=1.0, h2s_error=0.10, shared_ph_error=0.0):
    """Step 5 (eq. 10): how far (H2S, CO2) may be out, one standard deviation, relative, from the probes' own standard
    errors: the station's and the tank's pH each `ph_error`, an error both share, the CO2 (mg/L), the H2S (share)."""
    def read(ds=0.0, dt=0.0, dc=0.0, dh=0.0):
        s = Station(station.temp_c, station.salinity, station.ph + ds, station.co2 + dc, station.h2s * (1.0 + dh))
        return virtual(totals_of(s), Probe(probe.temp_c, probe.salinity, probe.ph + dt))
    base, moves = read(), [dict(ds=ph_error), dict(dt=ph_error), dict(ds=shared_ph_error, dt=shared_ph_error),
                           dict(dc=co2_error), dict(dh=h2s_error)]
    found = []
    for name in ('h2s', 'co2'):
        value = getattr(base, name)
        found.append(sqrt(sum(((getattr(read(**m), name) - value) / value) ** 2 for m in moves)) if value else 0.0)
    return tuple(found)


# ---- in detail (README.md, "In detail") -------------------------------------------------------------------------------

# What one equivalent of a reagent brings: (g, mol of inorganic carbon).
REAGENTS = {'sodium hydroxide': (39.997, 0.0), 'sodium bicarbonate': (84.007, 1.0), 'sodium carbonate': (52.994, 0.5)}


def spread_of_totals(station, ph_error=0.05, co2_error=1.0, h2s_error=0.10):
    """Eq. 10 for the station's own virtual sensors: how far (alkalinity, carbon, sulfide) may be out, relative."""
    def read(dp=0.0, dc=0.0, dh=0.0):
        return totals_of(Station(station.temp_c, station.salinity, station.ph + dp, station.co2 + dc,
                                 station.h2s * (1.0 + dh)))
    base, moves = read(), [dict(dp=ph_error), dict(dc=co2_error), dict(dh=h2s_error)]
    found = []
    for name in ('alkalinity', 'carbon', 'sulfide'):
        value = getattr(base, name)
        found.append(sqrt(sum(((getattr(read(**m), name) - value) / value) ** 2 for m in moves)) if value else 0.0)
    return tuple(found)


def ph_from(totals, probe):
    """Eq. 11: the pH a water has with this alkalinity and this inorganic carbon; None: not between pH 4 and 10."""
    k = constants(probe.temp_c, probe.salinity, totals.alkalinity)
    low, high = PH_LOW, PH_HIGH
    if alkalinity_of(k, low, totals.carbon) > totals.alkalinity or alkalinity_of(k, high, totals.carbon) < totals.alkalinity:
        return None
    while high - low > 1e-9:
        middle = (low + high) / 2.0
        low, high = (low, middle) if alkalinity_of(k, middle, totals.carbon) > totals.alkalinity else (middle, high)
    return (low + high) / 2.0


def ph_expected(totals, probe, oxygen_used, quotient):
    """Eq. 11 ahead of the probe: the pH of a tank whose fish take `oxygen_used` mg/L from the water that passes them and
    breathe out `quotient` mol of CO2 for each mol of oxygen."""
    return ph_from(Totals(totals.alkalinity, totals.carbon + oxygen_used / MG_O2 * quotient, totals.sulfide), probe)


def ph_alarm(totals, probe, limit_h2s, limit_co2, margin=0.10):
    """Eq. 12: the pH at which a tank should warn now: the higher of the two critical pHs and a margin. It moves with the
    sulfide and the alkalinity that arrive. None: neither gas can pass its limit."""
    critical = [ph for ph in (ph_at_h2s(totals, probe, limit_h2s), ph_at_co2(totals, probe, limit_co2)) if ph is not None]
    return max(critical) + margin if critical else None


def time_left(readings, critical):
    """Eq. 13: the hours until the pH reaches `critical`, from the straight line through [(hour, pH)]; 0 when it has;
    None when the pH does not fall."""
    if readings[-1][1] <= critical:
        return 0.0
    n = len(readings)
    hour, ph = sum(h for h, _p in readings) / n, sum(p for _h, p in readings) / n
    across = sum((h - hour) ** 2 for h, _p in readings)
    slope = sum((h - hour) * (p - ph) for h, p in readings) / across if across else 0.0
    return (readings[-1][1] - critical) / -slope if slope < 0.0 else None


def dosed(totals, probe, base, carbon_per_base=0.0, co2_added=0.0):
    """Eq. 14: (pH, gases) of a tank right after `base` meq/L (an acid: negative) that brings `carbon_per_base` mol of
    carbon an equivalent, and `co2_added` mg/L of CO2; None: no pH between 4 and 10."""
    k = constants(probe.temp_c, probe.salinity, totals.alkalinity)
    carbon = carbon_of(k, probe.ph, totals.alkalinity) + carbon_per_base * base + co2_added / MG_CO2
    after = Totals(totals.alkalinity + base, carbon, totals.sulfide)
    ph = ph_from(after, probe) if after.alkalinity > 0.0 and carbon > 0.0 else None
    return None if ph is None else (ph, virtual(after, Probe(probe.temp_c, probe.salinity, ph)))


def base_for_ph(totals, probe, target, carbon_per_base=0.0):
    """Eq. 15: the base (meq/L, which is eq/m3) that takes a tank from its pH to `target`; None: this reagent cannot."""
    now = constants(probe.temp_c, probe.salinity, totals.alkalinity)
    carbon, base = carbon_of(now, probe.ph, totals.alkalinity), 0.0
    for _round in range(60):     # the constants of a fresh water follow the alkalinity
        k = constants(probe.temp_c, probe.salinity, totals.alkalinity + base)
        _co2, hco3, co3 = carbon_shares(k, target)
        held = hco3 + 2.0 * co3
        if carbon_per_base * held >= 1.0:
            return None
        found = (held * carbon + _other_alkalinity(k, target) - totals.alkalinity) / (1.0 - carbon_per_base * held)
        done, base = abs(found - base) < 1e-12, found
        if done:
            break
    return base if base >= 0.0 or carbon_per_base == 0.0 else None


def allowed(totals, probe, base, limit_h2s, limit_co2, carbon_per_base=0.0, co2_added=0.0):
    """Eq. 16, the interlock: whether a planned dose may be given. Refused when a gas would pass its limit and be higher
    than it is now, or when no water would result."""
    now, after = virtual(totals, probe), dosed(totals, probe, base, carbon_per_base, co2_added)
    if after is None:
        return False
    return not any(then > limit and then > before for then, before, limit in
                   ((after[1].h2s, now.h2s, limit_h2s), (after[1].co2, now.co2, limit_co2)))


def made_in_tank(real_h2s, probe, arriving, flow, volume, lost=0.0):
    """Eq. 17: the sulfide a tank itself makes (ug/L/h) when a real reading in it gives `real_h2s`, at a steady state."""
    k = constants(probe.temp_c, probe.salinity, arriving.alkalinity)
    return real_h2s / h2s_share(k, probe.ph) * (flow / volume + lost) - arriving.sulfide * flow / volume


def hidden_sulfide(station, smallest):
    """Eq. 18: the total sulfide a station can carry unseen when its sensor sees no free H2S below `smallest` (ug/L)."""
    unseen = Station(station.temp_c, station.salinity, station.ph, station.co2, smallest)
    return totals_of(unseen).sulfide


def corrected(totals, probe, real_h2s, trust):
    """Eq. 20: the water's state after a real H2S reading in the tank, moved towards it by `trust` (0 to 1: a fixed gain,
    or a Kalman filter's)."""
    k = constants(probe.temp_c, probe.salinity, totals.alkalinity)
    return Totals(totals.alkalinity, totals.carbon,
                  totals.sulfide + trust * (real_h2s / h2s_share(k, probe.ph) - totals.sulfide))


def probe_correction(pairs):
    """Eq. 19: what to add to a tank's pH probe so that it reads as the station's: the mean of (station - tank) over
    readings of the two in the same water."""
    return sum(station - tank for station, tank in pairs) / len(pairs)


@dataclass(frozen=True)
class Answer:
    """What the running loop says of a tank at a moment. `state`: 'ok', 'starting' or 'no recent data'; the values are
    None unless there is something to work them out from."""
    state: str
    h2s: float | None = None
    co2: float | None = None
    h2s_high: float | None = None     # with the uncertainty on the unsafe side: what the alarms take
    co2_high: float | None = None
    ph_alarm: float | None = None
    alarms: tuple = ()


class VirtualTank:
    """The running loop of one tank: give it each reading as it comes, ask it at any moment. Hours; flow m3/h; volume m3.
    `delay` is the time in the pipe, `oldest` how old a reading may be, `correction` the probe's (eq. 19)."""

    def __init__(self, flow, volume, limit_h2s, limit_co2, delay=0.0, oldest=0.25, correction=0.0, margin=0.10):
        self.flow, self.volume, self.limits, self.delay = flow, volume, (limit_h2s, limit_co2), delay
        self.oldest, self.correction, self.margin = oldest, correction, margin
        self.coming, self.inflow, self.water, self.at, self.since = [], None, None, None, None
        self.last_station = self.last_probe = None
        self.made = 0.0         # ug/L of sulfide the tank itself makes an hour, from real readings (eq. 17)

    def station_reads(self, hour, station):
        """A reading that cannot be a water's (ValueError) is not taken, and nothing is said until the next good one."""
        try:
            self.coming.append((hour + self.delay, totals_of(station)))
            self.last_station = (hour, station)
        except ValueError:
            self.last_station = None

    def probe_reads(self, hour, probe):
        self.last_probe = (hour, Probe(probe.temp_c, probe.salinity, probe.ph + self.correction))

    def real_reading(self, hour, h2s, trust=1.0):
        """A real free H2S measured in the tank: what the tank makes (eq. 17), and the state corrected (eq. 20). Until the
        tank's water and pH are known there is nothing to compare it with."""
        self._flows(hour)
        if self.water is None or self.last_probe is None:
            return
        probe = self.last_probe[1]
        self.made += trust * (made_in_tank(h2s, probe, self.inflow, self.flow, self.volume) - self.made)
        self.water = corrected(self.water, probe, h2s, trust)

    def _later(self, hour):
        return step(self.water, self.inflow, self.flow, self.volume, hour - self.at, sulfide_made=self.made)

    def _flows(self, hour):
        """The tank's water brought forward to `hour` (eq. 6), each station reading arriving after the pipe's delay."""
        while self.coming and self.coming[0][0] <= hour:
            at, totals = self.coming.pop(0)
            if self.water is None:
                self.water, self.since = totals, at       # not known before: said as 'starting' until it is exchanged
            else:
                self.water = self._later(at)
            self.inflow, self.at = totals, at
        if self.water is not None and hour > self.at:
            self.water, self.at = self._later(hour), hour

    def read(self, hour):
        self._flows(hour)
        readings = (self.last_station, self.last_probe)
        if self.water is None or any(r is None or hour - r[0] > self.oldest for r in readings):
            return Answer('no recent data')
        probe, station = self.last_probe[1], self.last_station[1]
        try:
            value, (out_h2s, out_co2) = virtual(self.water, probe), spread(station, probe)
            warn_at = ph_alarm(self.water, probe, *self.limits, margin=self.margin)
        except ValueError:      # a pH and an alkalinity no water has: a probe is wrong
            return Answer('no recent data')
        high = (value.h2s * (1.0 + out_h2s), value.co2 * (1.0 + out_co2))
        alarms = [name for name, now, limit in zip(('H2S', 'CO2'), high, self.limits) if now > limit]
        if warn_at is not None and probe.ph < warn_at:
            alarms.append('pH')
        settled = hour - self.since >= 3.0 * self.volume / self.flow        # 95 % of the water exchanged
        return Answer('ok' if settled else 'starting', value.h2s, value.co2, *high, warn_at, tuple(alarms))


# ---- the worked example ----------------------------------------------------------------------------------------------

EXAMPLE_STATION = Station(temp_c=12.0, salinity=12.0, ph=7.60, co2=5.0, h2s=1.0)
EXAMPLE_TANKS = {'Tank 1': Probe(12.1, 12.0, 7.45), 'Tank 2': Probe(12.4, 12.0, 7.20), 'Tank 3': Probe(12.2, 12.0, 7.05)}
# Example alarm limits, a farm's own choice and not advice: ug/L H2S and mg/L CO2.
LIMIT_H2S, LIMIT_CO2 = 2.0, 15.0


def event(minutes=240, failure=60, repaired=150, every=5):
    """A SIMULATED event in one tank: the degasser fails at `failure`, the CO2 of the tank rises, its pH falls and free
    H2S rises while the total sulfide stays the same. The true pH is made from the simulated CO2; the virtual sensors
    see only that pH. -> [(minute, pH, virtual H2S, virtual CO2, simulated CO2)]"""
    totals, probe, co2, rows = totals_of(EXAMPLE_STATION), EXAMPLE_TANKS['Tank 1'], 7.0, []
    for minute in range(0, minutes + 1, every):
        ph = ph_of(totals, probe, co2)
        read = virtual(totals, Probe(probe.temp_c, probe.salinity, ph))
        rows.append((minute, ph, read.h2s, read.co2, co2))
        goal = 28.0 if failure <= minute < repaired else 7.0
        co2 = goal + (co2 - goal) * exp(-every / 45.0)
    return rows


def show_example():
    totals = totals_of(EXAMPLE_STATION)
    print('Station :', EXAMPLE_STATION)
    print(f'Totals  : alkalinity {totals.alkalinity * MG_CACO3:.1f} mg/L CaCO3 ({totals.alkalinity:.3f} meq/L), '
          f'inorganic carbon {totals.carbon:.3f} mmol/L, total sulfide {totals.sulfide:.2f} ug/L as H2S\n')
    print('tank      pH   free H2S ug/L   free CO2 mg/L   H2S limit at pH   CO2 limit at pH')
    for name, probe in EXAMPLE_TANKS.items():
        read, (dh, dc) = virtual(totals, probe), spread(EXAMPLE_STATION, probe)
        borders = [ph_at_h2s(totals, probe, LIMIT_H2S), ph_at_co2(totals, probe, LIMIT_CO2)]
        said = ['never' if b is None else f'{b:.2f}' for b in borders]
        print(f'{name:8} {probe.ph:.2f}   {read.h2s:5.2f} +-{read.h2s * dh:5.2f}   {read.co2:5.1f} +-{read.co2 * dc:5.1f}'
              f'   {said[0]:>12}   {said[1]:>14}')


def show_what_if():
    totals, probe = totals_of(EXAMPLE_STATION), EXAMPLE_TANKS['Tank 1']
    print('pH     free H2S ug/L   free CO2 mg/L (CO2 moved the pH)   free CO2 mg/L (an acid moved it)')
    for tenth in range(80, 63, -1):
        at = Probe(probe.temp_c, probe.salinity, tenth / 10.0)
        by_co2, by_acid = virtual(totals, at), virtual(totals, at, held='carbon')
        print(f'{at.ph:.1f}   {by_co2.h2s:10.2f}   {by_co2.co2:14.1f}   {by_acid.co2:30.1f}')


def show_event():
    print('SIMULATED. minute   pH   virtual H2S ug/L   virtual CO2 mg/L')
    for minute, ph, h2s, co2, _true in event(every=15):
        print(f'{minute:17}   {ph:.2f}   {h2s:12.2f}   {co2:14.1f}')


def show_details():
    totals, probe = totals_of(EXAMPLE_STATION), EXAMPLE_TANKS['Tank 1']
    limits = (LIMIT_H2S, LIMIT_CO2)
    off = spread_of_totals(EXAMPLE_STATION)
    print(f'station   virtual alkalinity {totals.alkalinity * MG_CACO3:.0f} mg/L CaCO3 +-{off[0]:.0%}, '
          f'virtual TIC {totals.carbon:.2f} mmol/L = {totals.carbon * MG_CARBON:.1f} mg/L C +-{off[1]:.0%}, '
          f'total sulfide {totals.sulfide:.1f} ug/L +-{off[2]:.0%}')
    for name, at in EXAMPLE_TANKS.items():
        k = constants(at.temp_c, at.salinity, totals.alkalinity)
        carbon = carbon_of(k, at.ph, totals.alkalinity)
        print(f'{name}    virtual TIC {carbon:.2f} mmol/L = {carbon * MG_CARBON:.1f} mg/L C')
    for used in (2.0, 5.0, 10.0):
        ph = ph_expected(totals, probe, used, 1.0)
        then = virtual(totals, Probe(probe.temp_c, probe.salinity, ph))
        print(f'expected  {used:4.1f} mg/L oxygen used, 1 CO2 for each O2: pH {ph:.2f}, CO2 {then.co2:.1f} mg/L, '
              f'H2S {then.h2s:.2f} ug/L')
    for sulfide in (1.0, 3.0, 5.6, 10.0, 20.0):
        warn = ph_alarm(Totals(totals.alkalinity, totals.carbon, sulfide), probe, *limits)
        print(f'pH alarm  total sulfide {sulfide:4.1f} ug/L: warn below pH {warn:.2f}')
    critical = ph_at_h2s(totals, probe, LIMIT_H2S)
    falling = [(0.0, 7.46), (0.25, 7.42), (0.5, 7.37), (0.75, 7.33)]
    print(f'time left pH 7.46, 7.42, 7.37, 7.33 a quarter of an hour apart, critical {critical:.2f}: '
          f'{time_left(falling, critical) * 60.0:.0f} minutes')
    for acid in (0.1, 0.2):
        ph, then = dosed(totals, probe, -acid)
        said = 'allowed' if allowed(totals, probe, -acid, *limits) else 'REFUSED'
        print(f'interlock {acid} meq/L acid in Tank 1: pH {ph:.2f}, H2S {then.h2s:.2f} ug/L, CO2 {then.co2:.1f} mg/L: {said}')
    low = EXAMPLE_TANKS['Tank 3']
    for name, (grams, carbon) in REAGENTS.items():
        base = base_for_ph(totals, low, 7.4, carbon)
        then = dosed(totals, low, base, carbon)[1]
        print(f'dose      Tank 3 from pH 7.05 to 7.40: {base * grams:.0f} g {name} for each m3; '
              f'H2S {then.h2s:.2f} ug/L, CO2 {then.co2:.1f} mg/L')
    made = made_in_tank(3.0, probe, totals, 100.0, 50.0)
    print(f'residual  a real H2S of 3.0 ug/L in Tank 1 (100 m3/h, 50 m3): the tank itself makes {made:.1f} ug/L each hour')
    for ph in (8.0, 7.6, 7.0):
        unseen = hidden_sulfide(Station(12.0, 12.0, ph, 5.0, 0.0), 0.5)
        print(f'unseen    a sensor that sees from 0.5 ug/L, station at pH {ph:.1f}: up to {unseen:.1f} ug/L total sulfide')


def run(minutes=240, every=5):
    """The SIMULATED event of `event` through the loop -> [(minute, tank's pH, Answer)]. The tank had four exchanges of
    water before it; the station stops sending at minute 200."""
    tank, rows = VirtualTank(100.0, 50.0, LIMIT_H2S, LIMIT_CO2, delay=0.05), []
    first = event(every=every)[0][1]
    for before in range(-120, 0, every):
        tank.station_reads(before / 60.0, EXAMPLE_STATION)
        tank.probe_reads(before / 60.0, Probe(12.1, 12.0, first))
        tank.read(before / 60.0)
    for minute, ph, *_rest in event(minutes, every=every):
        if minute < 200:
            tank.station_reads(minute / 60.0, EXAMPLE_STATION)
        tank.probe_reads(minute / 60.0, Probe(12.1, 12.0, ph))
        rows.append((minute, ph, tank.read(minute / 60.0)))
    return rows


def show_run():
    print('SIMULATED. minute   pH    warn below   H2S (upper) ug/L   CO2 (upper) mg/L   says')
    for minute, ph, r in run():
        if minute % 20:
            continue
        if r.h2s is None:
            print(f'{minute:17}   {ph:.2f}{r.state:>58}')
        else:
            print(f'{minute:17}   {ph:.2f}   {r.ph_alarm:10.2f}   {r.h2s:6.2f} ({r.h2s_high:.2f})      '
                  f'{r.co2:6.1f} ({r.co2_high:.1f})      {" ".join(r.alarms) or "quiet"}')


if __name__ == '__main__':
    {'': show_example, 'what-if': show_what_if, 'event': show_event, 'details': show_details, 'run': show_run}[sys.argv[1] if len(sys.argv) > 1 else '']()
