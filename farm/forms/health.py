"""The health forms: a medicine (Setup › Reference data › Medicines) and a health event (Operations › Health
events), each a tab's form on core.crud; a treatment, its last day and a sea-lice count, each one call of the
health service (farm/health/services.py) as the stock's dialogs are of theirs (farm/forms/stock.py: the token,
the farm's today, the service's reasons on their fields)."""
import uuid

from django import forms
from django.core.exceptions import ValidationError
from django.forms.models import apply_limit_choices_to_to_formfield
from django.utils.translation import gettext_lazy as _, ngettext_lazy

from core.crud import BoundedModelForm, RowFormSet, TabbedForm, tab_fields
from core.dates import on_clock_or_earlier
from core.formsets import inlineformset_factory
from core.widgets import EMPTY_CHOICE

from ..health import cases, diseases, effect, prescriptions, read as health_read, services
from ..models import (
    HealthEvent, LiceCount, Medicine, MedicineWithdrawal, Site, Species, Supplier, Tank, Treatment, TreatmentEffect,
    WithdrawalCaseStep,
)
from ..models.site import zone_of
from ..models.treatment_effect import EffectResult
from ..models.withdrawal_case import TOLD, FishOutcome
from ..models.health import (
    OUTSIDE_FIELDS, PAPERWORK_FIELDS, PRESCRIBED_WITHDRAWAL, PRESCRIPTION_FIELDS, SAME_SPECIES_MESSAGE, MedicineSource, SampledFor,
    WithdrawalBasis,
)
from ..models.handling import HandlingKind
from ..models.species import in_reading_order
from ..stock.dates import site_earliest, site_today, sites_of, too_old
from ..stock.read import day_shown, offered_day
from ..stock.services import refuse_withheld
from .stock import (
    DATE, DECIMAL, NOTES, Acknowledged, EventChoice, MedicineChoice, Sedated, ServiceErrors, VoidForm, handling_ack_field,
)
from .water import SiteClockField


def supplier_label(supplier):
    """A supplier in a list, with its status when it is not active."""
    if supplier.status == Supplier.Status.ACTIVE:
        return str(supplier)
    return f'{supplier} · {supplier.get_status_display()}'


def unit_label(unit):
    """T-01 · Pen 1 · Bergen"""
    site = unit.production_department.site
    return ' · '.join(part for part in (unit.code, unit.name, site.name if site else '') if part)


class UnitsChoice(forms.ModelMultipleChoiceField):
    widget = forms.CheckboxSelectMultiple

    def label_from_instance(self, unit):
        """A unit whose fish left longer ago than other records may be dated says so (farm.health.views: `gone`)."""
        return f"{unit_label(unit)} · {_('no fish there now')}" if getattr(unit, 'gone', False) else unit_label(unit)


class UnitChoice(forms.ModelChoiceField):
    def label_from_instance(self, unit):
        return unit_label(unit)


# ---- medicines ----------------------------------------------------------------------------------------
MEDICINE_FORM_TABS = [
    ('basic', _('Basic info'), ['name', 'marketing_authorisation', 'kind', 'administration', 'active_substance',
                                'lice_report_code', 'strength_value', 'strength_unit', 'manufacturer',
                                'prescription_only', 'status']),
    ('notes', _('Notes'), ['notes']),
]


class MedicineForm(TabbedForm):
    """The medicine dialog. Its withdrawal is a list of rows of its own, per species, on the Withdrawal tab
    (MedicineWithdrawalFormSet, saved separately once the medicine exists)."""

    rare = ('lice_report_code', 'manufacturer')
    again = ()

    tabs = MEDICINE_FORM_TABS

    class Meta:
        model = Medicine
        fields = tab_fields(MEDICINE_FORM_TABS)
        localized_fields = ['strength_value']
        help_texts = {
            'name': _('The product name, as on the pack, e.g. Salmosan vet.'),
            'marketing_authorisation': _('The MT number, when the medicine has one.'),
            'administration': _('How it is given; a treatment with it uses the same method.'),
            'active_substance': _('As the SPC names it, e.g. azamethiphos.'),
            'lice_report_code': _('A sea-lice medicine only: its substance as Mattilsynet’s weekly lice report '
                                  'names it.'),
            'manufacturer': _('A supplier of medicines and vaccines (Purchasing › Suppliers).'),
            'status': _('Active: a new treatment can use it. Inactive: kept for the treatments that used it.'),
        }
        widgets = {
            'name': forms.TextInput(attrs={'placeholder': _('e.g. Salmosan vet.')}),
            'strength_value': forms.TextInput(attrs=DECIMAL),
            'notes': NOTES,
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['kind'].choices = [('', _('Select a kind'))] + list(Medicine.Kind.choices)
        self.fields['administration'].choices = [('', _('Select how it is given'))] + list(
            Medicine.Administration.choices)
        self.fields['lice_report_code'].choices = [('', _('Not a sea-lice medicine'))] + list(
            Medicine.LiceSubstance.choices)
        self.fields['strength_unit'].choices = [EMPTY_CHOICE] + list(Medicine.StrengthUnit.choices)
        manufacturer = self.fields['manufacturer']
        manufacturer.empty_label = _('None')
        manufacturer.label_from_instance = supplier_label


class MedicineWithdrawalForm(BoundedModelForm):
    """One row of a medicine's withdrawal: the species (empty: every species without a row of its own), the
    degree-days and the days as the SPC states them, the farm's safety margin on top, where the values are from (asked,
    with no default: the minimum in degree-days applies to a row the vet has set, LAW-4), the largest dose and the length of a
    course the SPC states them for, and a note."""

    class Meta:
        model = MedicineWithdrawal
        fields = ['species', 'degree_days', 'days', 'safety_margin_pct', 'basis', 'dose_value', 'dose_unit', 'length_min',
                  'length_max', 'note']
        localized_fields = ['degree_days', 'safety_margin_pct', 'dose_value']
        widgets = {
            'degree_days': forms.TextInput(attrs={**DECIMAL, 'placeholder': _('e.g. 150')}),
            'days': forms.NumberInput(attrs={'placeholder': _('e.g. 7')}),
            'safety_margin_pct': forms.TextInput(attrs={**DECIMAL, 'placeholder': _('e.g. 20')}),
            'dose_value': forms.TextInput(attrs={**DECIMAL, 'placeholder': _('e.g. 10')}),
            'length_min': forms.NumberInput(attrs={'placeholder': _('e.g. 7')}),
            'length_max': forms.NumberInput(attrs={'placeholder': _('e.g. 10')}),
            'note': forms.TextInput(),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['species'].queryset = in_reading_order(Species.objects)
        self.fields['species'].empty_label = _('All species')
        self.fields['basis'].required = True
        self.fields['basis'].choices = [('', _('Select where it is from')), *WithdrawalBasis.choices]
        self.fields['basis'].error_messages['required'] = _(
            'Say where this withdrawal is from: the product text of the medicine, or the vet when the product text gives none '
            'for these fish.')
        self.fields['dose_unit'].choices = [EMPTY_CHOICE] + list(Treatment.DoseUnit.choices)
        self.fields['safety_margin_pct'].required = False      # empty is none: 0 %
        self.fields['safety_margin_pct'].initial = None         # (the column's default of 0 is not shown on a new row)
        if self.instance._state.adding:
            self.initial.pop('safety_margin_pct', None)         # a new row's margin is empty: left alone, it is blank

    def clean_safety_margin_pct(self):
        margin = self.cleaned_data['safety_margin_pct']
        return 0 if margin is None else margin

    def validate_constraints(self):
        # One row per species spans the whole list, which is saved as a full replace; the formset checks it and the
        # database constraint backs it up. Checking each row against the stored rows would reject keeping a species
        # while replacing its row.
        pass


class BaseMedicineWithdrawalFormSet(RowFormSet):
    default_error_messages = {
        'too_many_forms': ngettext_lazy('A medicine has at most %(num)d row.', 'A medicine has at most %(num)d rows.',
                                        'num'),
    }

    def get_unique_error_message(self, unique_check):
        return str(SAME_SPECIES_MESSAGE)

    def clean(self):
        if not any(self.errors):
            species = [form.cleaned_data.get('species') for form in self.forms
                       if form.cleaned_data and not form.cleaned_data.get('DELETE')]
            if len(species) != len(set(species)):          # the one for every species is None: one only, too
                raise ValidationError(SAME_SPECIES_MESSAGE)
        super().clean()


MedicineWithdrawalFormSet = inlineformset_factory(
    Medicine, MedicineWithdrawal, form=MedicineWithdrawalForm, formset=BaseMedicineWithdrawalFormSet,
    can_delete=True, max_num=50,
)


# ---- health events ------------------------------------------------------------------------------------
HEALTH_EVENT_FORM_TABS = [
    ('event', _('Event'), ['site', 'units', 'date', 'kind', 'signs']),
    ('diagnosis', _('Diagnosis'), ['diagnosis', 'confirmation', 'serious_welfare']),
    ('examination', _('Examination'), ['examined_by', 'vet', 'assessed_on', 'reassessed_on', 'lab',
                                       'lab_reference', 'findings', 'recommendations']),
    ('closing', _('Closing'), ['closed_on', 'outcome']),
]


class HealthEventForm(TabbedForm):
    """A health event: where and what (the site chosen once, some of its units or the whole site), the
    diagnosis, the examination, and its closing. That Mattilsynet was told is the filing of a notice (Production ›
    Reports), not a field here. The units are the site's:
    choosing the site renders the form again with them (refresh_on). Its date follows the farm's date rule
    when it is entered or changed."""

    mine = 'site'

    tabs = HEALTH_EVENT_FORM_TABS
    fixed_after_creation = ('site',)
    refresh_on = ('site',)

    class Meta:
        model = HealthEvent
        fields = tab_fields(HEALTH_EVENT_FORM_TABS)
        field_classes = {'units': UnitsChoice}
        widgets = {'date': DATE, 'closed_on': DATE, 'assessed_on': DATE, 'reassessed_on': DATE, 'findings': NOTES,
                   'recommendations': NOTES, 'outcome': NOTES}
        help_texts = {
            'units': _('Leave all unticked when it concerns the whole site.'),
            'diagnosis': _('A listed disease is notified to Mattilsynet at once, already on suspicion, by whoever suspects it, not '
                           'the manager alone (dyrehelseforskriften § 7): the event’s page offers to start the notice. “Other '
                           'diagnosis”: could it be a new infectious disease? Then notify at once too.'),
            'examined_by': _('The vet or fish-health biologist, or who observed it.'),
            'vet': _('A supplier of veterinary and fish health services (Purchasing › Suppliers).'),
            'assessed_on': _('The day a vet or fish-health biologist assessed the whole site: as soon as possible when mortality '
                             'is abnormal, the fish show other signs of disease, or they grow much less, and nobody knows why '
                             '(dyrehelseforskriften § 7).'),
            'reassessed_on': _('If it goes on without a clear cause: a new assessment within 14 days. If the cause is still '
                               'unclear after it, Mattilsynet is to be told at once: the notice is then on the due list.'),
            'serious_welfare': _('Mattilsynet is told at once of what had serious consequences for the fish: many of them dead, '
                                 'weakened or hurt, by disease, handling, a treatment, the water or a failure, whether or not the '
                                 'cause is known, and of a slow worsening too (akvakulturdriftsforskriften § 14). Yes puts it '
                                 'first on the overviews until the notice is recorded.'),
            'lab': _('A supplier of laboratory analyses.'),
        }

    def __init__(self, *args, editor=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.editor = editor                      # who writes it (HealthEventResource.form): the guard asks as them
        self.fields['site'].queryset = Site.objects.order_by('name')
        self.fields['kind'].choices = [('', _('Select a kind'))] + list(HealthEvent.Kind.choices)
        # a listed disease with its list and the fish it is listed for (LAW-21)
        self.fields['diagnosis'].choices = [('', _('No diagnosis'))] + [
            (disease.code, f'{disease.name} · {disease.listing_label}' if disease.listing else disease.name)
            for disease in diseases.CATALOGUE]
        self.fields['serious_welfare'].widget.choices = [('unknown', _('Not answered')), ('true', _('Yes: tell Mattilsynet at once')),
                                                         ('false', _('No'))]
        self.fields['confirmation'].choices = [EMPTY_CHOICE] + list(HealthEvent.Confirmation.choices)
        for name in ('vet', 'lab'):
            self.fields[name].empty_label = _('None')
            self.fields[name].label_from_instance = supplier_label
        self.site = self.instance.site if self.instance.site_id else self.current('site')
        units = self.fields['units']
        units.queryset = (Tank.objects.filter(production_department__site=self.site)
                          .select_related('production_department__site').order_by('code')
                          if self.site is not None else Tank.objects.none())
        if self.site is None:
            units.help_text = _('Choose the site first.')

    def clean(self):
        cleaned = super().clean()
        day, site = cleaned.get('date'), self.site
        units = {unit.pk for unit in cleaned.get('units') or ()}
        edited = not self.instance._state.adding
        if edited:
            # the units the event has, as stored: the form's choices are read as the person, so a tank hidden from them
            # is not offered, and an edit sent without it was asked of no unit at all (the guard's inputs, M1's class)
            units |= set(HealthEvent.units.through.objects.filter(healthevent_id=self.instance.pk)
                         .values_list('tank_id', flat=True))
        if day is not None and units:
            # first, before anything else is said: an event of these units on that day must be one its writer may read
            # (core-fixes-6a-2 B3; REVIEW-1 of core-fixes-6a, M6: an event dated inside a past cell's days, written
            # through crud past every guard, vanished for its writer into the trial's records)
            if self.editor is None:
                raise TypeError('A health event is checked against who writes it: HealthEventForm(editor=...).')
            refuse_withheld(self.editor, units, [(HealthEvent, [self.instance.pk])] if edited else (),
                            dated=(HealthEvent, day), message=services.WITHHELD)
        changed = self.instance._state.adding or day != self.instance.date
        if day is not None and site is not None and changed:
            if day > site_today(site):
                self.add_error('date', _('The date cannot be in the future.'))
            elif day < site_earliest(site):
                self.add_error('date', too_old(_('Operations can be dated at most %(days)d days back.')))
        return cleaned


# ---- treatments ---------------------------------------------------------------------------------------
def source_choices():
    """Where the medicine came from, asked with no default (SPEC 4.1): left unsaid, it is a warning gone past."""
    return [('', _('Select where it came from'))] + list(MedicineSource.choices)


SOURCE_HELP = _('From the store: its amount is what is taken from the store, after saving. Brought for this treatment: '
                'say who supplied it. Not said: the treatment is saved and marked until the paperwork is completed.')
PAPERWORK_HELP = {
    'medicine_source': SOURCE_HELP,
    'outside_lots': _('The lot numbers on the packs, when known.'),
    'outside_reference': _('The delivery note or invoice the medicine came with.'),
    'amount_value': _('The amount of the medicine used, as the lice report asks for it; empty for a medicine '
                      'from the store (what is taken from the store).'),
    'prescription_ref': _('The prescription’s number, for a prescription-only medicine.'),
    'withdrawal_degree_days': _('What the vet wrote on the prescription, in degree-days, in days or both; 0 when it says none. '
                                'The longer of it and the product’s withdrawal holds the fish.'),
}


# What a treatment entered again is offered of the one it stands in for (its units apart).
OFFERED_AGAIN = ('method', 'medicine', 'reason', 'start_date', 'end_date', 'dose_value', 'dose_unit', 'amount_value', 'amount_unit',
                 'bath_minutes', 'medicine_source', 'outside_supplier', 'outside_lots', 'outside_reference', 'prescribed_by',
                 'prescription_ref', *PRESCRIBED_WITHDRAWAL, 'vet', 'health_event', 'partial_reason', 'notes')


class TreatmentForm(ServiceErrors, BoundedModelForm):
    """A treatment: the units (those with fish now or once, of one site), how and with what, its first and last day,
    the dose and the amount used, the prescription and the vet, where the medicine came from (with who supplied one
    brought for it), the health event it answers, notes."""

    rare = ('vet', 'health_event', 'partial_reason', 'notes')

    token = forms.UUIDField(widget=forms.HiddenInput)
    units = UnitsChoice(label=_('Units'), queryset=Tank.objects.none())
    medicine = MedicineChoice(label=_('Medicine'), queryset=Medicine.objects.none(), required=False)
    health_event = EventChoice(label=_('Health event'), queryset=HealthEvent.objects.none(), required=False)

    service_fields = {'date': 'start_date'}

    class Meta:
        model = Treatment
        fields = ['units', 'method', 'medicine', 'reason', 'start_date', 'end_date', 'dose_value', 'dose_unit',
                  'amount_value', 'amount_unit', 'bath_minutes', 'medicine_source', 'outside_supplier', 'outside_lots',
                  'outside_reference', *PRESCRIPTION_FIELDS, 'vet', 'health_event', 'partial_reason', 'notes']
        widgets = {'start_date': DATE, 'end_date': DATE, 'notes': NOTES, 'dose_value': forms.TextInput(attrs=DECIMAL),
                   'amount_value': forms.TextInput(attrs=DECIMAL), 'withdrawal_degree_days': forms.TextInput(attrs=DECIMAL)}
        localized_fields = ['dose_value', 'amount_value', 'withdrawal_degree_days']
        help_texts = {
            'method': _('A bath, medicated feed, injection or dip is given with a medicine, the way the medicine '
                        'is given; the others without one.'),
            'start_date': _('The first day of the course, planned up to 28 days ahead.'),
            'end_date': _('The last day of the course, planned up to 28 days ahead. The withdrawal counts from it.'),
            **PAPERWORK_HELP,
            'dose_value': _('As prescribed, in mg of the active substance or in mL of the medicine.'),
            'bath_minutes': _('A bath, a dip or a freshwater bath only.'),
            'partial_reason': _('When a medicine against sea lice is given in some of the site’s units only: why it is obviously '
                                'unnecessary in the others (lakselusforskriften § 9).'),
        }

    def __init__(self, *args, units, unit=None, replaced=None, **kwargs):
        """`replaced`: the treatment it is entered again in place of, corrected (`?replaces=`): what that one said is offered, and
        a live one, voided in the same save, asks what was wrong with it."""
        super().__init__(*args, instance=Treatment(), **kwargs)
        self.fields['token'].initial = uuid.uuid4()
        self.fields['replaces'] = forms.ModelChoiceField(queryset=health_read.enterable_again(), required=False,
                                                         widget=forms.HiddenInput)
        self.replaced = replaced
        self.fields['units'].queryset = units
        self.fields['handling_ack'] = handling_ack_field(HandlingKind.TREATMENT)
        self._handling = None
        today = offered_day(unit)        # none for a unit that is empty now: the course is of days its fish were there
        # A new record's own empty dates would win over the farm's today (as the feeding form says).
        self.initial.update({'start_date': today, 'end_date': today})
        if unit is not None:
            self.initial['units'] = [unit.pk]
        active = Medicine.objects.filter(status=Medicine.Status.ACTIVE)
        if replaced is not None:
            if replaced.medicine_id:
                active |= Medicine.objects.filter(pk=replaced.medicine_id)    # what was given may be off the list since
            self.initial.update({'replaces': replaced.pk, 'units': [each.pk for each in replaced.units.all()],
                                 **{name: getattr(replaced, Treatment._meta.get_field(name).attname) for name in OFFERED_AGAIN}})
        self.fields['medicine'].queryset = active.prefetch_related('withdrawals__species')
        # the events that concern the treated units (farm.health.read.concerning, the one rule), open or closed within the
        # backdating window, as a mortality or a cull offers them, or since the course's first day when that is before it
        since = min(map(site_earliest, set(sites_of(units))), default=site_earliest(None))
        since = min(since, self.current('start_date') or since)
        self.fields['health_event'].queryset = health_read.concerning(
            units.values('pk'), closed_since=since, named=replaced.health_event_id if replaced is not None else None).select_related(
            'site')
        self.fields['method'].choices = [('', _('Select a method'))] + list(Treatment.Method.choices)
        self.fields['reason'].choices = [('', _('Select a reason'))] + list(Treatment.Reason.choices)
        self.fields['dose_unit'].choices = [EMPTY_CHOICE] + list(Treatment.DoseUnit.choices)
        self.fields['amount_unit'].choices = [EMPTY_CHOICE] + list(Treatment.AmountUnit.choices)
        self.fields['vet'].empty_label = _('None')
        self.fields['vet'].label_from_instance = supplier_label
        self.fields['medicine_source'].choices = source_choices()
        self.fields['outside_supplier'].empty_label = _('Not said')
        self.fields['outside_supplier'].label_from_instance = supplier_label
        if replaced is not None and not replaced.is_deleted:
            self.fields['void_reason'] = Treatment._meta.get_field('void_reason').formfield(
                required=True, label=_('What was wrong'),
                help_text=_('The treatment recorded before is voided with this reason when you save.'))

    @property
    def handling(self):
        """The fast before the treatment, for the units, first day and method as entered (else as offered):
        farm.health.services.handling, shown by the handling panel with its box."""
        if self._handling is None:
            data = getattr(self, 'cleaned_data', {})
            units = data.get('units')
            if units is None:
                chosen = {str(pk) for pk in (self['units'].value() or [])}
                units = [unit for unit in self.fields['units'].queryset if str(unit.pk) in chosen]
            # nothing of a day a treatment of these units would be hidden on (core-fixes-6 A1: the service's guard);
            # `own`: the seal's other parent, the batch it came with, is of a record with no units
            day = day_shown(units, data.get('start_date') or self.current('start_date'), Treatment, own=True)
            method = data.get('method') or self['method'].value()
            medicine = data.get('medicine') if 'medicine' in data else self.current('medicine')
            reason = data.get('reason') or self['reason'].value()
            source = data['medicine_source'] if 'medicine_source' in data else self['medicine_source'].value()
            supplier = data['outside_supplier'] if 'outside_supplier' in data else self.current('outside_supplier')
            said = {name: data[field] if field in data else self.current(field) for name, field in (
                ('last_day', 'end_date'), ('amount', 'amount_value'), ('amount_unit', 'amount_unit'),
                ('dose_value', 'dose_value'), ('dose_unit', 'dose_unit'), ('prescribed_by', 'prescribed_by'),
                ('prescription_ref', 'prescription_ref'), ('partial_reason', 'partial_reason'),
                ('bath_minutes', 'bath_minutes'), ('prescribed_degree_days', 'withdrawal_degree_days'),
                ('prescribed_days', 'withdrawal_days'))}
            said['without'] = self.replaced.pk if self.replaced is not None else None
            self._handling = services.handling(list(units), day, method, medicine,
                                               reason if reason in Treatment.Reason.values else None,
                                               source if source in MedicineSource.values else '', supplier, **said)
            self.fields['handling_ack'].widget.fingerprint = self._handling.fingerprint
        return self._handling

    def current(self, name):
        """A field's value as the form has it now (posted or offered), cleaned; None when it is not valid."""
        try:
            return self.fields[name].clean(self[name].value())
        except ValidationError:
            return None

    def save(self, user):
        data = self.cleaned_data
        return services.record_treatment(
            user, units=list(data['units']), method=data['method'], reason=data['reason'],
            start_date=data['start_date'], end_date=data['end_date'], medicine=data['medicine'],
            dose_value=data['dose_value'], dose_unit=data['dose_unit'], amount_value=data['amount_value'],
            amount_unit=data['amount_unit'], bath_minutes=data['bath_minutes'], prescribed_by=data['prescribed_by'],
            prescription_ref=data['prescription_ref'], withdrawal_degree_days=data['withdrawal_degree_days'],
            withdrawal_days=data['withdrawal_days'], vet=data['vet'], health_event=data['health_event'],
            medicine_source=data['medicine_source'], outside_supplier=data['outside_supplier'],
            outside_lots=data['outside_lots'], outside_reference=data['outside_reference'],
            partial_reason=data['partial_reason'], notes=data['notes'], handling_ack=data['handling_ack'],
            token=data['token'], withdrawal_ack=data['withdrawal_ack'], replaces=data['replaces'],
            void_reason=data.get('void_reason', ''))


def dose_acknowledgement():
    """The box that saves an amount of medicine far from its dose (farm/health/dose.py)."""
    return forms.BooleanField(
        label=_('The amount and the dose are right'), required=False,
        help_text=_('Tick it only when both were checked, with your vet if in doubt. Going on is logged as critical.'))


class PaperworkForm(Acknowledged, ServiceErrors, forms.Form):
    """Complete the paperwork (SPEC 4.7; LAW-6): the details of a treatment's medicine record that are still empty, and
    only those (a recorded value is never changed here): the source while it is not said, and while the medicine may be or
    is brought for the treatment, who supplied it, its lots and its document; the amount used, unless it is what was taken
    from the store; who prescribed a prescription-only medicine, the prescription's number and the withdrawal it gives. An amount far from what the
    dose gives is asked about (`dose_ack`)."""

    ack_fields = ('dose_ack',)

    def __init__(self, *args, treatment, **kwargs):
        super().__init__(*args, **kwargs)
        self.treatment = treatment
        fields = {}
        for name in PAPERWORK_FIELDS:
            if name in OUTSIDE_FIELDS and treatment.medicine_source not in ('', MedicineSource.OUTSIDE):
                continue
            if name in ('amount_value', 'amount_unit') and (treatment.medicine_source == MedicineSource.STORE
                                                            or health_read.running(treatment)):
                continue
            if name in PRESCRIPTION_FIELDS and not (treatment.medicine and treatment.medicine.prescription_only):
                continue
            # the withdrawal on the prescription is said by either of its two: then the other is not missing
            if any(getattr(treatment, each) not in (None, '') for each in (PRESCRIBED_WITHDRAWAL if name in PRESCRIBED_WITHDRAWAL else (name,))):
                continue
            typed = ({'localize': True, 'widget': forms.TextInput(attrs=DECIMAL)}
                     if name in ('amount_value', 'withdrawal_degree_days') else {})
            field = Treatment._meta.get_field(name).formfield(required=False, **typed)
            apply_limit_choices_to_to_formfield(field)
            if name in PAPERWORK_HELP:
                field.help_text = PAPERWORK_HELP[name]
            fields[name] = field
        if 'medicine_source' in fields:
            fields['medicine_source'].choices = source_choices()
        if 'outside_supplier' in fields:
            fields['outside_supplier'].empty_label = _('Not said')
            fields['outside_supplier'].label_from_instance = supplier_label
        if 'amount_unit' in fields:
            fields['amount_unit'].choices = [EMPTY_CHOICE] + list(Treatment.AmountUnit.choices)
            fields['dose_ack'] = dose_acknowledgement()
        # the paperwork's fields first, the withdrawal guard's box (ServiceErrors) after them
        self.fields = {**fields, **self.fields}

    def save(self, user):
        data = self.cleaned_data
        return services.complete_paperwork(
            user, self.treatment, **{name: data[name] for name in PAPERWORK_FIELDS if name in data},
            dose_ack=data.get('dose_ack', False), withdrawal_ack=data['withdrawal_ack'])


class LastDayForm(ServiceErrors, forms.Form):
    """A treatment's last day, changed. What the change does to the withdrawal (a harvest brought inside it, fish freed)
    the withdrawal guard asks, with its box (ServiceErrors shows it)."""

    end_date = forms.DateField(label=_('Last day'), widget=DATE,
                               help_text=_('The withdrawal counts from the new last day; the change is logged.'))

    def __init__(self, *args, treatment, **kwargs):
        super().__init__(*args, **kwargs)
        self.treatment = treatment
        self.fields['end_date'].initial = treatment.end_date

    def save(self, user):
        return services.change_last_day(user, self.treatment, self.cleaned_data['end_date'],
                                        withdrawal_ack=self.cleaned_data['withdrawal_ack'])


# ---- sea-lice counts ----------------------------------------------------------------------------------
class LiceCountForm(Sedated, ServiceErrors, BoundedModelForm):
    """A sea-lice count: the unit (with fish), the day, the fish examined and the lice of each stage found on
    them, in total; the averages per fish are worked out."""

    rare = ('notes',)

    token = forms.UUIDField(widget=forms.HiddenInput)
    unit = UnitChoice(label=_('Unit'), queryset=Tank.objects.none())

    sampled_for = SampledFor.LICE_COUNT

    class Meta:
        model = LiceCount
        fields = ['unit', 'date', 'fish_counted', 'adult_females', 'mobile', 'attached', 'notes']
        widgets = {'date': DATE, 'notes': NOTES}
        help_texts = {
            'fish_counted': _('How many fish are examined in each cage, week by week, is set in Setup › Reference data › Sea-lice '
                              'limits (lakselusforskriften, Vedlegg 1).'),
            'adult_females': _('All adult female lice found on the fish examined, with or without egg strings.'),
            'mobile': _('Pre-adult lice and adult males, in total.'),
            'attached': _('Copepodids and chalimus, in total.'),
        }

    def __init__(self, *args, units, unit=None, **kwargs):
        super().__init__(*args, instance=LiceCount(), **kwargs)
        self.fields['token'].initial = uuid.uuid4()
        self.fields['unit'].queryset = units
        if unit is not None:
            self.initial['unit'] = unit.pk
        self.initial['date'] = offered_day(unit)

    def save(self, user):
        data = self.cleaned_data
        return self.save_sample(user, data['unit'], lambda _ack: services.record_lice_count(
            user, unit=data['unit'], day=data['date'], fish_counted=data['fish_counted'],
            adult_females=data['adult_females'], mobile=data['mobile'], attached=data['attached'],
            notes=data['notes'], token=data['token']))


class WithdrawalCaseForm(ServiceErrors, BoundedModelForm):
    """What was done about a harvest or a live delivery found inside a withdrawal (farm.health.cases.record): each part when it is
    known. The times are typed on the clock of the site the fish left (`site`)."""

    receiver_told_at = SiteClockField(label=_('Slaughterhouse or receiver told at'), required=False)
    vet_told_at = SiteClockField(label=_('Vet told at'), required=False)
    authority_told_at = SiteClockField(label=_('Mattilsynet told at'), required=False)

    class Meta:
        model = WithdrawalCaseStep
        fields = list(cases.FIELDS)
        widgets = {'not_told': forms.Textarea(attrs={'rows': 2}), 'note': forms.Textarea(attrs={'rows': 2})}
        help_texts = {
            'receiver_told': _('Who you spoke with and where, e.g. the slaughterhouse’s quality manager.'),
            'not_told': _('Only when one of the three is not to be told: which, and why, e.g. what the vet decided.'),
            'outcome': _('When it is known. Fish that went to food after all is said so.'),
        }

    ack_fields = ()

    def __init__(self, *args, case, **kwargs):
        super().__init__(*args, instance=WithdrawalCaseStep(operation=case.operation), **kwargs)
        self.operation, self.zone = case.operation, zone_of(case.site())
        self.fields['outcome'].choices = [('', _('Not known yet')), *FishOutcome.choices]

    def clean(self):
        cleaned = super().clean()
        for name in TOLD:
            wall = cleaned.get(f'{name}_at')
            if wall is not None:
                try:
                    cleaned[f'{name}_at'] = on_clock_or_earlier(wall, self.zone)
                except ValidationError as error:
                    self.add_error(f'{name}_at', error)
        return cleaned

    def save(self, user):
        return cases.record(user, self.operation, **{name: self.cleaned_data[name] for name in cases.FIELDS})


class PrescriptionCopyForm(ServiceErrors, forms.Form):
    """A copy of a treatment's prescription (farm.health.prescriptions.attach)."""

    file = forms.FileField(
        label=_('Copy of the prescription'), widget=forms.FileInput(attrs={'accept': '.pdf,.jpg,.jpeg,.png'}),
        help_text=_('A PDF, or a photo of the paper (JPG or PNG), of up to 20 MB. It is kept for good: prescriptions are kept for at least '
                    'five years (restkontrollforskriften § 8).'))

    def __init__(self, *args, treatment, **kwargs):
        super().__init__(*args, **kwargs)
        self.treatment = treatment

    def save(self, user):
        return prescriptions.attach(user, self.treatment, self.cleaned_data['file'])


class TreatmentEffectForm(ServiceErrors, BoundedModelForm):
    """What a treatment did (farm.health.effect.record): the words and the day of whoever judged it."""

    class Meta:
        model = TreatmentEffect
        fields = list(effect.FIELDS)
        widgets = {'evaluated_on': DATE, 'conclusion': forms.Textarea(attrs={'rows': 3}), 'injuries': forms.Textarea(attrs={'rows': 2})}
        help_texts = {
            'evaluated_by': _('The vet or fish health biologist who judged it, by name.'),
            'injuries': _('What the treatment did to the fish: gill or skin injuries, fish dead of it.'),
            'conclusion': _('Of a poor effect: the likely cause, whether the sensitivity is examined, and what is done now.'),
        }

    ack_fields = ()

    def __init__(self, *args, treatment, **kwargs):
        super().__init__(*args, instance=TreatmentEffect(treatment=treatment), **kwargs)
        self.treatment = treatment
        self.initial.setdefault('evaluated_on', site_today(treatment.units.all()[0].production_department.site))
        self.fields['result'].choices = [EMPTY_CHOICE, *EffectResult.choices]

    def save(self, user):
        return effect.record(user, self.treatment, **{name: self.cleaned_data[name] for name in effect.FIELDS})


class FloorLiftForm(VoidForm):
    """The stock's void form, said of a floor under a medicine withdrawal that is lifted (farm.health.views.lift_floor)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['reason'].label = _('Reason for lifting')
        self.fields['reason'].help_text = _('E.g. “the vet confirmed that the earlier end is right”. The floor stays with its '
                                            'treatment, lifted, with this reason and your name.')
