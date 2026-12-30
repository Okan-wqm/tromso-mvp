"""Virtual H2S and CO2 sensors for fish tanks: the reference example of README.md, in one file with no dependencies.

One measuring station on the water that feeds the tanks reads temperature, salinity, pH, free CO2 and free H2S. Each
tank has only a temperature, a salinity and a pH probe. The station's reading gives the water's totals that a change of
pH does not move (alkalinity, total inorganic carbon, total sulfide); each tank's own pH, temperature and salinity share
those totals out again, which gives the tank's free H2S and free CO2 without a gas sensor in the tank.

    python3 virtual_sensors.py              the worked example: three tanks on one station
    python3 virtual_sensors.py what-if      what each pH would mean for the first tank
    python3 virtual_sensors.py event        a simulated failure of the degasser, minute by minute

The equation numbers are README.md's. Units: temperature degC, salinity g/kg, pH as a meter reads it (NBS buffers),
CO2 mg/L, H2S and total sulfide ug/L as H2S, alkalinity meq/L, inorganic carbon mmol/L, flow m3/h, volume m3, time h.
An illustration of a method, not a safety device: read README.md, "Limits", before using it near live fish.
"""
import sys
from dataclasses import dataclass
from math import exp, log, log10, sqrt

MG_CO2 = 44.0095            # mg per mmol
MG_CACO3 = 50.04345         # mg CaCO3 per meq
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


if __name__ == '__main__':
    {'': show_example, 'what-if': show_what_if, 'event': show_event}[sys.argv[1] if len(sys.argv) > 1 else '']()
