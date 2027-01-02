"""Water chemistry: the samples people take (Operations › Water chemistry) and the owner's limits per
species (Setup › Reference data › Water limits). Which parameters there are, with their units and
plausible ranges, is farm/water/parameters.py; how a value is judged is farm/water/evaluate.py, on read;
where a sample was taken is its sampling point (farm/models/water_point.py)."""
from decimal import Decimal
from functools import reduce
from operator import or_

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Round
from django.utils.formats import number_format
from django.utils.translation import gettext, gettext_lazy as _, ngettext, pgettext_lazy

from core.dates import day_name, moment_name
from core.models import ActiveManager, AuditedModel, SealedManager

from ..water import parameters
from ..water.evaluate import ALEVINS, ANY_WATER, EGGS, EGGS_ALEVINS
from ..water.freshness import FRESH_HOURS_BOUNDS, SAMPLE_DAYS_BOUNDS
from ..water.parameters import COLUMNS, LIMIT_CHOICES, LIMITED, MEASURED
from .feed import MAX_WEIGHT_G, WEIGHT_BAND_MESSAGE
from .species import Species
from .tank import WaterType
from .water_point import SamplingPoint, live_owner, local_time


class Source(models.TextChoices):
    MANUAL = 'manual', _('Meter or test kit')
    LAB = 'lab', _('Laboratory')


class PhScale(models.TextChoices):
    """The scales a pH may be measured on besides NBS (the core's codes, chemcore/core/src/scale.rs). A sample's `ph` is
    always on the NBS scale; one measured on another scale is put on it when it is written (farm/water/services.py) and
    keeps what was measured beside it (`ph_scale`, `ph_as_measured`, `ph_converted_formula`)."""
    TOTAL = 'total', _('Total scale (calibrated with TRIS)')
    SWS = 'sws', _('Seawater scale (SWS)')
    FREE = 'free', _('Free scale')


# The scale a pH is on unless said otherwise: as a meter calibrated with NBS/NIST buffers reads it. With the others, the
# choices of every place a pH's scale is said: a typed pH's (farm/forms/water.py) and a sensor pH channel's
# (sensors.Channel.ph_scale).
NBS = 'nbs'
PH_SCALE_CHOICES = [(NBS, _('NBS (a meter calibrated with NBS/NIST buffers)')), *PhScale.choices]


# The least salinity (‰) a pH on another scale than NBS is taken for: sea water, the core's SEA_FROM
# (farm/tests/test_ph_scale.py holds the two together).
PH_SCALE_SALINITY = 5
PH_SCALE_COLUMNS = ['ph_scale', 'ph_as_measured', 'ph_converted_formula']


class PhosphateUnit(models.TextChoices):
    """The units a phosphate may be entered in besides phosphorus (PO₄-P, mg/L as P). A sample's `phosphate_p_mg_l` is
    always as P; one entered as PO₄ is put on P when it is written (farm/water/services.py, by the molar masses of
    farm/water/parameters.py) and keeps what was entered beside it (`phosphate_unit`, `phosphate_as_measured`)."""
    PO4 = parameters.AS_PO4, _('as PO₄ (mg/L of phosphate)')


PHOSPHATE_UNIT_COLUMNS = ['phosphate_unit', 'phosphate_as_measured']


# The samples of live points of live owners. A deleted unit, system or piece of equipment keeps its points, and
# a point its samples, out of sight, and they come back with the owner when it is restored (core.softdelete:
# the links keep them, DO_NOTHING).
LIVE_POINT = Q(point__is_deleted=False) & live_owner('point__')


class SampleManager(ActiveManager):
    """Live samples of live points of live owners (LIVE_POINT); a voided sample is out, as a deleted record is."""

    def get_queryset(self):
        return super().get_queryset().filter(LIVE_POINT)


def _any(conditions):
    return reduce(or_, conditions)


def _sample_checks():
    checks = [
        models.CheckConstraint(condition=_any(Q(**{f'{column}__isnull': False}) for column in COLUMNS),
                               name='chk_water_measurements_any_value',
                               violation_error_message=_('Enter at least one value.')),
        models.CheckConstraint(condition=Q(source__in=Source.values), name='chk_water_measurements_source'),
        models.CheckConstraint(condition=Q(is_deleted=True, void_reason__gt='') | Q(is_deleted=False, void_reason=''),
                               name='chk_water_measurements_void_reason'),
    ]
    for parameter in MEASURED:
        column = parameter.code
        checks.append(models.CheckConstraint(
            condition=Q(**{f'{column}__isnull': True}) | Q(**{f'{column}__gte': parameter.low,
                                                              f'{column}__lte': parameter.high}),
            name=f'chk_water_measurements_{column}'))
    ph = parameters.get('ph')
    checks.append(models.CheckConstraint(
        # A pH measured on another scale: its scale, what was measured (in the pH's range), the formula it was converted
        # by, the NBS pH and the temperature and salinity the conversion took, in sea water; or none of them (NBS).
        condition=(Q(ph_scale='', ph_as_measured__isnull=True, ph_converted_formula__isnull=True)
                   | Q(ph_scale__in=PhScale.values, ph_as_measured__isnull=False, ph_as_measured__gte=ph.low,
                       ph_as_measured__lte=ph.high, ph_converted_formula__isnull=False, ph__isnull=False,
                       temperature_c__isnull=False, salinity_ppt__isnull=False,
                       salinity_ppt__gte=PH_SCALE_SALINITY)),
        name='chk_water_measurements_ph_scale'))
    checks.append(models.CheckConstraint(
        # A phosphate entered in another unit: its unit, what was entered and the phosphorus stored; or none of them (P).
        # The two numbers agree: what was entered, put on P by its unit's factor, is the stored P within its rounding
        # (parameters.PER_P_CHECKED, P_ROUNDING; the verification of 2026-11-18, V-F: 15.35 as PO₄ stood beside 99).
        condition=(Q(phosphate_unit='', phosphate_as_measured__isnull=True)
                   | _any(Q(phosphate_unit=unit, phosphate_as_measured__isnull=False, phosphate_as_measured__gte=0,
                            phosphate_p_mg_l__isnull=False,
                            phosphate_p_mg_l__gte=F('phosphate_as_measured') / factor - parameters.P_ROUNDING,
                            phosphate_p_mg_l__lte=F('phosphate_as_measured') / factor + parameters.P_ROUNDING)
                          for unit, factor in parameters.PER_P_CHECKED.items() if unit in PhosphateUnit.values)),
        name='chk_water_measurements_phosphate_unit'))
    oxygen = Q(oxygen_mg_l__isnull=False) | Q(oxygen_saturation_pct__isnull=False)
    for code, prefix in BASIS.items():
        parameter = parameters.get(code)
        value, source = BASIS_VALUE[code], f'{prefix}_source'
        checks.append(models.CheckConstraint(
            # a basis only beside an oxygen and never beside the sample's own value; its source with it, and in range
            condition=(Q(**{f'{value}__isnull': True, source: '', f'{prefix}_channel__isnull': True,
                            f'{prefix}_at__isnull': True, f'{BASIS_SAMPLE[code]}__isnull': True})
                       | (oxygen & Q(**{f'{code}__isnull': True, f'{value}__gte': parameter.low,
                                        f'{value}__lte': parameter.high}) & ~Q(**{source: ''}))),
            name=f'chk_water_measurements_{prefix}'))
    return checks


# What an oxygen entered without its own temperature or salinity is worked out with (second cross review, finding 1):
# the PROVENANCE of the conversion, never a measurement of the sample: read only by the oxygen's conversion
# (farm/water/read.py), never as the point's temperature or salinity.
BASIS = {parameters.TEMPERATURE: 'oxygen_basis_temperature', parameters.SALINITY: 'oxygen_basis_salinity'}
BASIS_VALUE = {parameters.TEMPERATURE: 'oxygen_basis_temperature_c', parameters.SALINITY: 'oxygen_basis_salinity_ppt'}
# The sample a basis is of (a manual or a laboratory value, or the salinity of a conductivity typed in it): when it is
# voided, the oxygen is worked out again without it (farm/water/read.py `voided_bases`; WAT-1). Empty for a sensor's
# value and fresh water's 0, and in the rows written before 2026-12-27, whose sample is found by its time and value.
# An id, not a foreign key: the table is a hypertable.
BASIS_SAMPLE = {code: f'{prefix}_sample' for code, prefix in BASIS.items()}
BASIS_COLUMNS = [*BASIS_VALUE.values(),
                 *(f'{prefix}_{part}' for prefix in BASIS.values() for part in ('source', 'channel', 'at'))]


class BasisSource(models.TextChoices):
    """Where a basis came from: the origins of the water's latest values (read.Origin), or fresh water's 0."""
    MANUAL = 'manual', _('manual')
    LAB = 'lab', _('lab')
    SENSOR = 'sensor', _('sensor')
    SYSTEM_SENSOR = 'system_sensor', _('system sensor')
    FRESH_WATER = 'fresh_water', _('fresh water')
    # PSS-78 of the conductivity at 25 °C typed with the sample or fresh at its point (review 6 of water-owner-keys, R6-3)
    CONDUCTIVITY = 'conductivity', _('conductivity (PSS-78)')


class WaterMeasurement(AuditedModel):
    """A water sample: what a person measured at one sampling point (a place on a unit, on a system's loop or
    on a piece of equipment) at one moment, with a typed column per parameter (empty when not measured). Source
    table: farm.water_quality_measurements.

    One row per sample (wide), not per parameter: each column keeps its own unit, precision and plausible
    range (a database check), and the values worked out from a sample, the un-ionised ammonia and the
    oxygen saturation, need its pH, temperature and salinity of the same moment (farm/water/chemistry.py).
    The source kept the values in a JSONB bag with no basis and no bounds (WQ-03, WQ-07). Nothing about
    the sample's status is stored: it is judged on read against the limits as they are (WQ-21). The fish
    it concerns are not stored either: they are the stock ledger's on that day.

    Never edited: a sample is voided (its soft delete, with a reason) and entered again (`replaces`), as a stock
    operation is. created_by is who recorded it (never a value from the form, WQ-11). The only writer is
    farm/water/services.py.

    The unit, the system or the equipment a sample belongs to is not stored on it: it is the point's owner
    (`point.owner`), so the two can never disagree (the source kept a column for each of a tank, a pond, an
    equipment and a system, WQ-48). A sample has exactly one point, a required foreign key.

    The table is a TimescaleDB hypertable on `measured_at` (migration 0014), so its primary key in the
    database is (id, measured_at) while the model keeps `id`. That has rules:
    - every unique constraint includes `measured_at` (the form's key below does);
    - no foreign key points at this table;
    - an update by id alone (a void) looks in every chunk: cheap at a farm's volume."""

    Source = Source
    withdrawals_worked_out = ()         # what this sample made known of medicine withdrawals, said after its save (never stored here)

    # A point keeps its samples (they come back with it, and with its owner): DO_NOTHING, read by SampleManager.
    # No index of its own: the one on (point, -measured_at) serves it.
    point = models.ForeignKey(SamplingPoint, on_delete=models.DO_NOTHING, related_name='samples', db_index=False,
                              verbose_name=_('Sampling point'))
    measured_at = models.DateTimeField(_('Measured at'))
    source = models.CharField(_('Source'), max_length=10, choices=Source.choices)
    temperature_c = parameters.get('temperature_c').field()
    oxygen_mg_l = parameters.get('oxygen_mg_l').field()
    oxygen_saturation_pct = parameters.get('oxygen_saturation_pct').field()
    ph = parameters.get('ph').field()
    alkalinity_mg_l = parameters.get('alkalinity_mg_l').field()
    hardness_mg_l = parameters.get('hardness_mg_l').field()
    co2_mg_l = parameters.get('co2_mg_l').field()
    tan_mg_l = parameters.get('tan_mg_l').field()
    nitrite_n_mg_l = parameters.get('nitrite_n_mg_l').field()
    nitrate_n_mg_l = parameters.get('nitrate_n_mg_l').field()
    tgp_pct = parameters.get('tgp_pct').field()
    salinity_ppt = parameters.get('salinity_ppt').field()
    conductivity_25_us_cm = parameters.get('conductivity_25_us_cm').field()
    turbidity_ntu = parameters.get('turbidity_ntu').field()
    phosphate_p_mg_l = parameters.get('phosphate_p_mg_l').field()
    # The provenance of an oxygen entered without its own temperature or salinity (BASIS): the value the server found
    # fresh at the sample's point and time when it was written (farm/water/read.oxygen_basis), where it came from (the
    # sensor's channel, or the time of the sample it was), and when it was measured; never a measurement of this sample.
    oxygen_basis_temperature_c = models.DecimalField(
        _('Temperature the oxygen is worked out with (°C)'), max_digits=parameters.get('temperature_c').max_digits,
        decimal_places=parameters.get('temperature_c').decimals, null=True, blank=True)
    oxygen_basis_temperature_source = models.CharField(_('Source of the oxygen’s temperature'), max_length=20, blank=True,
                                                       choices=BasisSource.choices)
    oxygen_basis_temperature_channel = models.PositiveIntegerField(_('Sensor channel of the oxygen’s temperature'), null=True, blank=True)
    oxygen_basis_temperature_at = models.DateTimeField(_('When the oxygen’s temperature was measured'), null=True, blank=True)
    oxygen_basis_temperature_sample = models.UUIDField(_('Sample of the oxygen’s temperature'), null=True, blank=True)
    oxygen_basis_salinity_ppt = models.DecimalField(
        _('Salinity the oxygen is worked out with (‰)'), max_digits=parameters.get('salinity_ppt').max_digits,
        decimal_places=parameters.get('salinity_ppt').decimals, null=True, blank=True)
    oxygen_basis_salinity_source = models.CharField(_('Source of the oxygen’s salinity'), max_length=20, blank=True,
                                                    choices=BasisSource.choices)
    oxygen_basis_salinity_channel = models.PositiveIntegerField(_('Sensor channel of the oxygen’s salinity'), null=True, blank=True)
    oxygen_basis_salinity_at = models.DateTimeField(_('When the oxygen’s salinity was measured'), null=True, blank=True)
    oxygen_basis_salinity_sample = models.UUIDField(_('Sample of the oxygen’s salinity'), null=True, blank=True)
    # The provenance of a pH measured on another scale than NBS (PhScale): `ph` holds it on the NBS scale, as every pH
    # is stored, shown and judged; these keep the scale, the value as measured and the formula version the conversion
    # was made by (with the sample's own temperature and salinity), so nothing is converted out of sight. Empty for a
    # pH read on the NBS scale.
    ph_scale = models.CharField(_('Scale the pH was measured on'), max_length=5, blank=True, choices=PhScale.choices)
    ph_as_measured = models.DecimalField(
        _('pH as measured, on its own scale'), max_digits=parameters.get('ph').max_digits,
        decimal_places=parameters.get('ph').decimals, null=True, blank=True)
    ph_converted_formula = models.PositiveSmallIntegerField(_('Formula the pH was put on the NBS scale by'), null=True,
                                                            blank=True)
    # The provenance of a phosphate entered in another unit than P (PhosphateUnit): `phosphate_p_mg_l` holds it as
    # phosphorus, as every phosphate is stored, shown and worked out; these keep the unit and the value as entered, so
    # nothing is converted out of sight (the independent review of 2026-11-16, R3). Empty for a phosphate entered as P.
    phosphate_unit = models.CharField(_('Unit the phosphate was entered in'), max_length=3, blank=True,
                                      choices=PhosphateUnit.choices)
    phosphate_as_measured = models.DecimalField(
        _('Phosphate as entered, in its own unit'), max_digits=parameters.get('phosphate_p_mg_l').max_digits,
        decimal_places=parameters.get('phosphate_p_mg_l').decimals, null=True, blank=True)
    notes = models.CharField(_('Notes'), max_length=500, blank=True)
    void_reason = models.CharField(_('Reason for voiding'), max_length=500, blank=True)
    # Entered again in place of another sample, corrected (`services.record`'s `replaces`, once), as a stock operation and a
    # treatment are; its id, since no foreign key points at a hypertable.
    replaces = models.UUIDField(_('Entered again in place of'), null=True, blank=True, editable=False)

    objects = SampleManager()
    all_objects = SealedManager()

    class Meta:
        db_table = 'water_measurements'
        ordering = ['-measured_at', '-created_at']
        verbose_name = _('water sample')
        verbose_name_plural = _('water samples')
        constraints = [
            *_sample_checks(),
        ]
        indexes = [models.Index(fields=['point', '-measured_at'], name='water_meas_point_time_idx'),
                   models.Index(fields=['replaces'], condition=Q(replaces__isnull=False), name='water_meas_replaces_idx')]

    def __str__(self):
        return f'{self.point} · {moment_name(local_time(self.measured_at, self.point))}'

    def values(self):
        """{code: value} of the parameters measured."""
        return {code: getattr(self, code) for code in COLUMNS if getattr(self, code) is not None}


# ---- limits ----------------------------------------------------------------------------------------------
BOUNDS = ['critical_low', 'warning_low', 'warning_high', 'critical_high']   # in the order they must go up
# A limit row for any water (ANY_WATER, farm.water.evaluate), or for one water type: a stored value, so one
# unique constraint keeps one live row per species, parameter and water type.
WATER_CHOICES = [(ANY_WATER, _('Any water')), *WaterType.choices]
ORDER_MESSAGE = _('The bounds go up: critical below ≤ warning below ≤ warning above ≤ critical above.')


class FishStage(models.TextChoices):
    """The life stage a limit row is for; '' (every fish of the species) is the species' own row. Eggs and alevins are known by what the
    batch was stocked as and its first feeding, the others by the weights of the row itself, which the farm sets (farm/water/stages.py)."""
    EGGS = EGGS, _('Eggs')
    ALEVINS = ALEVINS, _('Alevins (yolk sac)')
    FRY = 'fry', _('Fry')
    PARR = 'parr', _('Parr')
    SMOLT = 'smolt', _('Smolt and post-smolt')
    ONGROWING = 'ongrowing', _('On-growing')


WEIGHED_STAGES = [stage.value for stage in FishStage if stage.value not in EGGS_ALEVINS]
WEIGHTS_MESSAGE = _('Give the weight from, the weight to, or both: the fish of this stage are known by their weight.')
NO_WEIGHTS_MESSAGE = _('Only for fry and older: eggs, alevins and every fish of the species have no weight here.')


def _bound_checks():
    """Each bound inside its parameter's plausible range and at its precision (WQ-22); the bounds in order."""
    checks = []
    for bound in BOUNDS:
        fits = _any(Q(parameter=parameter.code, **{f'{bound}__gte': parameter.low, f'{bound}__lte': parameter.high},
                      **{bound: Round(F(bound), parameter.decimals)})
                    for parameter in LIMITED)
        checks.append(models.CheckConstraint(condition=Q(**{f'{bound}__isnull': True}) | fits,
                                             name=f'chk_water_limits_{bound}'))
    ordered = Q()
    for index, lower in enumerate(BOUNDS):
        for upper in BOUNDS[index + 1:]:
            ordered &= (Q(**{f'{lower}__isnull': True}) | Q(**{f'{upper}__isnull': True})
                        | Q(**{f'{lower}__lte': F(upper)}))
    checks.append(models.CheckConstraint(condition=ordered, name='chk_water_limits_order',
                                         violation_error_message=ORDER_MESSAGE))
    return checks


class WaterFreshness(AuditedModel):
    """How long a value of a water parameter says something about the water now (hours), one row per parameter: an older
    value is shown stale, never OK, and never clears an alarm. The user's reference data (alarm plan §7c, cross review
    F10), seeded by migration 0037 with the values the code held; changed, never added or deleted (the database refuses
    both, farm 0051; a reader never makes one again: farm/water/freshness.py). Read once per page and per alarm pass.

    `sample_days`: how often the farm samples the parameter (farm/water/due.py: the places the water round lists as waiting); empty,
    nobody is reminded of it, and always so for a worked-out value. Seeded by migration 0093 for the temperature and the oxygen
    alone, every day. `ask_change`: how far from the last value at its point a value typed is asked about, in the parameter's unit
    (farm/water/unusual.py); empty, never. Seeded by migration 0094, wide. `ask_below`: under what value one typed is asked about,
    whatever the last one was, as a number in another unit looks (2 mmol/L of alkalinity typed as 2 mg/L); empty, never. Seeded by
    migration 0101 for the alkalinity alone."""

    parameter = models.CharField(_('Parameter'), max_length=30, choices=[(each.code, each.label)
                                                                         for each in parameters.BY_CODE.values()], editable=False)
    fresh_hours = models.PositiveIntegerField(_('Fresh for (hours)'))
    sample_days = models.PositiveSmallIntegerField(_('Sampled every (days)'), null=True, blank=True)
    ask_change = models.DecimalField(_('Ask about a change of more than'), max_digits=8, decimal_places=2, null=True, blank=True)
    ask_below = models.DecimalField(_('Ask about a value below'), max_digits=8, decimal_places=2, null=True, blank=True)

    class Meta:
        db_table = 'water_freshness'
        ordering = ['parameter']
        verbose_name = _('water freshness')
        verbose_name_plural = _('water freshness')
        constraints = [
            models.UniqueConstraint(fields=['parameter'], name='uq_water_freshness_parameter'),
            models.CheckConstraint(condition=Q(fresh_hours__gte=FRESH_HOURS_BOUNDS[0],
                                               fresh_hours__lte=FRESH_HOURS_BOUNDS[1]),
                                   name='chk_water_freshness_hours',
                                   violation_error_message=_('From 1 hour to a year (8760 hours).')),
            models.CheckConstraint(condition=Q(sample_days__isnull=True) | Q(sample_days__gte=SAMPLE_DAYS_BOUNDS[0],
                                                                             sample_days__lte=SAMPLE_DAYS_BOUNDS[1]),
                                   name='chk_water_freshness_sample_days',
                                   violation_error_message=_('From 1 day to a year (365 days).')),
            models.CheckConstraint(condition=Q(ask_change__isnull=True) | Q(ask_change__gt=0), name='chk_water_freshness_ask_change',
                                   violation_error_message=_('More than 0.')),
            models.CheckConstraint(condition=Q(ask_below__isnull=True) | Q(ask_below__gt=0), name='chk_water_freshness_ask_below',
                                   violation_error_message=_('More than 0.')),
            models.CheckConstraint(condition=Q(is_deleted=False), name='chk_water_freshness_kept'),
        ]

    def __str__(self):
        return str(self.get_parameter_display())


class WaterLimit(AuditedModel):
    """The water a species is kept in: for one parameter, the bounds outside which a value is a warning
    and outside which it is critical, per water type or for any water, with where the values come from.
    Source table: the limit columns of farm.water_quality_parameter_configs and their speciesLimits JSON,
    which nothing wrote or read (WQ-01).

    The unit is the parameter's (farm/water/parameters.py), never a field of its own (WQ-23). Any bound
    may be left open; the ones given go up: critical below ≤ warning below ≤ warning above ≤ critical
    above (WQ-22). None is seeded: the source's seed judged a freshwater hatchery by sea-water salmon limits
    (WQ-24). One live row per species, parameter, water type and life stage; a row for the unit's water type wins over
    the row for any water, a row for the stage of the fish over the species' own, which has none (farm/water/evaluate.py
    Limits.judging). A row for fry or older says from which weight up to, not including, which it counts."""

    species = models.ForeignKey(Species, on_delete=models.CASCADE, related_name='water_limits',
                                verbose_name=pgettext_lazy('singular', 'Species'))
    parameter = models.CharField(_('Parameter'), max_length=30, choices=LIMIT_CHOICES)
    water_type = models.CharField(_('Water type'), max_length=20, choices=WATER_CHOICES, default=ANY_WATER)
    stage = models.CharField(_('Life stage'), max_length=20, choices=FishStage.choices, blank=True, default='')
    min_weight_g = models.DecimalField(_('From weight (g)'), max_digits=10, decimal_places=2, null=True, blank=True,
                                       validators=[MinValueValidator(0), MaxValueValidator(MAX_WEIGHT_G)])
    max_weight_g = models.DecimalField(_('Up to weight (g)'), max_digits=10, decimal_places=2, null=True, blank=True,
                                       validators=[MinValueValidator(Decimal('0.01')), MaxValueValidator(MAX_WEIGHT_G)])
    critical_low = models.DecimalField(_('Critical below'), max_digits=10, decimal_places=4, null=True, blank=True)
    warning_low = models.DecimalField(_('Warning below'), max_digits=10, decimal_places=4, null=True, blank=True)
    warning_high = models.DecimalField(_('Warning above'), max_digits=10, decimal_places=4, null=True, blank=True)
    critical_high = models.DecimalField(_('Critical above'), max_digits=10, decimal_places=4, null=True, blank=True)
    reference = models.CharField(_('Source of the values'), max_length=300, blank=True)

    class Meta:
        db_table = 'water_limits'
        ordering = ['species__common_name', 'parameter', 'water_type', F('min_weight_g').asc(nulls_first=True), 'stage']
        verbose_name = _('water limit')
        verbose_name_plural = _('water limits')
        constraints = [
            models.UniqueConstraint(
                fields=['species', 'parameter', 'water_type', 'stage'], condition=Q(is_deleted=False),
                name='uq_water_limits_live',
                violation_error_message=_('This species already has limits for this parameter, water type and life stage.')),
            models.CheckConstraint(condition=Q(stage__in=['', *FishStage.values]), name='chk_water_limits_stage'),
            models.CheckConstraint(
                condition=(Q(stage__in=WEIGHED_STAGES) & (Q(min_weight_g__isnull=False) | Q(max_weight_g__isnull=False)))
                | (~Q(stage__in=WEIGHED_STAGES) & Q(min_weight_g__isnull=True, max_weight_g__isnull=True)),
                name='chk_water_limits_stage_weights', violation_error_message=WEIGHTS_MESSAGE),
            models.CheckConstraint(condition=(Q(min_weight_g__isnull=True) | Q(min_weight_g__gte=0, min_weight_g__lte=MAX_WEIGHT_G))
                                   & (Q(max_weight_g__isnull=True) | Q(max_weight_g__gte=Decimal('0.01'), max_weight_g__lte=MAX_WEIGHT_G))
                                   & (Q(min_weight_g__isnull=True) | Q(max_weight_g__isnull=True) | Q(min_weight_g__lt=F('max_weight_g'))),
                                   name='chk_water_limits_weights', violation_error_message=WEIGHT_BAND_MESSAGE),
            models.CheckConstraint(condition=Q(parameter__in=[code for code, _label in LIMIT_CHOICES]),
                                   name='chk_water_limits_parameter'),
            models.CheckConstraint(condition=Q(water_type__in=[value for value, _label in WATER_CHOICES]),
                                   name='chk_water_limits_water_type'),
            models.CheckConstraint(condition=_any(Q(**{f'{bound}__isnull': False}) for bound in BOUNDS),
                                   name='chk_water_limits_any_bound',
                                   violation_error_message=_('Give at least one bound.')),
            *_bound_checks(),
        ]

    def __str__(self):
        said = f'{self.species} · {self.get_parameter_display()} · {self.get_water_type_display()}'
        return f'{said} · {self.stage_said}' if self.stage else said

    @property
    def stage_said(self):
        """'Eggs', 'Fry · 0.2–5 g', 'On-growing · ≥ 1000 g', 'Fry · < 5 g': the fish it is for; '' for every fish of the species."""
        low, high = (None if each is None else number_format(each.normalize())
                     for each in (self.min_weight_g, self.max_weight_g))
        weights = f'{low}–{high} g' if low and high else f'≥ {low} g' if low else f'< {high} g' if high else ''
        return ' · '.join(each for each in (str(self.get_stage_display()), weights) if each)

    @property
    def measure(self):
        return parameters.get(self.parameter)

    def _stage_errors(self):
        weights = [name for name in ('min_weight_g', 'max_weight_g') if getattr(self, name) is not None]
        if self.stage not in WEIGHED_STAGES:
            return {name: NO_WEIGHTS_MESSAGE for name in weights}
        if not weights:
            return {'min_weight_g': WEIGHTS_MESSAGE}
        if len(weights) == 2 and self.min_weight_g >= self.max_weight_g:
            return {'max_weight_g': WEIGHT_BAND_MESSAGE}
        return {}

    def clean(self):
        """The rules of the checks, with the message on the bound or the weight to change."""
        errors = self._stage_errors()
        if self.parameter not in parameters.BY_CODE:
            if errors:
                raise ValidationError(errors)
            return
        measure = self.measure
        for bound in BOUNDS:
            value = getattr(self, bound)
            if value is None:
                continue
            if not measure.plausible(value):
                errors[bound] = gettext('Between %(low)s and %(high)s for this parameter.') % {
                    'low': measure.low, 'high': measure.high}
            elif not measure.precise(value):
                errors[bound] = ngettext('At most %(decimals)d decimal for this parameter.',
                                         'At most %(decimals)d decimals for this parameter.', measure.decimals) % {
                    'decimals': measure.decimals}
            elif bound == 'critical_high' and value == 0 and self.parameter in parameters.BORDERS:
                errors[bound] = gettext('Above 0: every water would be critical, and the chart cannot draw a '
                                        'border at 0.')
        given = [bound for bound in BOUNDS if getattr(self, bound) is not None and bound not in errors]
        for index, upper in enumerate(given):
            if any(getattr(self, lower) > getattr(self, upper) for lower in given[:index]):
                errors[upper] = ORDER_MESSAGE
        if errors:
            raise ValidationError(errors)


class ProbeDayHow(models.TextChoices):
    CLOSED = 'closed', _('Closed by the daily job')
    BACKFILLED = 'backfilled', _('Backfilled')
    CORRECTED = 'corrected', _('Corrected')


class ProbeDay(models.Model):
    """One CLOSED day of one temperature probe at one place: a stored fact, like a water sample, that the degree-days
    read (farm/water/degree_days.py; the independent review of 2026-11-26, B-2). The place is a sampling point or a
    system (the system's own sensors), the day is the farm-local day on the place's site clock, and the row keeps what
    the probe's good readings gave when the day was closed: their time-weighted mean, the seconds they covered, the
    hours of the day that held a good reading, the number of readings, whether the channel had a range set, the hours
    needed and the hold bound the day was closed with, and so whether it COUNTS as a probe day.

    Written only by farm/water/services.py (`close_probe_days`, the daily job; `backfill_probe_days` and
    `correct_probe_day`, guarded actions of a person), through the sensors' provider (farm/water/sources.py `covered`).
    Never updated: a correction voids the row (who, when, why) and writes a new one. After a day is closed, late
    readings, a moved binding, an edited or deleted channel and the readings' retention change nothing. Every write is
    a write of a withdrawal input: inside the withdrawal guard only (farm/withdrawal_gate.py)."""

    id = models.BigAutoField(primary_key=True)
    created_at = models.DateTimeField(_('Closed at'), auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                   related_name='+', verbose_name=_('Closed by'))       # empty: the daily job
    point = models.ForeignKey(SamplingPoint, null=True, blank=True, on_delete=models.DO_NOTHING, related_name='+',
                              verbose_name=_('Sampling point'))
    system = models.ForeignKey('farm.System', null=True, blank=True, on_delete=models.DO_NOTHING, related_name='+',
                               verbose_name=_('System'))
    day = models.DateField(_('Day'))
    channel_no = models.IntegerField(_('Channel number'))
    mean_c = models.DecimalField(_('Mean (°C)'), max_digits=5, decimal_places=2)
    covered_seconds = models.PositiveIntegerField(_('Covered (seconds)'))
    hours = models.PositiveSmallIntegerField(_('Hours with a good reading'))
    readings = models.PositiveIntegerField(_('Good readings'))
    ranged = models.BooleanField(_('The channel had a range'))
    hours_needed = models.PositiveSmallIntegerField(_('Hours needed'))
    hold_seconds = models.PositiveIntegerField(_('A reading stood for (seconds)'))
    counts = models.BooleanField(_('Counts as a probe day'))
    how = models.CharField(_('How it was made'), max_length=12, choices=ProbeDayHow.choices)
    note = models.CharField(_('Note'), max_length=500, blank=True)
    voided_at = models.DateTimeField(_('Voided at'), null=True, blank=True)
    voided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                  related_name='+', verbose_name=_('Voided by'))
    void_reason = models.CharField(_('Reason for voiding'), max_length=500, blank=True)

    objects = SealedManager()

    class Meta:
        db_table = 'probe_days'
        ordering = ['day', 'id']
        verbose_name = _('probe day')
        verbose_name_plural = _('probe days')
        constraints = [
            models.CheckConstraint(condition=Q(point__isnull=False, system__isnull=True)
                                   | Q(point__isnull=True, system__isnull=False), name='chk_probe_days_place'),
            models.CheckConstraint(condition=Q(how__in=ProbeDayHow.values), name='chk_probe_days_how'),
            models.CheckConstraint(condition=Q(voided_at__isnull=True, void_reason='')
                                   | (Q(voided_at__isnull=False) & ~Q(void_reason='')), name='chk_probe_days_void'),
            models.UniqueConstraint(fields=['point', 'day', 'channel_no'], condition=Q(voided_at__isnull=True),
                                    name='uq_probe_days_point_live'),
            models.UniqueConstraint(fields=['system', 'day', 'channel_no'], condition=Q(voided_at__isnull=True),
                                    name='uq_probe_days_system_live'),
        ]

    def __str__(self):
        return f'{self.point or self.system} · {day_name(self.day)} · #{self.channel_no}: {self.mean_c} °C'


class ProbeDayClosing(models.Model):
    """A day the daily job has closed for every place on one clock (a time zone): the probe days of that day are
    written, and a place without a row for it had no probe reading that day. The degree-days read the newest one of a
    clock to tell a past day that is closed without a probe (counted from the samples or the assumption) from one a
    probe is still expected for (not closed yet: projected, never assumed). Written once per clock and day by
    farm/water/services.py `close_probe_days`, inside the withdrawal guard; never changed."""

    id = models.BigAutoField(primary_key=True)
    created_at = models.DateTimeField(_('Closed at'), auto_now_add=True)
    timezone = models.CharField(_('Time zone'), max_length=63)
    day = models.DateField(_('Day'))
    hours_needed = models.PositiveSmallIntegerField(_('Hours needed'))
    hold_seconds = models.PositiveIntegerField(_('A reading stood for (seconds)'))
    probe_days = models.PositiveIntegerField(_('Probe days that count'))

    class Meta:
        db_table = 'probe_day_closings'
        ordering = ['day', 'id']
        verbose_name = _('probe day closing')
        verbose_name_plural = _('probe day closings')
        constraints = [models.UniqueConstraint(fields=['timezone', 'day'], name='uq_probe_day_closings')]

    def __str__(self):
        return f'{self.timezone} · {day_name(self.day)}'
