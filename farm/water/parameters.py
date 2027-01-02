"""The water parameters a sample records: a fixed list in code, each with one unit and one basis, so a
value can never be relabelled into another unit (the source's free-text unit, WQ-23) and nitrogen is
always "as N" (WQ-03). The column is named with its unit, as `avg_weight_g` is.

Each parameter declares, once, what the model column, its database check, the form field, the help and
the tables read from it:
- `low`, `high`: the plausible range. These catch a typing slip (pH 25, DO −3, 300 °C: WQ-07); they are
  not limits, which are the owner's per species (WaterLimit). They are a database check per column.
- `decimals`: the precision the column keeps; the column's digits follow from the range.
How long a value says something about the water now is not the code's: it is the user's reference data
(farm/water/freshness.py, farm.WaterFreshness; cross review F10).
The ranges are argued in the bug document (Water chemistry, the plausibility table)."""
from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal

from django.db import models
from django.utils.translation import gettext_lazy as _

# The fieldsets of the record form, in order.
GROUPS = [
    ('oxygen', _('Temperature and oxygen')),
    ('acid', _('Acid–base and CO₂')),
    ('nitrogen', _('Nitrogen')),
    ('other', _('Gas and other')),
]


@dataclass(frozen=True)
class Parameter:
    code: str            # the column and the limit's parameter: temperature_c
    label: str           # the field's label, with its unit and basis: Temperature (°C)
    short: str           # a table's column heading: Temp. (°C)
    decimals: int
    low: Decimal
    high: Decimal
    group: str = ''
    help: str = ''
    measured: bool = True    # False: worked out from other values of the sample (never stored)
    # A worked-out parameter: the codes of the measured values it is worked out from. It is never fresher than the oldest
    # of them (farm/water/freshness.py `derived_until`); a worked-out parameter without them is refused here.
    inputs: tuple = ()
    # Measured values the derivation also reads that deliberately do not count for its freshness, each said why where it
    # is declared. Every other measured value must leave a worked-out value unchanged when it is dropped
    # (farm/tests/test_derived_fresh.py, the drop-each-input guard).
    uncounted: tuple = ()

    @property
    def max_digits(self):
        """The column's digits: the range's integer digits and the decimals."""
        return len(str(int(max(abs(self.low), abs(self.high))))) + self.decimals

    @property
    def step(self):
        return Decimal(1).scaleb(-self.decimals)

    def field(self):
        """The model column: a decimal with the parameter's precision, empty when not measured; said at it too (a pH of
        7.40), in the activity log as on every page (core.audit.spoken)."""
        column = models.DecimalField(self.label, max_digits=self.max_digits, decimal_places=self.decimals,
                                     null=True, blank=True)
        column.said_at = self.decimals
        return column

    def plausible(self, value):
        return self.low <= value <= self.high

    def precise(self, value):
        """Whether a value has at most the parameter's decimals."""
        return value == value.quantize(self.step)


def _parameter(code, label, short, decimals, low, high, group='', help='', measured=True, inputs=(),
               uncounted=()):
    if measured == bool(inputs) or (measured and uncounted):
        raise ValueError(f'{code}: a worked-out parameter declares the inputs its freshness is taken from, a measured '
                         f'one none')
    return Parameter(code, label, short, decimals, Decimal(str(low)), Decimal(str(high)), group, help, measured,
                     tuple(inputs), tuple(uncounted))


MEASURED = [
    _parameter('temperature_c', _('Temperature (°C)'), _('Temp. (°C)'), 1, -3, 40, 'oxygen'),
    _parameter('oxygen_mg_l', _('Dissolved oxygen (mg/L O₂)'), _('O₂ (mg/L)'), 2, 0, 50, 'oxygen',
               _('As the meter or kit reads it. With the temperature, the saturation is worked out when it is not '
                 'entered.')),
    _parameter('oxygen_saturation_pct', _('Oxygen saturation (% of air saturation)'), _('O₂ (%)'), 1, 0, 400,
               'oxygen', _('As an oxygen meter shows it; above 100 % with added oxygen. With the temperature, the mg/L '
                           'is worked out when it is not entered.')),
    _parameter('ph', _('pH (NBS scale)'), _('pH'), 2, 2, 12, 'acid',
               # The K_NH4 panel's decision of 2026-11-10, row 6. The numbers are the core's own factors over 5 to 35 ‰
               # and 0 to 30 °C (farm/tests/test_ph_scale.py holds them to it).
               _('As a pH meter or kit calibrated with NBS/NIST buffers reads it, at the water’s own temperature. A '
                 'total-scale pH (a seawater sensor calibrated with TRIS) reads 0.09 to 0.15 lower in water of 5 to '
                 '35 ‰: typed here as NBS, the NH₃ worked out is 19 to 28 % too low.')),
    _parameter('alkalinity_mg_l', _('Alkalinity (mg/L as CaCO₃)'), _('Alkalinity (mg/L)'), 0, 0, 1000, 'acid',
               # 1 mmol of acid (H⁺) per litre, as NS-EN ISO 9963-1 reports it, is half a mmol of CaCO₃ (100.09 g/mol): 50.04 mg/L.
               _('Total alkalinity, in whole mg/L as CaCO₃. In mmol/L (of H⁺) or meq/L: multiply by 50. In dKH: multiply by 17.85.')),
    _parameter('hardness_mg_l', _('Total hardness (mg/L as CaCO₃)'), _('Hardness (mg/L)'), 0, 0, 10000, 'acid',
               _('Calcium and magnesium together, as CaCO₃. A kit in dGH: multiply by 17.85. With the alkalinity it '
                 'gives the fresh water’s ionic strength when no conductivity is measured.')),
    _parameter('co2_mg_l', _('Carbon dioxide (mg/L free CO₂)'), _('CO₂ (mg/L)'), 1, 0, 200, 'acid',
               _('Free carbon dioxide, from a CO₂ probe or a titration.')),
    _parameter('tan_mg_l', _('Total ammonia nitrogen (mg/L TAN as N)'), _('TAN (mg/L N)'), 3, 0, 100,
               'nitrogen', _('NH₃ and NH₄⁺ together, as nitrogen. A kit that reads NH₄⁺: divide by 1.29; one that '
                             'reads NH₃: divide by 1.22. The toxic NH₃ is worked out from this, the pH and the '
                             'temperature of the same sample.')),
    _parameter('nitrite_n_mg_l', _('Nitrite (mg/L NO₂ as N)'), _('NO₂-N (mg/L)'), 3, 0, 100, 'nitrogen',
               # 46.0055 / 14.0067 = 3.2845 (the water-chemistry audit of 2026-11-19, F7; it said 3.29).
               _('As nitrogen. A kit that reads NO₂⁻: divide by 3.28.')),
    _parameter('nitrate_n_mg_l', _('Nitrate (mg/L NO₃ as N)'), _('NO₃-N (mg/L)'), 1, 0, 1000, 'nitrogen',
               _('As nitrogen. A kit that reads NO₃⁻: divide by 4.43.')),
    _parameter('tgp_pct', _('Total gas pressure (% of barometric pressure)'), _('TGP (%)'), 1, 50, 200, 'other',
               _('From a saturometer (total dissolved gas).')),
    _parameter('salinity_ppt', _('Salinity (‰, g/kg)'), _('Salinity (‰)'), 1, 0, 50, 'other',
               _('PSU is the same number: 0 in fresh water, about 35 in the sea.')),
    _parameter('conductivity_25_us_cm', _('Conductivity at 25 °C (µS/cm, temperature-compensated)'),
               _('EC 25 °C (µS/cm)'), 0, 0, 100000, 'other',
               _('Specific conductance: the meter’s reading compensated to 25 °C (the meter’s temperature compensation '
                 'on, referred to 25 °C, not 20 °C). A reading at the water’s own temperature is not this value. In '
                 'fresh water the ionic strength is taken from it (Russell 1976).')),
    _parameter('turbidity_ntu', _('Turbidity (NTU)'), _('Turbidity (NTU)'), 1, 0, 4000, 'other'),
    # Optional, and nothing changes without it (the independent check of 2026-11-09, hypothesis 12a; owner 2026-11-10;
    # chemcore/findings/phosphate.md). Stored as P; where it is typed its unit is chosen (PO4_PER_P below; the
    # independent review of 2026-11-16, R3: a PO₄ reading typed as P was taken by every dose). 3.07: PO₄ over P.
    _parameter('phosphate_p_mg_l', _('Phosphate (mg/L PO₄ as P)'), _('PO₄-P (mg/L)'), 2, 0, 100, 'other',
               _('Orthophosphate. Choose its unit beside it: a kit that reads PO₄³⁻ shows 3.07 times the number as P '
                 '(PO₄-P). A PO₄ reading entered as P counts 3.07 times too much phosphate, and every recipe and dose '
                 'worked out with it is wrong. Phosphate is part of the alkalinity a titration measures: with it the '
                 'calculator and a unit’s chart count its buffer in the DIC, in the water’s own CO₂ and in what a '
                 'dose or a stripping does. The judged CO₂ never falls because of it. Empty: not counted, as before.')),
]

# Worked out on read from the same sample (farm/water/chemistry.py), never stored. NH₃-N takes limits;
# NH₄-N is shown only. Their range is TAN's. Their inputs: the TAN, the pH and the temperature of the sample (or of the
# fresh sensor values a sensor's TAN is worked out with) and the salinity found for it (farm/water/read.py `_ammonia`).
# The ionic-strength inputs (alkalinity, conductivity at 25 °C, hardness) only move the best estimate, never below
# the safe-side basis, and are not counted (the coordinator's decision of 2026-11-26): `uncounted`.
AMMONIA_INPUTS = ('tan_mg_l', 'ph', 'temperature_c', 'salinity_ppt')
AMMONIA_UNCOUNTED = ('alkalinity_mg_l', 'conductivity_25_us_cm', 'hardness_mg_l')
# What a stored sample must hold itself for its ammonia to give a value: the salinity may be found at its point or be
# fresh water's 0, the others never come from elsewhere (farm/water/read.py OWN_INPUTS: the derivation's check and the
# look-back's filter are both built from this).
AMMONIA_OWN = ('tan_mg_l', 'ph', 'temperature_c')
NH3_N = _parameter('nh3_n_mg_l', _('Un-ionised ammonia (mg/L NH₃ as N)'), _('NH₃-N (mg/L)'), 4, 0, 100,
                   measured=False, inputs=AMMONIA_INPUTS, uncounted=AMMONIA_UNCOUNTED)
NH4_N = _parameter('nh4_n_mg_l', _('Ammonium (mg/L NH₄⁺ as N)'), _('NH₄-N (mg/L)'), 3, 0, 100, measured=False,
                   inputs=AMMONIA_INPUTS, uncounted=AMMONIA_UNCOUNTED)

BY_CODE = {parameter.code: parameter for parameter in (*MEASURED, NH3_N, NH4_N)}
# The CO₂ of a water nobody measured it in, as the calculator works it out (farm/water/worked_co2.py): judged by the carbon
# dioxide's own limit, kept fresh by its hours and moved by its deadband (`limit_code`). Apart from BY_CODE: it is no column, no
# limit can be set on it, and a measured CO₂ is never mixed with it.
CO2 = 'co2_mg_l'
CO2_CALC = _parameter('co2_calc_mg_l', _('Carbon dioxide, calculated (mg/L CO₂)'), _('CO₂ calc. (mg/L)'), 1, 0, 200,
                      measured=False, inputs=('ph', 'alkalinity_mg_l', 'temperature_c', 'salinity_ppt'),
                      uncounted=('conductivity_25_us_cm', 'hardness_mg_l', 'phosphate_p_mg_l'))
# Every quantity a value, an alarm or a reason may be of.
NAMED = {**BY_CODE, CO2_CALC.code: CO2_CALC}
# The worked-out parameters, each never fresher than its oldest input (`inputs`).
DERIVED = tuple(parameter.code for parameter in BY_CODE.values() if not parameter.measured)
COLUMNS = [parameter.code for parameter in MEASURED]
# What a limit can be set on: every measured parameter, and the toxic ammonia worked out from TAN.
LIMITED = [*MEASURED, NH3_N]
LIMIT_CHOICES = [(parameter.code, parameter.label) for parameter in LIMITED]
# {limited code: the calculator's field} of the limits a chart draws a border at ("critical above", in the DIC and
# alkalinity plane): a border at 0 is none, every water is above it (the core refuses it), so "critical above" 0 is
# refused for them (WaterLimit.clean) and one stored before is not drawn, said so (calculation.limit_offers; WAT-5).
BORDERS = {'nh3_n_mg_l': 'nh3_n_limit_mg_l', 'co2_mg_l': 'co2_limit_mg_l'}

TEMPERATURE, SALINITY, PH, TAN = 'temperature_c', 'salinity_ppt', 'ph', 'tan_mg_l'
OXYGEN_MG_L, OXYGEN_PCT = 'oxygen_mg_l', 'oxygen_saturation_pct'
# One quantity in two units: a limit row on either judges it (the oxygen: mg/L and % of air saturation are one reading,
# farm/water/read.py), so a value of one with no row of its own is not "unjudged" while the other has one.
SAME_QUANTITY = {OXYGEN_MG_L: OXYGEN_PCT, OXYGEN_PCT: OXYGEN_MG_L}


def get(code):
    return NAMED[code]


def limit_code(code):
    """The parameter whose limit, hours and deadband a quantity takes: the measured CO₂'s for the calculated one, else its own."""
    return CO2 if code == CO2_CALC.code else code


# ---- the phosphate's unit ---------------------------------------------------------------------------------------
# A phosphate is stored, shown and worked out as phosphorus (PO₄-P, mg/L as P). A kit or a laboratory may report it as
# phosphate (mg/L PO₄): the same water is PO4_PER_P times the number. Where a phosphate is typed its unit is chosen and
# a value as PO₄ is put on P HERE, the one place, by the molar masses: P 30.973762 (the core's, chemcore MG_P_PER_MMOL;
# farm/tests/test_phosphate_unit.py holds the two together) and PO₄ 94.9714 (P and four O of 15.9994). A unit
# conversion of an input, not chemistry: the core takes P only.
PHOSPHATE = 'phosphate_p_mg_l'
AS_P, AS_PO4 = 'p', 'po4'
P_G_PER_MOL = Decimal('30.973762')
PO4_G_PER_MOL = Decimal('94.9714')
PO4_PER_P = PO4_G_PER_MOL / P_G_PER_MOL          # 3.0662...: "3.07" in the words
# The most a phosphate may be as PO₄: the last value at the column's precision that is at most the phosphorus's range
# as P (306.61: 306.62 is 100.00037 as P). THE bound of every door where a phosphate is typed as PO₄ (the sample, the
# round, the calculator: `phosphate_in_range`) and the number their one sentence says (messages.phosphate_range; the
# verification of 2026-11-18, V-F: the sample door rounded first and stored 306.62 and 306.63 as 100.00, the
# calculator refused 306.62 saying "up to 306.62").
PO4_HIGH = (BY_CODE[PHOSPHATE].high * PO4_PER_P).quantize(BY_CODE[PHOSPHATE].step, rounding=ROUND_DOWN)
# What the database holds a sample's entry and its stored P together by (farm.models.water: the check
# chk_water_measurements_phosphate_unit): per unit, the factor at seven decimals (its error is under 0.000002 mg/L as P
# over the range), and half a step of the column, the rounding of the stored P, with a hundredth of a step to spare.
PER_P_CHECKED = {AS_PO4: PO4_PER_P.quantize(Decimal('0.0000001'))}
P_ROUNDING = BY_CODE[PHOSPHATE].step * Decimal('0.51')


def phosphate_as_p(value, unit):
    """A phosphate typed in `unit` (AS_P, AS_PO4) as mg/L of phosphorus, not rounded; KeyError for another unit."""
    return {AS_P: lambda: value, AS_PO4: lambda: value / PO4_PER_P}[unit]()


def phosphate_in_range(value, unit):
    """Whether a phosphate typed in `unit` is inside the phosphorus's range: as P the parameter's own, as PO₄ from 0
    to PO4_HIGH (the same range, said in the unit it was typed in, so no rounding moves the bound)."""
    if unit == AS_P:
        return BY_CODE[PHOSPHATE].plausible(value)
    return {AS_PO4: lambda: 0 <= value <= PO4_HIGH}[unit]()


def phosphate_as_po4(value):
    """A phosphate as P (mg/L) as mg/L of PO₄, not rounded: what a page says beside the P."""
    return value * PO4_PER_P


def in_group(key):
    return [parameter for parameter in MEASURED if parameter.group == key]
