"""The water chemistry forms: a sample (Record water sample), a round (many points at one time), voiding a
sample, a species' water limit (Setup › Reference data › Water limits) and the calculator (Operations ›
Water chemistry › Calculator).

A sample's form is one call of farm/water/services.py: the form checks what it can see (a number inside
its parameter's range, a date and time), the service the rest (a deleted point, the backdating window),
and its message lands on the field it concerns. Every value field is the column of the same name,
with the parameter's label, range and precision (farm/water/parameters.py). A sample is at a sampling point
(farm/models/water_point.py), chosen from the points grouped by their owner, and fixed when the dialog is
opened from a unit or a loop that has one point to take it at."""
import uuid
from decimal import ROUND_CEILING, Decimal

from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.http import QueryDict
from django.utils import formats, timezone
from django.utils.crypto import salted_hmac
from django.utils.text import format_lazy
from django.utils.translation import gettext, gettext_lazy as _, ngettext

from core import asking
from core.crud import DRAFT, Fieldset, TabbedForm, tab_fields
from core.dates import on_clock, on_clock_or_earlier, on_clock_or_later
from core.numbers import takes_negative
from core.widgets import MomentInput

from ..models import (Equipment, SamplingPoint, Site, Species, System, Tank, WaterFreshness,
                      WaterLimit, WaterMeasurement)
from .freshness import AsksLongerFresh
from ..models.site import ALTITUDE_HIGH, ALTITUDE_LOW, zone_of
from ..models.species import in_reading_order
from ..models.water import BOUNDS, FishStage, PH_SCALE_CHOICES, PhosphateUnit
from ..models.water_point import EQUIPMENT, SYSTEM, UNIT, PointKind, owner_type_of, site_of
from ..templatetags.water import limit_text, source
from ..water import (again, calculation, chemistry, deffeyes, dosing, effect as water_effect, messages, parameters, read,
                     services)
from ..water.parameters import GROUPS, MEASURED
from .rounds import PlacesForm
from .stock import DECIMAL, Acknowledged, FiguresAsked, ServiceErrors, VoidForm

NOTES = forms.Textarea(attrs={'rows': 2})
# The scale a pH was measured on (farm/water/services.on_nbs; the core's codes and order, native.PH_SCALES): NBS unless
# said, and then nothing changes. PH_SCALE_CHOICES is farm.models.water's (a sensor pH channel's are the same).


def ph_scale_field(help_text):
    return forms.ChoiceField(label=_('pH scale'), choices=PH_SCALE_CHOICES, required=False, initial=services.NBS,
                             help_text=help_text)


PH_SCALE_HELP = _('The scale the pH was measured on. Other than NBS (a seawater sensor calibrated with TRIS reads on '
                  'the total scale): for sea water of 5 ‰ or more, with the temperature and the salinity of the same '
                  'sample. The pH is then stored and shown on the NBS scale, with what was measured beside it.')
# The unit a phosphate was entered in (farm/water/services.as_p): as P unless said, and then nothing changes; as PO₄ it
# is put on P at the door (the independent review of 2026-11-16, R3).
PHOSPHATE_UNIT_CHOICES = [(services.AS_P, _('as P (PO₄-P): mg/L of phosphorus')),
                          (PhosphateUnit.PO4.value, _('as PO₄: mg/L of phosphate'))]
PHOSPHATE_UNIT_HELP = _('What the kit or the laboratory reports. As PO₄ the number is 3.07 times the number as P: it is '
                        'put on P when stored, with what was entered kept beside it. The wrong unit is a 3.07-fold '
                        'error in every dose worked out with the phosphate.')


def phosphate_unit_field(help_text):
    return forms.ChoiceField(label=_('Phosphate unit'), choices=PHOSPHATE_UNIT_CHOICES, required=False,
                             initial=services.AS_P, help_text=help_text)


def phosphate_field(help_text=''):
    """The phosphate's field where its unit is chosen beside it: a number up to the phosphorus's range as PO₄ (the
    range itself is the phosphorus's and is checked once the unit is known: services.as_p, CalculatorForm)."""
    parameter = parameters.get(parameters.PHOSPHATE)
    most = parameters.phosphate_as_po4(parameter.high).quantize(Decimal(1), rounding=ROUND_CEILING)
    return number_field(_('Phosphate (mg/L, in the unit chosen beside it)'), parameter.low, most, parameter.decimals,
                        help_text=help_text)


# The fields that say the scale or the unit of a value, by the value they are of: shown right after it.
SAID_WITH = {parameters.PH: 'ph_scale', parameters.PHOSPHATE: 'phosphate_unit'}
# The columns a round shows unless others are chosen: the morning round's temperature and oxygen.
ROUND_COLUMNS = ['temperature_c', 'oxygen_mg_l', 'oxygen_saturation_pct']


class SiteClockField(forms.DateTimeField):
    """A date and time on the clock of the point's site: read as typed, without a zone. The form puts it in
    the site's zone (farm.models.site.zone_of); the browser's zone is never used (WQ-10)."""

    widget = MomentInput()

    def prepare_value(self, value):
        return value

    def to_python(self, value):
        moment = super().to_python(value)      # aware in the current zone, the wall clock kept
        return None if moment is None else timezone.make_naive(moment, timezone.get_current_timezone())


def clock(point):
    """The clock a sample's time is read on: the point's site; before a point is chosen, the zone every site
    shares, else the company's."""
    if point is not None:
        return zone_of(site_of(point))
    zones = {zone_of(site) for site in Site.objects.all()}
    return zones.pop() if len(zones) == 1 else zone_of(None)


def now_on(zone):
    """Now on a clock, to the minute, as the date and time field shows it."""
    return timezone.localtime(timezone.now(), zone).replace(second=0, microsecond=0, tzinfo=None)


def value_field(parameter, help_text=''):
    """The form field of one parameter: its label, range and precision, never required (the phosphate: in the unit
    chosen beside it, `phosphate_field`)."""
    if parameter.code == parameters.PHOSPHATE:
        return phosphate_field(help_text)
    return number_field(parameter.label, parameter.low, parameter.high, parameter.decimals, help_text=help_text,
                        too_precise=services.decimals_said(parameter))


def number_field(label, low, high, decimals, help_text='', required=False, too_precise=None):
    """A decimal field typed as the language writes it, inside its range and at its precision (`too_precise`: what it says of a value with
    more decimals, else the form's own words)."""
    return forms.DecimalField(
        label=label, required=required, min_value=Decimal(str(low)), max_value=Decimal(str(high)),
        decimal_places=decimals, localize=True, widget=forms.TextInput(attrs=DECIMAL), help_text=help_text,
        error_messages={'max_decimal_places': too_precise} if too_precise else None)


def point_label(point):
    """A point as the choices say it: "T-01 › Middle"."""
    return str(point)


def find_point(value):
    """The live sampling point (of a live owner) a choice names, its owner loaded; None for anything else."""
    try:
        uuid.UUID(value or '')
    except ValueError:
        return None
    return SamplingPoint.objects.with_owners().filter(pk=value).first()


def owner_value(owner):
    """A unit or a system as the calculator's "Values from" choice: tank:<id>, system:<id>."""
    return f'{owner._meta.model_name}:{owner.pk}'


def owner_label(owner):
    if isinstance(owner, System):
        return gettext('%(code)s · %(name)s (loop)') % {'code': owner.code, 'name': owner.name}
    return f'{owner.code} · {owner.name}'


def find_owner(value):
    """The live unit or system a "Values from" choice names; None for anything else."""
    kind, _sep, pk = (value or '').partition(':')
    model = {'tank': Tank, 'system': System}.get(kind)
    try:
        uuid.UUID(pk)
    except ValueError:
        return None
    if model is None:
        return None
    related = ('site',) if model is System else ('production_department__site',)
    return model.objects.select_related(*related).filter(pk=pk).first()


def owner_choices():
    """The units, then the systems (a loop), each live: what the calculator can take values from."""
    units = Tank.objects.select_related('production_department__site').order_by('code')
    systems = System.objects.select_related('site').order_by('code')
    return [(_('Units'), [(owner_value(unit), owner_label(unit)) for unit in units]),
            (_('Systems (loop)'), [(owner_value(system), owner_label(system)) for system in systems])]


def point_order(point):
    """Owners by type (units, loops, equipment) and code, each owner's points in the order of the kinds."""
    rank = {UNIT: 0, SYSTEM: 1, EQUIPMENT: 2}[point.owner_type]
    kinds = list(PointKind.values)
    return rank, point.owner.code, kinds.index(point.kind), point.name


def point_groups(points):
    """[(group label, [(point id, label)])] of the points, grouped by what owns them: units, loops, equipment."""
    groups = {UNIT: (_('Units'), []), SYSTEM: (_('Systems (loop)'), []), EQUIPMENT: (_('Equipment'), [])}
    for point in sorted(points, key=point_order):
        groups[point.owner_type][1].append((str(point.pk), point_label(point)))
    return [(label, choices) for label, choices in groups.values() if choices]


class ValuesMixin:
    """The value fields of a form, in the record form's groups."""

    def value_groups(self):
        """[(group label, [bound fields])] of the value fields the form has."""
        groups = []
        for key, label in GROUPS:
            fields = [self[parameter.code] for parameter in parameters.in_group(key) if parameter.code in self.fields]
            # The pH's scale and the phosphate's unit right after the value they are of.
            fields = [field for each in fields
                      for field in ((each, self[SAID_WITH[each.name]])
                                    if SAID_WITH.get(each.name) in self.fields else (each,))]
            if fields:
                groups.append((label, fields))
        return groups

    def entered(self):
        return {parameter.code: self.cleaned_data.get(parameter.code) for parameter in MEASURED
                if parameter.code in self.fields and self.cleaned_data.get(parameter.code) is not None}


NOT_READ = object()       # an assumed salinity not read by the caller


class OxygenInputs:
    """What an oxygen value is worked out with, one rule for the sample form and the round (second cross review,
    finding 1): the temperature and the salinity fields stay EMPTY; a value typed in them is a measurement of the sample
    and stored as one. Left empty beside an oxygen, the server works the oxygen out with the point's latest values fresh
    at the sample's point and time (services: read.oxygen_basis) and stores them as the sample's provenance
    (oxygen_basis_*), never as a measurement. The form only says what that would be now, in the field's help (and in a
    round's cell): the point's latest fresh value with its origin and age, or fresh water's 0."""

    INPUTS = (parameters.TEMPERATURE, parameters.SALINITY)
    replaced = None         # the sample a corrected one is entered again in place of: its own values are not used

    def _offer(self, point, water=None, assumed=NOT_READ):
        """Says in the temperature and salinity fields' help what an oxygen at `point` would be worked out with now;
        `water` is the point's PointWater and `assumed` its assumed salinity when the caller read many points at once."""
        if point is None:
            return
        water = water if water is not None else read.latest([point])[point.pk]
        assumed = read.assumed_salinity_at(point) if assumed is NOT_READ else assumed
        for code in self.INPUTS:
            if code not in self.fields:
                continue
            reading = water.get(code)
            if self.replaced is not None and not self.replaced.is_deleted:
                now = _('never the corrected sample’s own')
            elif reading is not None and reading.value is not None and reading.fresh(timezone.now()):
                now = _('now %(value)s, %(source)s') % {
                    'value': formats.number_format(reading.value, parameters.get(code).decimals),
                    'source': '{origin} · {age}'.format(**source(reading))}
            elif code == parameters.SALINITY and assumed is not None:
                now = _('fresh water, 0')
            else:
                now = (_('none fresh now: enter it') if code == parameters.TEMPERATURE
                       else _('none now: the oxygen’s other unit is then not known'))
            said = _('Left empty beside an oxygen: the latest fresh value at %(point)s at the sample’s time '
                     '(%(now)s).') % {'point': point, 'now': now}
            self.fields[code].offered = now                  # a round says it in the cell (farm/water_round.html)
            asking.remark(self, code, ' '.join(filter(None, [getattr(self, 'remarks', {}).get(code), said])))


def with_oxygen_inputs(columns):
    """A round's columns with the temperature and the salinity an oxygen column needs (OxygenInputs), in the record
    form's order."""
    if not {parameters.OXYGEN_MG_L, parameters.OXYGEN_PCT} & set(columns):
        return list(columns)
    wanted = set(columns) | set(OxygenInputs.INPUTS)
    return [parameter.code for parameter in MEASURED if parameter.code in wanted]


def sampled_at(wall, zone):
    """The moment a sample's typed time is on its site's clock (WAT-7, 27.12.2026: an autumn night's second hour was stored
    an hour early, so an older value could show as the newest). A time the clocks skip is refused; one they show twice is
    the later of the two, or the earlier while the later is still to come: refusing it would stop sampling for an hour.
    Which was taken is said when it is saved (`messages.pass_taken`)."""
    try:
        return on_clock(wall, zone)
    except forms.ValidationError as error:
        if error.code != 'repeated':
            raise
    later = on_clock_or_later(wall, zone)
    return later if later <= timezone.now() else on_clock_or_earlier(wall, zone)


class ValuesAsked(FiguresAsked, Acknowledged):
    """A sample's or a round's dialog, asked about values far from the last ones (farm/water/unusual.py)."""

    ack_fields = ('unusual_ack',)
    figures_help = _('Check them against the meter. Going on is stored with what is shown here and logged as critical.')


class WaterSampleForm(ValuesAsked, OxygenInputs, ValuesMixin, ServiceErrors, forms.Form):
    """One sample at one point. Opened from a unit, a loop or a piece of equipment (`owner`) it offers that owner's
    active points, with `point` (its middle one by default) chosen, so routine entry is not slower; one point is
    fixed. Opened from nothing it offers every active point, grouped by owner. The time defaults to now on the
    site's clock; each value's help shows the limits for the fish there. `replaced`: the sample it is entered again in place of,
    corrected (farm/water/again.py): what was entered for that one is offered, its own point among them all."""

    rare = ('ph_scale', 'notes')
    whole = ('phosphate_unit',)     # the wrong one is a threefold error in a dose

    token = forms.UUIDField(widget=forms.HiddenInput)
    point = forms.ChoiceField(label=_('Sampling point'))
    measured_at = SiteClockField(label=_('Measured at'),
                                 help_text=_('Date and time on the site’s clock.'))
    source = forms.ChoiceField(label=_('Source'), choices=WaterMeasurement.Source.choices,
                               initial=WaterMeasurement.Source.MANUAL)
    ph_scale = ph_scale_field(PH_SCALE_HELP)
    phosphate_unit = phosphate_unit_field(PHOSPHATE_UNIT_HELP)
    notes = forms.CharField(label=_('Notes'), max_length=500, required=False, widget=NOTES)
    replaces = forms.UUIDField(required=False, widget=forms.HiddenInput)

    service_fields = {}

    # Another point: the dialog again with its limits and with what is measured there, nothing saved.
    refresh_on = ('point',)

    def __init__(self, *args, owner=None, point=None, limits=None, replaced=None, draft=None, **kwargs):
        """`draft`: what was entered so far (a POST), for the form drawn again and nothing saved."""
        if draft is not None:
            kwargs['initial'] = {**draft.dict(), 'unusual_ack': ''}       # a question drawn away is asked again, in its words
        super().__init__(*args, **kwargs)
        self.replaced = replaced
        for parameter in MEASURED:
            rows = (limits or {}).get(parameter.code, [])
            self.fields[parameter.code] = value_field(parameter, parameter.help)
            if rows:                         # the limits of the fish there: always in sight, never behind the help's press
                asking.remark(self, parameter.code, ' '.join(limit_text(row) for row in rows))
        points = SamplingPoint.objects.filter(is_active=True).with_owners()
        if owner is not None:
            points = points.filter(**{owner_type_of(owner): owner})
        points = list(points)
        field = self.fields['point']
        field.choices = [('', _('Select a sampling point')), *point_groups(points)] if owner is None else point_groups(points)
        self.fixed = len(points) == 1 and owner is not None
        if point is not None:
            field.initial = str(point.pk)
        if self.fixed:
            field.initial = str(points[0].pk)
            field.widget = forms.HiddenInput()
        else:
            field.widget.attrs['data-refresh'] = DRAFT
        here = point or (points[0] if self.fixed else None)
        self.measured_last = read.measured_last(here) if here is not None else set()
        self.fields['token'].initial = uuid.uuid4()
        self.fields['measured_at'].initial = now_on(clock(here))
        self._offer(here)
        if replaced is not None:
            self.offered = again.entered(replaced)
            self.initial = {**self.offered, 'replaces': replaced.pk, **self.initial}
            if not replaced.is_deleted:
                self.fields['void_reason'] = WaterMeasurement._meta.get_field('void_reason').formfield(
                    required=True, label=_('What was wrong'),
                    help_text=_('The sample recorded before is voided with this reason when you save.'))
        self.order_fields(['point', 'measured_at', 'source', *(parameter.code for parameter in MEASURED), 'ph_scale',
                           'phosphate_unit', 'notes'])

    def fieldsets(self):
        """The form's groups in the order a person knows the answers: where and when, then what was measured. The groups the
        last sample here measured stand open, or the temperature and oxygen; the others are folded under their names."""
        groups = self.value_groups()
        measured = self.measured_last | {code for code in parameters.COLUMNS if self[code].value() not in (None, '')}
        open_here = [label for label, fields in groups if measured & {field.name for field in fields}]
        return [Fieldset('', ['point', 'measured_at', 'source']),
                *(Fieldset(label, [field.name for field in fields], rare=label not in (open_here or [groups[0][0]]))
                  for label, fields in groups),
                Fieldset('', ['void_reason', 'notes'])]

    def clean_point(self):
        point = find_point(self.cleaned_data['point'])
        if point is None:
            raise forms.ValidationError(_('Choose a sampling point.'))
        return point

    def clean(self):
        cleaned = super().clean()
        point, moment = cleaned.get('point'), cleaned.get('measured_at')
        if point is not None and moment is not None:
            try:
                # a time left as it was is that sample's own moment, to the second and of the right one of an autumn night's two
                cleaned['measured_at'] = (self.replaced.measured_at if self.replaced is not None and point.pk == self.replaced.point_id
                                          and moment == self.offered['measured_at'] else sampled_at(moment, zone_of(site_of(point))))
            except forms.ValidationError as error:
                self.add_error('measured_at', error)
        if not self.entered() and not any(parameter.code in self.errors for parameter in MEASURED):
            self.add_error(None, _('Enter at least one value.'))
        return cleaned

    def save(self, user):
        data = self.cleaned_data
        return services.record(user, point=data['point'], measured_at=data['measured_at'], source=data['source'],
                               values=self.entered(), notes=data['notes'], token=data['token'],
                               require_basis=True, withdrawal_ack=data['withdrawal_ack'], unusual_ack=data['unusual_ack'],
                               replaces=data['replaces'], void_reason=data.get('void_reason', ''),
                               ph_scale=data.get('ph_scale') or services.NBS,
                               phosphate_unit=data.get('phosphate_unit') or services.AS_P)


# ---- a round --------------------------------------------------------------------------------------------
# What a round can list besides the middle points of the units and loops: the other kinds of point, and the
# equipment's points (EQUIPMENT: all its active points, a piece of equipment having no middle one to default to).
INCLUDE_CHOICES = [(kind.value, kind.label) for kind in PointKind if kind != PointKind.MIDDLE] + [
    (EQUIPMENT, _('Points of equipment'))]


class RoundScopeForm(PlacesForm):
    """Which points a round lists and which columns it shows (a GET form: the round's address). A round has one
    row per unit's middle point and per loop, and lists the other points of the same units and loops, and the
    equipment's, when asked."""

    columns = forms.MultipleChoiceField(
        label=_('Parameters'), required=False, widget=forms.CheckboxSelectMultiple,
        choices=[(parameter.code, parameter.label) for parameter in MEASURED])
    include = forms.MultipleChoiceField(label=_('Also list'), required=False, widget=forms.CheckboxSelectMultiple,
                                        choices=INCLUDE_CHOICES)

    def behind(self):
        """The values the table asks for are chosen behind the same button."""
        return f'{self.said()} · {self.fields["columns"].label}'

    def scope(self):
        """(site, department, system, columns, include) chosen; columns default to the morning round's."""
        if not self.is_valid():
            return None, None, None, with_oxygen_inputs(ROUND_COLUMNS), []
        data = self.cleaned_data
        return (data['site'], data['production_department'], data['system'],
                with_oxygen_inputs(data['columns'] or ROUND_COLUMNS),
                data['include'])

    @staticmethod
    def points(site, department, system, include=()):
        """The active points of the scope, a round's rows: the middle point of each live unit whose status is not
        inactive and of each system (its loop), and the other kinds of point of those owners and the points of
        the equipment of the scope that `include` names; owners in code order, units first."""
        if site is None:
            return []
        units = PlacesForm.units(site, department, system).exclude(status=Tank.Status.INACTIVE)
        systems = System.objects.filter(site=site)
        equipment = (Equipment.objects.filter(production_department__site=site) if EQUIPMENT in include
                     else Equipment.objects.none())
        if department is not None:
            systems = systems.filter(production_department=department)
            equipment = equipment.filter(production_department=department)
        if system is not None:
            systems = systems.filter(pk=system.pk)
            equipment = equipment.filter(system_links__system=system)
        kinds = {PointKind.MIDDLE, *(kind for kind in include if kind != EQUIPMENT)}
        points = (SamplingPoint.objects.filter(is_active=True)
                  .filter(Q(unit__in=units) | Q(system__in=systems) | Q(equipment__in=equipment)).with_owners())
        return sorted((point for point in points if point.equipment_id or point.kind in kinds), key=point_order)


class RoundForm(ValuesAsked, ServiceErrors, forms.Form):
    """The round's shared time and source."""

    token = forms.UUIDField(widget=forms.HiddenInput)
    measured_at = SiteClockField(label=_('Measured at'), help_text=_('Date and time on the site’s clock.'))
    source = forms.ChoiceField(label=_('Source'), choices=WaterMeasurement.Source.choices,
                               initial=WaterMeasurement.Source.MANUAL)
    # One scale for the round's pHs (shown with a pH column): each row is converted with its own temperature and salinity.
    ph_scale = ph_scale_field(_('The scale the round’s pHs were measured on. Other than NBS: for sea water of 5 ‰ or '
                                'more, each row with its own temperature and salinity; the pH is stored and shown on '
                                'the NBS scale, with what was measured beside it.'))
    # One unit for the round's phosphates (shown with a phosphate column).
    phosphate_unit = phosphate_unit_field(_('The unit the round’s phosphates are in. As PO₄ the number is 3.07 times '
                                            'the number as P: each is put on P when stored, with what was entered '
                                            'kept beside it.'))

    service_fields = {}

    def __init__(self, *args, site=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.site = site
        self.fields['token'].initial = uuid.uuid4()
        self.fields['measured_at'].initial = now_on(zone_of(site))

    def clean_measured_at(self):
        return sampled_at(self.cleaned_data['measured_at'], zone_of(self.site))


class RoundRowForm(OxygenInputs, ValuesMixin, forms.Form):
    """One point of a round: the chosen columns and a note. Its prefix names the point (point-<id>). With an oxygen
    column it offers and takes the temperature and the salinity as the sample form does (OxygenInputs); `water` is the
    point's PointWater and `assumed` its assumed salinity, each read once for every row."""

    notes = forms.CharField(label=_('Notes'), max_length=500, required=False)

    def __init__(self, *args, point, columns, water=None, assumed=NOT_READ, **kwargs):
        super().__init__(*args, prefix=f'point-{point.pk}', **kwargs)
        self.point = point
        for parameter in MEASURED:
            if parameter.code in columns:
                self.fields[parameter.code] = value_field(parameter)
        for field in self.fields.values():
            field.offered = ''              # what the cell says under its box (farm/water_round.html)
        if {parameters.OXYGEN_MG_L, parameters.OXYGEN_PCT} & set(columns):
            self._offer(point, water, assumed)
        self.order_fields([*columns, 'notes'])

    def add_service_error(self, code, message):
        self.add_error(code if code in self.fields else None, message)


# ---- voiding --------------------------------------------------------------------------------------------
class SampleVoidForm(VoidForm):
    """The stock's void form, said of a sample."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['reason'].help_text = _('E.g. “typed into the wrong unit”. The sample stays in the history, '
                                            'struck through, with this reason.')


class DayAgainForm(VoidForm):
    """The stock's void form, said of a closed temperature day that is worked out again (farm/water/days_page.py)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['reason'].label = _('Reason')
        self.fields['reason'].help_text = _('E.g. “the sensor hung in another tank that day”. The day as it was stays in the '
                                            'list, voided, with this reason.')


# ---- limits ---------------------------------------------------------------------------------------------
WATER_LIMIT_TABS = [
    ('limit', _('Limit'), ['species', 'parameter', 'water_type',
                           Fieldset(_('Life stage'), ['stage', 'min_weight_g', 'max_weight_g'],
                                    _('Leave it at every stage for the species’ own limit. A limit for a stage wins over it for the fish of '
                                      'that stage: eggs and alevins by what the batch was stocked as, until its first feeding; fry and '
                                      'older by their weight. Where a unit holds several, the strictest limit counts.')),
                           Fieldset(_('Bounds'), list(BOUNDS),
                                    _('Inside the warning bounds a value is ok; outside them, a warning; outside the '
                                      'critical bounds, critical. A value on a bound is in the inner band. Leave '
                                      'a bound empty where there is none.')),
                           'reference']),
]


EFFECT_OF = ('species', 'parameter', 'water_type', 'stage', 'min_weight_g', 'max_weight_g', *BOUNDS)     # what decides what a limit changes


class ShownInput(forms.HiddenInput):
    """The mark of what the form has just shown, whatever was sent: the next save says by it that it was seen."""

    shown = ''

    def get_context(self, name, value, attrs):
        return super().get_context(name, self.shown, attrs)


class WaterLimitForm(TabbedForm):
    """A species' limits for one parameter. The bounds are in the parameter's unit, shown once it is chosen
    (the form is drawn again when the parameter changes, TabbedForm.refresh_on). What it would change now is said while it is
    typed, and at the latest once at the save (the suggestions, A10): a statement, never a refusal of the limit."""

    again = ('species', 'water_type')

    tabs = WATER_LIMIT_TABS
    refresh_on = EFFECT_OF                                              # what it would change now follows them (`_say_effect`)

    class Meta:
        model = WaterLimit
        fields = tab_fields(WATER_LIMIT_TABS)
        localized_fields = ['min_weight_g', 'max_weight_g', *BOUNDS]
        help_texts = {
            'min_weight_g': _('Fry and older: the average weight from which it counts. Where two stages meet is yours to say, e.g. fry up '
                              'to 5 g, parr from 5 to 50 g, smolt and post-smolt from 50 g to 1 kg.'),
            'max_weight_g': _('Up to, not including. Fish not weighed for longer than your “Weigh now” count as this weight or more.'),
            'water_type': _('The water of the units it applies to. A row for a unit’s water type wins over the row '
                            'for any water.'),
            'reference': _('Where the values come from, e.g. “the vet, November 2026” or a guideline.'),
        }
        widgets = {
            **{name: forms.TextInput(attrs=DECIMAL) for name in ('min_weight_g', 'max_weight_g', *BOUNDS)},
            'reference': forms.TextInput(attrs={'placeholder': _('e.g. the vet, November 2026')}),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.fields['effect_shown'] = forms.CharField(widget=ShownInput, required=False)
        self.fields['species'].queryset = in_reading_order(Species.objects)
        self.fields['species'].empty_label = _('Select a species')
        self.fields['parameter'].choices = [('', _('Select a parameter'))] + list(parameters.LIMIT_CHOICES)
        self.fields['stage'].choices = [('', _('Every stage'))] + list(FishStage.choices)
        code = self.current('parameter')
        if code in parameters.BY_CODE:
            measure = parameters.get(code)
            if measure.low < 0:                                        # the temperature: sea water freezes under 0 °C
                for bound in BOUNDS:
                    takes_negative(self.fields[bound])
            self.tab_help['limit'] = ngettext(
                '%(parameter)s: bounds from %(low)s to %(high)s, at most %(decimals)d decimal.',
                '%(parameter)s: bounds from %(low)s to %(high)s, at most %(decimals)d decimals.', measure.decimals) % {
                'parameter': measure.label, 'low': measure.low, 'high': measure.high, 'decimals': measure.decimals}
        if self.draft is not None and (effect := self._effect({name: self.current(name) for name in EFFECT_OF})) and effect.said():
            self.tabs = [(key, label, [*(item for item in names if item != 'reference'),
                                       Fieldset(_('What it would change now'), ['reference'], effect.said())])
                         for key, label, names in self.tabs]                                     # right under the bounds

    def clean(self):
        cleaned = super().clean()
        if self.errors or not {*self.changed_data} & {*EFFECT_OF} or cleaned.get('effect_shown') == self._mark(cleaned):
            return cleaned
        effect = self._effect(cleaned)
        if effect and effect.changed:
            # Typed and sent at once: no draft showed it. Said once, and the next Save of the same limit goes through.
            raise ValidationError(_('Not saved yet. %(effect)s Save again to keep it.') % {'effect': effect.said()})
        return cleaned

    @staticmethod
    def _mark(values):
        """A limit as the hidden field names the one whose effect was shown: its fish and its bounds, never the counts, which move with
        every value a sensor sends."""
        return salted_hmac('farm.water_limit.effect', repr([
            values['species'].pk, values['parameter'], values['water_type'], values['stage'],
            *(None if values[name] is None else values[name].normalize() for name in ('min_weight_g', 'max_weight_g', *BOUNDS))]),
            algorithm='sha256').hexdigest()[:20]

    def _effect(self, values):
        """What the limit would change now (farm/water/effect.py), marked as shown; None for a limit that is not whole or not
        possible, or a person who may not read the water."""
        if self.user is None or not self.user.has_perm('farm.view_watermeasurement'):
            return None
        effect = water_effect.asked({name: values[name] for name in EFFECT_OF}, None if self.instance._state.adding else self.instance.pk)
        if effect is not None:
            self.fields['effect_shown'].widget.shown = self._mark(values)
        return effect



# ---- the calculator -----------------------------------------------------------------------------------------
def _measured(code, required=False, low=None, help_text=None):
    """A measured parameter's field in the calculator: its label, range and precision (the pH's range starts
    at the chart's, 4)."""
    parameter = parameters.get(code)
    return number_field(parameter.label, parameter.low if low is None else low, parameter.high, parameter.decimals,
                        help_text=parameter.help if help_text is None else help_text, required=required)


# The pH bounds of the limits tab, in the order they must go up.
PH_FIELDS = ['ph_critical_low', 'ph_warning_low', 'ph_warning_high', 'ph_critical_high']


def loaded_field(code):
    """The hidden field beside a measured field of the calculator that carries the value a unit or a loop last gave it
    (CalculatorForm.LOADED), at the parameter's range and precision, in the language as the field itself."""
    parameter = parameters.get(code)
    return forms.DecimalField(required=False, min_value=parameter.low, max_value=parameter.high,
                              decimal_places=parameter.decimals, localize=True, widget=forms.HiddenInput)


def dose_name(reagent):
    """A simulator field's name: the grams of a reagent."""
    return f'dose_{reagent.key}'


def strength_name(reagent):
    """The field of the strength of the product a reagent is weighed as."""
    return f'strength_{reagent.key}'


class CalculatorForm(forms.Form):
    """The water the Water Quality Management Chart is drawn for, a target, the limits, the dosing and the
    chart's layers. A GET form: the values live in the address and nothing is stored. Without values it shows
    DEFAULTS: the source's example water, and limits that are defaults, not the limits of any fish
    (farm/water/deffeyes.py; the bug document, WQ-30 on). A measured value has its parameter's label, range
    and precision. `point` is where the values were taken from (a unit or a loop, or none: entered by hand) and
    `loaded` the point they were last filled in from (farm/water/views.py, the calculator)."""

    whole = ('phosphate_p_mg_l',)       # in the wrong unit every recipe and dose is wrong

    point = forms.CharField(label=_('Values from'), required=False, widget=forms.Select(attrs={'data-autosubmit': ''}))
    loaded = forms.CharField(required=False, widget=forms.HiddenInput)
    temperature_c = _measured('temperature_c', required=True)
    ph = _measured('ph', required=True, low=4)
    ph_loaded = loaded_field('ph')
    ph_scale = ph_scale_field(_('The scale the pH was measured on. Other than NBS: for sea water of 5 ‰ or more; '
                                'the chart and every value are then worked out and drawn on the NBS scale. The target '
                                'pH and the pH limits are NBS.'))
    salinity_ppt = _measured('salinity_ppt', required=True)
    alkalinity_mg_l = _measured('alkalinity_mg_l', required=True)
    tan_mg_l = _measured('tan_mg_l', help_text=_('NH₃ and NH₄⁺ together, as nitrogen. The NH₃ limit is drawn from '
                                                 'it.'))
    total_sulfide_ug_l = number_field(
        _('Total sulfide (µg/L as S)'), 0, 10000, 1,
        _('Sulfide as a laboratory or a methylene-blue kit reports it, as S. The H₂S is worked out from it, the '
          'pH, the temperature and the salinity.'))
    oxygen_mg_l = _measured('oxygen_mg_l', help_text=_('For the oxygen saturation.'))
    conductivity_25_us_cm = _measured('conductivity_25_us_cm')
    hardness_mg_l = _measured('hardness_mg_l')
    phosphate_p_mg_l = phosphate_field(parameters.get(parameters.PHOSPHATE).help)
    phosphate_loaded = loaded_field(parameters.PHOSPHATE)
    phosphate_unit = phosphate_unit_field(_('The unit the phosphate is in. As PO₄ the number is 3.07 times the '
                                            'number as P: everything is worked out with it as P, and every dose says '
                                            'the phosphate it was worked out with.'))
    water_origin = forms.ChoiceField(
        label=_('Water origin'), required=False, choices=[('', _('Not said')), *Tank.WaterOrigin.choices],
        help_text=_('Fresh water with salt added (NaCl) is worked out without sea water’s ions, its ionic strength as '
                    'NaCl’s; fresh water with sea water or a sea-salt mix added is diluted sea water. Not said, a '
                    'salinity of 1 to 5 ‰ is taken as diluted sea water.'))
    volume_m3 = number_field(_('Volume (m³)'), Decimal('0.01'), 1000000, 2,
                             _('The water the amounts are for: a tank or a loop. Empty: the doses per m³ only.'))
    calcium_mg_l = number_field(_('Calcium (mg/L Ca²⁺)'), 0, 2000, 1,
                                _('For the calcite and aragonite saturation, in water of 5 to 44 ‰.'))
    altitude_m = number_field(_('Altitude (m)'), ALTITUDE_LOW, ALTITUDE_HIGH, 0,
                              _('For the oxygen saturation and the CO₂ the air leaves in the water: the pressure of '
                                'the standard atmosphere there. Empty is sea level.'))
    target_ph = number_field(_('Target pH (NBS scale)'), 4, 12, 2)
    target_alkalinity_mg_l = number_field(_('Target alkalinity (mg/L as CaCO₃)'), 0, 1000, 0)
    alkalinity_low_mg_l = number_field(_('Alkalinity band, low (mg/L as CaCO₃)'), 0, 1000, 0,
                                       _('The safe zone lies in this band.'))
    alkalinity_high_mg_l = number_field(_('Alkalinity band, high (mg/L as CaCO₃)'), 0, 1000, 0)
    nh3_n_limit_mg_l = number_field(
        _('NH₃-N limit (mg/L as N)'), Decimal('0.0001'), 100, 4,
        _('Default 0.0103: 0.0125 mg/L NH₃ (Piper et al. 1982) as nitrogen.'))
    co2_limit_mg_l = number_field(_('CO₂ limit (mg/L)'), Decimal('0.1'), 200, 1,
                                  _('Default 15 mg/L, a common guideline for salmonids.'))
    h2s_limit_ug_l = number_field(_('H₂S limit (µg/L H₂S)'), Decimal('0.1'), 10000, 1,
                                  _('Default 2 µg/L, the US EPA criterion for un-ionised H₂S (1986).'))
    ph_critical_low = number_field(
        _('pH, critical below (NBS scale)'), 0, 14, 2,
        _('The pH a simulator step may have, as the water limits say it: inside the warning bounds ok, outside them '
          'a warning, outside the critical bounds critical. Default 6.5 to 8.5 critical and 7.0 to 8.0 warning, as '
          'the source marks it, not the limits of your fish unless the values come from a unit.'))
    ph_warning_low = number_field(_('pH, warning below (NBS scale)'), 0, 14, 2)
    ph_warning_high = number_field(_('pH, warning above (NBS scale)'), 0, 14, 2)
    ph_critical_high = number_field(_('pH, critical above (NBS scale)'), 0, 14, 2)
    reagents = forms.MultipleChoiceField(
        label=_('Reagents to dose with'), required=False,
        widget=forms.CheckboxSelectMultiple(attrs={'class': 'choices'}),
        choices=[(reagent.key, format_lazy('{} · {}', reagent.formula, reagent.name)) for reagent in dosing.REAGENTS],
        help_text=_('The recipes take two of them at a time; on the chart, one draws its direction, two their '
                    'path to the target.'))
    layers = forms.MultipleChoiceField(label=_('Show on the chart'), choices=deffeyes.LAYERS, required=False,
                                       widget=forms.CheckboxSelectMultiple)

    STRENGTHS = [strength_name(reagent) for reagent in dosing.WEIGHED]
    DOSES = [dose_name(reagent) for reagent in dosing.REAGENTS]
    TABS = [
        ('water', _('Water'), ['temperature_c', 'ph', 'ph_scale', 'salinity_ppt', 'alkalinity_mg_l', 'tan_mg_l',
                               'total_sulfide_ug_l', 'oxygen_mg_l', 'conductivity_25_us_cm', 'hardness_mg_l',
                               'phosphate_p_mg_l', 'phosphate_unit', 'water_origin']),
        ('system', _('System'), ['volume_m3', 'calcium_mg_l', 'altitude_m']),
        ('target', _('Target'), ['target_ph', 'target_alkalinity_mg_l', 'alkalinity_low_mg_l', 'alkalinity_high_mg_l']),
        ('limits', _('Limits'), ['nh3_n_limit_mg_l', 'co2_limit_mg_l', 'h2s_limit_ug_l', *PH_FIELDS]),
        ('reagents', _('Reagents'), ['reagents', *STRENGTHS]),
        ('simulator', _('Simulator'), DOSES),
    ]
    DEFAULTS = {
        'point': '', 'loaded': '', 'ph_loaded': None, 'phosphate_loaded': None, 'phosphate_unit': services.AS_P,
        'temperature_c': Decimal('12'), 'ph': Decimal('7.00'), 'ph_scale': services.NBS, 'salinity_ppt': Decimal('1'),
        'alkalinity_mg_l': Decimal('80'), 'tan_mg_l': Decimal('0.5'), 'total_sulfide_ug_l': Decimal('2'),
        'oxygen_mg_l': None, 'conductivity_25_us_cm': None, 'hardness_mg_l': None, 'phosphate_p_mg_l': None, 'water_origin': '', 'volume_m3': Decimal('1'), 'calcium_mg_l': None, 'altitude_m': None,
        'target_ph': Decimal('7.5'), 'target_alkalinity_mg_l': Decimal('100'),
        'alkalinity_low_mg_l': Decimal('50'), 'alkalinity_high_mg_l': Decimal('100'),
        'nh3_n_limit_mg_l': Decimal('0.0103'), 'co2_limit_mg_l': Decimal('15'), 'h2s_limit_ug_l': Decimal('2'),
        'ph_critical_low': Decimal('6.5'), 'ph_warning_low': Decimal('7.0'), 'ph_warning_high': Decimal('8.0'),
        'ph_critical_high': Decimal('8.5'),
        'reagents': list(dosing.DEFAULT_REAGENTS),
        **{name: None for name in (*STRENGTHS, *DOSES)},
        'layers': [key for key, _label in deffeyes.LAYERS],
    }
    # A submitted form carries this, so a chart with every layer unticked, or no reagent, stays so.
    DRAWN = 'drawn'
    # The fields a choice of boxes is: unticked they are missing from the address.
    BOXES = ('reagents', 'layers')
    # The values that are given with a scale or a unit (the pH, the phosphate), by field: (the hidden field that carries
    # the value a unit or a loop last gave it, the scale's field, the scale a stored value is on). A stored value is on
    # that scale already, whatever it was measured on: it is loaded with it, and another scale on the unchanged loaded
    # value is refused, never converted a second time (`unchanged_loaded`; the independent review of 2026-11-16, R2).
    LOADED = {'ph': ('ph_loaded', 'ph_scale', services.NBS),
              parameters.PHOSPHATE: ('phosphate_loaded', 'phosphate_unit', services.AS_P)}

    def __init__(self, data=None, **kwargs):
        super().__init__(data, initial=self.DEFAULTS, **kwargs)
        for reagent in dosing.REAGENTS:
            self.fields[dose_name(reagent)] = number_field(
                format_lazy('{} (g)', reagent.formula), 0, 10000000, 1, help_text=reagent.name)
        for reagent in dosing.WEIGHED:
            self.fields[strength_name(reagent)] = number_field(
                format_lazy(_('{} in the product (% by weight)'), reagent.formula), Decimal('0.1'), 100, 1,
                help_text=_('From the product’s label. Empty: not known, the amounts are of the pure substance only.'))
        self.fields['point'].widget.choices = [('', _('Entered here')), *owner_choices()]

    def tabs(self):
        """[{key, label, fields, has_errors}] of the input bar, in order."""
        return [{'key': key, 'label': label, 'fields': [self[name] for name in names],
                 'has_errors': any(name in self.errors for name in names)} for key, label, names in self.TABS]

    def doses(self):
        """(reagent, bound field) of the simulator's amounts."""
        return [(reagent, self[dose_name(reagent)]) for reagent in dosing.REAGENTS]

    def _boxes(self, name):
        if self.DRAWN not in self.data:
            return self.DEFAULTS[name]
        return self.cleaned_data[name]

    def clean_layers(self):
        return self._boxes('layers')

    def clean_reagents(self):
        return self._boxes('reagents')

    def clean(self):
        data = super().clean()
        for pair in (('target_ph', 'target_alkalinity_mg_l'), ('alkalinity_low_mg_l', 'alkalinity_high_mg_l')):
            given = [name for name in pair if data.get(name) is not None]
            if len(given) == 1 and not any(name in self.errors for name in pair):
                self.add_error(next(name for name in pair if name not in given), _('Give both or neither.'))
        low, high = data.get('alkalinity_low_mg_l'), data.get('alkalinity_high_mg_l')
        if low is not None and high is not None and low >= high:
            self.add_error('alkalinity_high_mg_l', _('The band goes up: its high end is above its low end.'))
        self._ph_order(data)
        self._phosphate(data)           # first: everything below reads the phosphate as P
        self._ph_scale(data)
        self._possible(data)
        return data

    def _phosphate(self, data):
        """The water's phosphate as phosphorus when it was given as PO₄ (parameters.phosphate_as_p, not rounded: the
        calculation takes it as it is), and the phosphorus inside its range whatever the unit. Left as P inside the
        range nothing is touched. A phosphate loaded from a unit is its stored one, as P already: another unit on the
        unchanged loaded value is refused, never converted a second time (as the pH's scale, `_ph_scale`)."""
        unit = data.get('phosphate_unit') or services.AS_P
        data['phosphate_unit'] = unit
        value = data.get(parameters.PHOSPHATE)
        if value is None:
            return
        if unit != services.AS_P:
            source = self.unchanged_loaded(data, parameters.PHOSPHATE)
            if source is not None:
                self.add_error('phosphate_unit', messages.PHOSPHATE_LOADED % {
                    'value': formats.number_format(value, 2), 'point': source})
                return
            unsaid = self.loaded_unsaid(data, parameters.PHOSPHATE)
            if unsaid is not None:
                self.add_error('phosphate_unit', messages.LOADED_UNSAID % {
                    'value': 'PO₄-P {}'.format(formats.number_format(value, 2)), 'point': unsaid})
                return
        as_p = parameters.phosphate_as_p(value, unit)
        if not parameters.phosphate_in_range(value, unit):        # the one bound of every door (parameters.PO4_HIGH)
            self.add_error(parameters.PHOSPHATE, messages.phosphate_range(as_p))
            return
        data[parameters.PHOSPHATE] = as_p

    # What a pH given on another scale than NBS is on the NBS scale ({'given', 'scale', 'nbs', 'formula'}), else None:
    # the calculation takes the NBS pH itself (not rounded), and the page says the conversion.
    ph_conversion = None

    def _ph_scale(self, data):
        """The water's pH on the NBS scale when it was given on another (the core's conversion, for sea water of 5 ‰ or
        more only: refused with the reason elsewhere). Left at NBS nothing is touched."""
        scale = data.get('ph_scale') or services.NBS
        data['ph_scale'] = scale
        if scale == services.NBS:
            return
        source = self.unchanged_loaded(data, 'ph')
        if source is not None:
            # The unit's stored pH, already NBS (measured on whichever scale): converting it would be a second
            # conversion (8.08 from a total-scale 7.95 would become 8.2145: NH₃ +35 %, CO₂ −30 %).
            self.add_error('ph_scale', messages.PH_LOADED % {'ph': formats.number_format(data['ph'], 2),
                                                             'point': source})
            return
        unsaid = self.loaded_unsaid(data, 'ph')
        if unsaid is not None:
            self.add_error('ph_scale', messages.LOADED_UNSAID % {
                'value': 'pH {}'.format(formats.number_format(data['ph'], 2)), 'point': unsaid})
            return
        # Values from a unit or a loop whose water one unit says is salt added (a unit's loop counts: one water), the
        # origin here "not said" (a loop whose units do not agree, or a unit of it that says nothing, loads so): salt
        # added for this rule, never the converting side (read.scale_origin; the verification of 2026-11-18, V-C, and
        # its re-check, RC-1). An origin said on the form stands, as for any water.
        owner = find_owner(data.get('loaded') or '')
        if owner is not None and not data.get('water_origin') \
                and calculation.scale_origin_of(owner) == Tank.WaterOrigin.SALT_ADDED:
            self.add_error('ph_scale', messages.PH_NOT_SEA)
            return
        if any(data.get(name) is None for name in ('ph', 'temperature_c', 'salinity_ppt')):
            return
        try:
            equilibria = chemistry.water_equilibria(
                float(data['temperature_c']), float(data['salinity_ppt']),
                None if data.get('alkalinity_mg_l') is None else float(data['alkalinity_mg_l']),
                **{name: value if value in (None, '') or isinstance(value, str) else float(value)
                   for name, value in calculation.ions_of(data).items()})
            taken = equilibria.takes_ph_scale(scale)
        except (ValueError, ArithmeticError) as error:      # what the gate catches (deffeyes.unworkable): the core's
            # own reason, never "not sea water" (the review of the water-chemistry audit, C5)
            self.add_error('ph_scale', str(messages.refused(error)))
            return
        if not taken:
            self.add_error('ph_scale', messages.PH_NOT_SEA)
            return
        self.ph_conversion = {'given': data['ph'], 'scale': messages.PH_SCALES[scale], 'code': scale,
                              'nbs': equilibria.ph_nbs(float(data['ph']), scale), 'formula': equilibria.formula,
                              'judged': messages.judged_on_nbs(scale)}

    def unchanged_loaded(self, data, name):
        """What gave the field its value (a unit's or a loop's code; "a unit or a loop" when it is gone) when the value
        is still the one loaded from it, else None: the value the address carries beside it (LOADED's hidden field,
        set when the unit was chosen), or, for an address without one, the value the unit named by `loaded` offers
        now (farm/water/calculation.offers, at the field's precision). A value typed over the loaded one is a new
        measurement, not this."""
        return self._loaded(data, name)[0]

    def loaded_unsaid(self, data, name):
        """The unit or loop (its code) a value MAY be the stored one of while the form does not say it was typed, else
        None: the address carries no loaded value beside it (an old or hand-made link; the browser's always does) and
        the unit named by `loaded` gives the field another value now (a newer sample since). Not taken for typed: a
        value is typed only when the form says so (the verification of 2026-11-18, V-B)."""
        return self._loaded(data, name)[1]

    def _loaded(self, data, name):
        """(the source of an unchanged loaded value or None, the source of one that may be loaded or None): the one
        rule of `unchanged_loaded` and `loaded_unsaid`.
        - The form carries the value a unit or a loop last gave the field (LOADED's hidden field; kept when "Values
          from" is changed to a unit that gives none, views._calculator_data): the same value is the loaded one, another
          was typed over it.
        - It carries none: typed, where nothing was loaded or the unit named by `loaded` gives the field no value; the
          loaded one where that unit offers this very value; not said where it offers another."""
        value = data.get(name)
        if value is None:
            return None, None
        owner = find_owner(data.get('loaded') or '')
        offer = None if owner is None else calculation.offers(owner).get(name)
        offered = None if offer is None or offer.value is None else offer.value.quantize(
            Decimal(1).scaleb(-self.fields[name].decimal_places))
        # The unit's code only where the value can be its own: one kept from the unit chosen before is not.
        source = owner.code if offered is not None else _('a unit or a loop')
        carried = data.get(self.LOADED[name][0])
        if carried is not None:
            return (source if carried == value else None), None
        if offered is None:
            return None, None
        return (source, None) if offered == value else (None, source)

    @classmethod
    def kept_loaded(cls, query, name):
        """Whether the value of field `name` in an address (a QueryDict, as sent) is still the one a unit or a loop
        gave it (`_loaded`, without the scale's rule): what "Values from" changed to a unit that gives the field no
        value keeps as loaded, on its stored scale, never as a typed value (views._calculator_data)."""
        form = cls(query)
        values = {}
        for field in (name, cls.LOADED[name][0]):
            try:
                values[field] = form.fields[field].clean(query.get(field))
            except forms.ValidationError:
                values[field] = None
        values['loaded'] = query.get('loaded', '')
        return form._loaded(values, name)[0] is not None

    def _ph_order(self, data):
        """The pH bounds go up: critical below, warning below, warning above, critical above, each given one not
        below the one before it."""
        before = None
        for name in PH_FIELDS:
            value = data.get(name)
            if value is None:
                continue
            if before is not None and value < before:
                self.add_error(name, _('The pH bounds go up: critical below, warning below, warning above, '
                                       'critical above.'))
                continue
            before = value

    def _possible(self, data):
        """A pH the alkalinity allows: hydroxide and borate are alkalinity too, so at a high pH the alkalinity
        has a floor, below which the DIC would be negative. Checked for the water and the target once their
        values are in."""
        if data.get('temperature_c') is None or data.get('salinity_ppt') is None:
            return
        # A water the core refuses itself (a conductivity past the fresh path's range): its reason, on no one field
        # (deffeyes.unworkable, the first half of the gate below; review R1: the page raised).
        refused = deffeyes.unworkable(data['temperature_c'], data['salinity_ppt'], data.get('alkalinity_mg_l'),
                                      **calculation.ions_of(data))
        if refused:
            self.add_error(None, refused)
            return
        for ph_name, alkalinity_name in (('ph', 'alkalinity_mg_l'), ('target_ph', 'target_alkalinity_mg_l')):
            if data.get(ph_name) is None or data.get(alkalinity_name) is None:
                continue
            ph = self.ph_conversion['nbs'] if ph_name == 'ph' and self.ph_conversion else data[ph_name]
            why = deffeyes.why_impossible(data['temperature_c'], data['salinity_ppt'], ph,
                                          data[alkalinity_name], **calculation.ions_of(data))
            if why:
                self.add_error(alkalinity_name, why)

    def values(self):
        """The values the chart is drawn for: those of a submitted form, DEFAULTS before."""
        return self.cleaned_data if self.is_bound else self.DEFAULTS

    def inputs(self):
        """The keyword arguments of farm/water/calculation.calculate."""
        values = {name: float(value) if isinstance(value, Decimal) else value for name, value in self.values().items()}
        if self.ph_conversion:
            values['ph'] = self.ph_conversion['nbs']             # the water's pH on the NBS scale, as everything takes it
        mapped = calculation.inputs_from(values)
        amounts = {reagent.key: values[dose_name(reagent)] for reagent in dosing.REAGENTS
                   if values[dose_name(reagent)]}
        return {**mapped,
                'layers': frozenset(values['layers']), 'chosen': list(values['reagents']),
                'volume': values['volume_m3'], 'amounts': amounts,
                'strengths': {reagent.key: values[strength_name(reagent)] for reagent in dosing.WEIGHED
                              if values[strength_name(reagent)] is not None},
                'ph_bounds': calculation.PhBounds(*(values[name] for name in PH_FIELDS))}

    # -- a unit's or a loop's values --
    @classmethod
    def default_data(cls):
        """DEFAULTS as a submitted form's data, in the language: where a unit's values go in when the address
        holds nothing else."""
        data = QueryDict(mutable=True)
        for name, value in cls.DEFAULTS.items():
            if isinstance(value, list):
                data.setlist(name, value)
            elif value not in (None, ''):
                data[name] = formats.localize_input(value)
        data[cls.DRAWN] = '1'
        return data

    @classmethod
    def fill(cls, data, offers):
        """Puts the values a unit or a loop offers (farm/water/calculation.offers) into a form's data, each at its
        field's precision and in the language."""
        fields = cls().fields
        for name, offer in offers.items():
            step = Decimal(1).scaleb(-fields[name].decimal_places)
            data[name] = '' if offer.value is None else formats.localize_input(offer.value.quantize(step))
        return data


FRESHNESS_TABS = [('freshness', _('Freshness'), ['fresh_hours', 'sample_days', 'ask_change', 'ask_below'])]


class WaterFreshnessForm(AsksLongerFresh, TabbedForm):
    """How long a value of a water parameter says something about the water now (farm.WaterFreshness). Longer than it was is
    asked first (AsksLongerFresh: one box, logged as critical), never refused."""

    tabs = FRESHNESS_TABS
    longer_fresh_tab = 'freshness'

    class Meta:
        model = WaterFreshness
        fields = tab_fields(FRESHNESS_TABS)
        help_texts = {'fresh_hours': _('An older value is shown stale with its age, never OK, and never clears an alarm. '
                                       '1 to 8760 hours (a year). A worked-out value (NH₃-N, NH₄-N) is never fresher '
                                       'than the oldest value it is worked out from (TAN, pH, temperature, salinity), '
                                       'whatever its own hours.'),
                      'sample_days': _('Water chemistry › Waiting for a sample lists the units with fish, and their loops, where '
                                       'it is measured and has no value of the last so many days (1: none today); a sensor’s '
                                       'fresh value counts. Empty: nobody is reminded of it. The program starts with the '
                                       'temperature and the oxygen every day: set your own, with your fish-health service.'),
                      'ask_change': _('In the parameter’s own unit. A value typed further than this from the last one taken at '
                                      'the point in the 30 days before it is asked about, never refused (8.0 typed as 28.0). '
                                      'Empty: never asked. The program starts wide: set your own, with your fish-health '
                                      'service.'),
                      'ask_below': _('In the parameter’s own unit. A value typed below this is asked about, never refused, unless the '
                                     'last one at the point was below it too: it may be right in another unit (2 mmol/L of alkalinity '
                                     'is 100 mg/L as CaCO₃). Empty: never asked.')}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not parameters.get(self.instance.parameter).measured:        # worked out: nobody samples it or types it
            del self.fields['sample_days'], self.fields['ask_change'], self.fields['ask_below']

    def clean(self):
        cleaned = super().clean()
        if cleaned.get('fresh_hours'):
            self.ask_longer_fresh(cleaned['fresh_hours'] * 3600, self.initial['fresh_hours'] * 3600)
        return cleaned
