"""The operation dialogs of Operations › Production units. Each form is one call of the stock service
(farm/stock/services.py): the form checks what it can see (a number, a choice, a date), the service
what needs the ledger (the fish there on that day, the capacity, the unit's status, the species), and
its message lands on the field it concerns (`add_service_error`), never as "please try again".

Every form carries a token: sent twice (a double click), it records the operation once."""
import uuid
from decimal import Decimal

from django import forms
from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.db.models import Q
from django.utils import formats
from django.utils.translation import gettext_lazy as _, ngettext, pgettext_lazy

from core.crud import DRAFT, BoundedModelForm
from core.formsets import formset_factory
from core.text import lower
from core.widgets import CODE, EMPTY_CHOICE, ClockInput, DayInput

from .. import words
from ..handling import check, fasting
from ..health import courses, services as health_services
from ..health.withdrawal import rules_text
from ..models import Batch, HandlingPlanItem, HealthEvent, Medicine, SlaughterFacility, Species, Supplier, Tank, Treatment
from ..models.handling import HandlingKind
from ..models.health import MedicineKind, SampledFor
from ..models.harvest import NOT_FOR_FOOD, HarvestLossReason, HarvestPurpose, needs_facility, offered_facilities
from ..models.species import in_reading_order
from ..models.stock import (
    PROVENANCE_OF_ORIGIN, CullMethod, CullReason, InputStage, MortalityCause, OperationKind, Origin, TransferReason,
    WeightSource, arrivals_from, arriving,
)
from ..models.supplier import SupplyCategory
from ..stock import looked, read as stock_read, services, unusual
from ..templatetags.stock import number

DATE = DayInput()
DECIMAL = {'inputmode': 'decimal'}
NOTES = forms.Textarea(attrs={'rows': 3})
# Whether the fish were given medicine before they came, and what (farm/health/arrival.py): asked of every batch.
MEDICINE_FIELDS = ('medicine_before', 'medicine_given', 'medicine_last_day', 'medicine_prescription', 'medicine_withdrawal_degree_days',
                   'medicine_withdrawal_days')


# The most fish a line of the ledger or a sample holds: what their columns do. A field without it was a server error for
# 3,000,000,000 fish, and everything typed was lost (STK-6; a decimal field says its column's digits itself).
MOST_FISH = 2 ** 31 - 1


class FishField(forms.IntegerField):
    """A number of fish: whole, from `min_value` (1) to what its column holds."""

    def __init__(self, *, min_value=1, **kwargs):
        super().__init__(min_value=min_value, max_value=MOST_FISH, **kwargs)


def share_label(share):
    """A batch in the unit as a choice reads it: B-2026-001 — 3,200 fish · 145.2 g; one that left the unit on a day
    that may still be dated (farm.stock.read.PastShare): B-2026-001 — in the unit until 10.11.2026."""
    if share.past:
        return _('%(batch)s — in the unit until %(date)s') % {
            'batch': share.batch.code, 'date': formats.date_format(share.until, 'DATE_FORMAT')}
    return _('%(batch)s — %(count)s fish · %(weight)s g') % {
        'batch': share.batch.code, 'count': number(share.count), 'weight': number(share.avg_weight_g, 1)}


def batches_help(shares):
    """What the batch choice of a unit says when it offers several: how many batches the unit holds NOW, and that those
    that left it inside the correction window (farm.stock.read.PastShare) can still be chosen for a day they were
    there. The batches that left were counted as held ("This unit holds 2 batches" of an empty unit: review F-09)."""
    shares = list(shares)
    gone = sum(1 for share in shares if share.past)
    held = len(shares) - gone
    if not held:
        return _('This unit holds no fish now: choose the batch that was in it on the day of the record.')
    text = ngettext('This unit holds %(count)d batch: the operation applies to the one chosen.',
                    'This unit holds %(count)d batches: the operation applies to the one chosen.', held) % {'count': held}
    if gone:
        text += ' ' + ngettext('%(count)d batch that left it can still be chosen, for a day it was in the unit.',
                               '%(count)d batches that left it can still be chosen, for a day they were in the unit.',
                               gone) % {'count': gone}
    return text


class Unshown(forms.HiddenInput):
    """A field the form carries but does not draw: the withdrawal guard's box is drawn with its question
    (farm/_withdrawal_change.html), only when there is one."""

    def render(self, name, value, attrs=None, renderer=None):
        return ''


class ServiceErrors:
    """Puts a ValidationError of the stock service on the form: on the field it names when the form has
    it (or on the field the form calls it), otherwise above the form."""

    service_fields = {}
    # The withdrawal guard's refusal (farm.health.withdrawal.WithdrawalChanged): what the write does to the withdrawals,
    # shown with its box by farm/_withdrawal_change.html; None until it asks. The box's value travels in the form's own
    # `withdrawal_ack`, which its save hands to its service: it acknowledges that write only (cross-review 2, 6).
    withdrawal_change = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['withdrawal_ack'] = forms.CharField(required=False, widget=Unshown)

    def add_service_error(self, error):
        self.withdrawal_change = getattr(error, 'change', None) or self.withdrawal_change
        if not hasattr(error, 'error_dict'):
            self.add_error(None, error.messages)
            return
        for key, messages in error.message_dict.items():
            name = self.service_fields.get(key, key)
            shown_apart = name in (NON_FIELD_ERRORS, 'withdrawal_ack')          # the box is the question's own
            self.add_error(name if name in self.fields and not shown_apart else None, messages)


class EnteredAgain:
    """A dialog that can enter a voided operation again in its place (farm/stock/again.py): the voided one's id travels
    hidden, and the service keeps its place in the order of the day (services `_entered_again`)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['replaces'] = forms.ModelChoiceField(
            queryset=stock_read.voided(), required=False, widget=forms.HiddenInput)


def acknowledgement():
    return forms.BooleanField(
        label=_('Go above what the unit, its system or its site may hold'), required=False,
        help_text=_('What is gone past is said here: the unit’s max density, the law’s limits for a unit at sea, its system’s '
                    'max biomass or what the site’s permits allow. Tick it only when that is meant, e.g. for a few days '
                    'before a split. The tick is kept with the operation.'))


def size_mix_acknowledgement():
    """The box that puts batches of very different sizes of one species together (the species' size limit, Setup ›
    Species; farm/stock/services.py, step 5)."""
    return forms.BooleanField(
        label=_('Put batches of different sizes together'), required=False,
        help_text=_('The unit will hold batches of one species further apart in weight than the species allows: the '
                    'bigger fish outcompete the smaller at feeding. Tick it only when that is meant, e.g. for the days '
                    'before a grading.'))


def water_type_acknowledgement():
    """The box that puts fish into water their species is not marked for (farm/stock/services.py, `_other_water`)."""
    return forms.BooleanField(
        label=_('Put the fish in this water'), required=False,
        help_text=_('Tick it only when the unit and the fish are right. When the species does live in this water, mark it on '
                    'Species, and it is not asked again.'))


def fallow_acknowledgement():
    """The box that puts the first production fish on a site at sea before its fallow is over (farm/stock/at_sea.py)."""
    return forms.BooleanField(
        label=_('Put fish on the site before its fallow is over'), required=False,
        help_text=_('Tick it only when Mattilsynet has allowed a shorter fallow for this site, or when these fish belong to '
                    'the production cycle that was there. The tick is kept with the operation.'))


class Acknowledged:
    """A form whose service may ask the person to confirm something unusual (fish above a unit's max
    biomass, batches of very different sizes together, a feeding above the usual rate): each box of `ack_fields` is
    offered once the service asked for it, or when it is ticked already, and the dialog shows them apart from the
    other fields (`shown_acks`), each answering its own question."""

    ack_fields = ('over_capacity_ack',)
    # {a field of `ack_fields` that is no box: the box it belongs to}: shown with it.
    ack_details = {}

    @property
    def ack_field(self):
        return self.ack_fields[0]

    @property
    def ack(self):
        return self[self.ack_field]

    @property
    def shown_acks(self):
        """The boxes to show: those the service asked for, or ticked already, each with its details (`ack_details`)."""
        def shown(name):
            return name in self.errors or bool(self[name].value())
        return [self[name] for name in self.ack_fields
                if name in self.fields and (shown(name) or name in self.ack_details and shown(self.ack_details[name]))]

    @property
    def needs_ack(self):
        return bool(self.shown_acks)


DISEASE_FIELDS = ('listed_disease_ack', 'mattilsynet_permission', 'infection_ack')


class DiseaseAsked(Acknowledged, forms.Form):
    """A dialog that can take fish into a site or out of one (a stocking, a transfer, a grading, a harvest, a delivery):
    where a listed disease is suspected or confirmed at the site, its service asks for the box that goes on, with
    Mattilsynet's permission beside it (LAW-3; farm.stock.services._listed_disease); and where fish leave a unit with an
    open infectious disease or come into one, for a box of its own (`_infected`). It warns, it never refuses."""

    listed_disease_ack = forms.BooleanField(
        label=_('Move the fish although a listed disease is suspected or confirmed'), required=False,
        help_text=_('Tick it only when Mattilsynet has allowed it. Going on is stored with the operation and logged as '
                    'critical.'))
    mattilsynet_permission = forms.CharField(
        label=_('Mattilsynet’s permission'), max_length=200, required=False,
        help_text=_('Its reference and date. Left blank, the activity log says that none was given.'))
    infection_ack = forms.BooleanField(
        label=_('Move the fish although an infectious disease is open in the unit'), required=False,
        help_text=_('Ask whoever is responsible for the fish’s health first. Going on is stored with the operation and logged as '
                    'critical.'))

    ack_fields = DISEASE_FIELDS
    ack_details = {'mattilsynet_permission': 'listed_disease_ack'}

    @property
    def disease(self):
        """What the person answered, as the stock service takes it."""
        return {name: self.cleaned_data[name] for name in DISEASE_FIELDS}


COURSE_FIELDS = ('course_goes_on', 'course_by')


class CourseAsked(DiseaseAsked):
    """A dialog that moves fish (a transfer, a grading): in the middle of a course its service asks whether the course goes on where
    the fish come to, and who goes on with it (farm/health/courses.py)."""

    course_goes_on = forms.ChoiceField(
        label=_('The course of medicine these fish are on'), required=False, widget=forms.RadioSelect,
        choices=[(courses.GOES_ON, _('It goes on where the fish come to')), (courses.ENDS, _('It stops for these fish'))],
        help_text=_('Half a course can bring the illness back and make it resistant: ask the vet before it stops. The withdrawal '
                    'follows the fish either way.'))
    course_by = forms.CharField(
        label=_('Who goes on with it'), max_length=200, required=False,
        help_text=_('Who gives the rest of the course in the new unit, so that somebody knows that it is theirs.'))

    ack_details = {**DiseaseAsked.ack_details, 'course_by': 'course_goes_on'}

    @property
    def course(self):
        """What the person answered, as the stock service takes it."""
        answered = self.cleaned_data['course_goes_on']
        return courses.Answer({'': None, courses.GOES_ON: True, courses.ENDS: False}[answered], self.cleaned_data['course_by'])

    def clean_course_by(self):
        by = self.cleaned_data['course_by']
        if self.cleaned_data.get('course_goes_on') == courses.GOES_ON and not by:
            raise ValidationError(_('Say who goes on with the course.'))
        return by


class AcknowledgeInput(forms.CheckboxInput):
    """The box that acknowledges the handling warnings shown (farm/handling/check.py). Its value is the
    warnings' fingerprint, so a save whose warnings changed meanwhile is not taken as acknowledged; it shows
    ticked only when what was posted is what is shown now."""

    fingerprint = ''

    def get_context(self, name, value, attrs):
        if value and value == self.fingerprint:
            attrs = {**(attrs or {}), 'checked': True}
        return super(forms.CheckboxInput, self).get_context(name, self.fingerprint, attrs)

    def value_from_datadict(self, data, files, name):
        return data.get(name, '')


def handling_ack_field(kind, operation=None):
    """The box to go on past the handling warnings shown; its value is their fingerprint (AcknowledgeInput). Only a
    handling whose fish leave the farm (a harvest, a live delivery: check.asks_withdrawal) can be warned of a medicine
    withdrawal, so only its box says that fish under one must not go to food."""
    stored = _('Going on is stored with what is shown here and logged as critical.')
    if check.asks_withdrawal(kind, operation):
        stored = _('Fish under a medicine withdrawal must not go to food. Going on is stored with what is shown '
                   'here and logged as critical.')
    return forms.CharField(label=_('Go on despite these warnings'), required=False, widget=AcknowledgeInput,
                           help_text=stored)


class HandlingChecked:
    """A dialog whose save runs the handling check (a harvest, a transfer, a grading): the panel shows what the
    check finds for the date and batch of the form (`handling`), and, with warnings, the box to go on past
    them, which the service reads (`handling_ack`)."""

    handling_kind = None
    operation = None         # the stock operation, when its withdrawal is asked otherwise than its kind's (a delivery)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['handling_ack'] = handling_ack_field(self.handling_kind, self.operation)
        self._handling = None

    @property
    def checked_day(self):
        """The day the check is of: the one entered, else the one offered. A draft's is still the text typed (`starts_from`):
        read as the save reads it, so a day whose records the person may not see is not checked (`clean_date`)."""
        day = getattr(self, 'cleaned_data', {}).get('date') or self.initial.get('date')
        if isinstance(day, str):
            try:
                day = stock_read.day_shown([self.unit], self.fields['date'].clean(day))
            except ValidationError:
                day = None
        return day or self.fields['date'].initial

    @property
    def handling(self):
        """The check for the form's date and batch as entered (else as offered): farm.handling.check.assess."""
        if self._handling is None:
            data = getattr(self, 'cleaned_data', {})
            day = self.checked_day
            batch = data.get('batch')
            if batch is None:
                share = self.present.get(str(self.initial.get('batch', ''))) or self.only_batch
                batch = share.batch if share is not None else None
            if day is None:
                # No day yet (a unit that is empty now offers none): the check is of the record's day, so it waits.
                self._handling = check.Assessment(self.handling_kind, self.unit, None, batch, notes=[
                    _('Choose the date first: the fast and the medicine withdrawal are checked for that day.')])
            else:
                # a plan of that day with a time: the fast is counted to it, as the service counts it (L9); a post
                # that names no plan is counted as the service counts it, to 00:00, whatever the dialog was opened from
                plan = data['plan_item'] if 'plan_item' in data else getattr(self, 'plan', None)
                self._handling = check.assess(self.handling_kind, self.unit, day, batch, operation=self.operation,
                                              at=fasting.at_of(plan, day))
            self.fields['handling_ack'].widget.fingerprint = self._handling.fingerprint
        return self._handling


class MedicineChoice(forms.ModelChoiceField):
    def label_from_instance(self, medicine):
        """Salmosan vet. · azamethiphos · bath · 150 degree-days"""
        return ' · '.join([str(medicine), medicine.active_substance,
                           lower(medicine.get_administration_display()), rules_text(medicine)])


class Sedated(forms.Form):
    """A dialog of a sample of a unit's fish (a sea-lice count, a weighing): what they were sedated with, if they were. Naming it
    records the treatment it is, with the withdrawal it puts on the unit (farm.health.services.sampled; the vet's finding 14), and what
    that asks is asked here."""

    sampled_for = ''
    sedation = None         # the treatment the save made

    sedated_with = MedicineChoice(
        label=_('Sedated with'), queryset=Medicine.objects.none(), required=False, empty_label=_('No sedative'),
        help_text=_('A sedative or an anaesthetic the fish were given for this. It is recorded as a treatment of the unit when you '
                    'save, and the unit waits out its withdrawal before a harvest. One that is not in the list is added first '
                    'on Setup › Reference data › Medicines, as an anaesthetic.'))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['sedated_with'].queryset = health_services.sedatives().prefetch_related('withdrawals__species')
        self.fields['handling_ack'] = handling_ack_field(HandlingKind.TREATMENT)
        self.service_fields = {**self.service_fields, 'medicine': 'sedated_with', 'units': 'date', 'start_date': 'date'}
        self._sedation_asks = None
        if 'notes' in self.fields:
            self.order_fields([*(name for name in self.fields if name not in ('notes', 'sedated_with')), 'sedated_with', 'notes'])

    def _typed(self, name):
        try:
            return self.fields[name].clean(self[name].value())
        except ValidationError:
            return None

    @property
    def handling_kind(self):
        return HandlingKind.TREATMENT if self.handling is not None else None

    @property
    def handling(self):
        """What the sedation asks (farm.health.services.sedation_asks); None while none is named."""
        medicine = self._typed('sedated_with')
        unit = getattr(self, 'unit', None) or ('unit' in self.fields and self._typed('unit')) or None
        if medicine is None or unit is None:
            return None
        if self._sedation_asks is None:
            day = stock_read.day_shown([unit], self._typed('date'), Treatment, own=True)
            self._sedation_asks = health_services.sedation_asks(unit, day, medicine, self.sampled_for)
            self.fields['handling_ack'].widget.fingerprint = self._sedation_asks.fingerprint
        return self._sedation_asks

    def save_sample(self, user, unit, write):
        """The sample `write(withdrawal_ack)` records, and the sedation it names."""
        data = self.cleaned_data
        record, self.sedation = health_services.sampled(
            user, write, unit=unit, day=data['date'], medicine=data['sedated_with'], sampled_for=self.sampled_for,
            handling_ack=data['handling_ack'], withdrawal_ack=data['withdrawal_ack'])
        return record


class FiguresAsked:
    """A dialog whose figures are asked about when they look typed wrong: the box that says they are right, whose value is the
    fingerprint of the questions shown. Goes with `Acknowledged`, which shows the box once it is asked for."""

    figures_help = _('Check them against the unit and what you counted or weighed. Going on is stored with what is shown '
                     'here and logged as critical.')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['unusual_ack'] = forms.CharField(
            label=_('The figures are right'), required=False, widget=AcknowledgeInput, help_text=self.figures_help)

    def add_service_error(self, error):
        # Another question asked after these were answered: the box stays ticked, with what was answered (the service reads it again).
        self.fields['unusual_ack'].widget.fingerprint = getattr(error, 'unusual', self.cleaned_data.get('unusual_ack', ''))
        super().add_service_error(error)


class LooksWrong(FiguresAsked):
    """A stock operation's (farm/stock/unusual.py: a zero too many, the wrong unit, yesterday's date), with the day the dialog was
    opened, at the farm, travelling hidden."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['opened_on'] = forms.DateField(required=False, widget=forms.HiddenInput)

    @property
    def answer(self):
        """What the person says to the service's questions (farm.stock.unusual.Answer)."""
        return unusual.Answer(self.cleaned_data['unusual_ack'], self.cleaned_data['opened_on'])


class OperationForm(LooksWrong, Acknowledged, EnteredAgain, ServiceErrors, forms.Form):
    """An operation on the fish of one unit: the batch (to choose when the unit holds more than one), the
    date (the farm's today by default) and notes."""

    rare = ('notes',)

    token = forms.UUIDField(widget=forms.HiddenInput)
    batch = forms.ChoiceField(label=_('Batch'))
    date = forms.DateField(label=_('Date'), widget=DATE)
    notes = forms.CharField(label=_('Notes'), max_length=2000, required=False, widget=NOTES)

    service_fields = {'unit': NON_FIELD_ERRORS, 'species': NON_FIELD_ERRORS, 'destinations': NON_FIELD_ERRORS,
                      'replaces': NON_FIELD_ERRORS}
    ack_fields = ('unusual_ack',)
    unit_by_unit = False     # recorded unit after unit, walking: the dialog offers to save and go on to the next (farm/onward.py)
    rows = None          # the formset of the units the fish go into, for a transfer or a grading
    rows_label = ''
    # Fields whose change renders the dialog again from what was entered, saving nothing (data-refresh; a weighing
    # shows the batch's estimated weight on the day chosen and how the weight entered compares with it).
    refresh_on = ()

    def __init__(self, *args, unit, present, events=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.unit = unit
        if 'health_event' in self.fields:
            # The health events the deaths may belong to (`events`), for people who may read them; else none.
            if events is None:
                del self.fields['health_event']
            else:
                self.fields['health_event'].queryset = events
        self.present = {str(share.batch.pk): share for share in present}
        field = self.fields['batch']
        choices = [(pk, share_label(share)) for pk, share in self.present.items()]
        if len(choices) == 1:
            field.choices = choices
            field.initial = choices[0][0]
            field.widget = forms.HiddenInput()
        else:
            field.choices = [('', _('Select a batch')), *choices]
            field.help_text = batches_help(self.present.values())
        # The farm's today, while the unit holds fish. A unit that is empty now is recorded for a day it held them
        # (flow fault S-04): no day is assumed, the person gives it.
        self.fields['date'].initial = None if self.past and len(self.past) == len(self.present) else \
            services.local_today(unit)
        self.fields['opened_on'].initial = services.local_today(unit)
        self.fields['token'].initial = uuid.uuid4()
        for name in self.refresh_on:
            self.fields[name].widget.attrs['data-refresh'] = DRAFT

    def starts_from(self, values):
        """What the dialog shows before it is posted: what was entered so far (a draft, `refresh_on`) or what the voided record
        it is entered again in place of said (farm.stock.again). It goes before what the dialog, or its plan, offers."""
        self.initial.update(values)
        # "The figures are right", ticked before the draft, stays ticked, as after a refusal: the service reads it again
        self.fields['unusual_ack'].widget.fingerprint = values.get('unusual_ack', '')

    def clean_date(self):
        """The day, refused when a record of this unit dated then would be hidden from the person looking (the guard
        of every stock write, farm.stock.services.refuse_withheld, asked by the dialog: core-fixes-6 A1): so its panel
        reads nothing of that day (the fast and the withdrawal, `HandlingChecked.handling`; the weighing's estimate)."""
        day = self.cleaned_data['date']
        if stock_read.day_shown([self.unit], day) is None:
            raise ValidationError(services.GUARD)
        return day

    @property
    def only_batch(self):
        """The one batch in the unit, shown instead of a choice."""
        return next(iter(self.present.values())) if len(self.present) == 1 else None

    @property
    def past(self):
        """The batches offered that are no longer in the unit: they left it on a day that may still be dated."""
        return [share for share in self.present.values() if share.past]

    def clean_batch(self):
        return self.present[self.cleaned_data['batch']].batch


class EventChoice(forms.ModelChoiceField):
    """A health event in a list: what and when, and its site."""

    def label_from_instance(self, event):
        return f'{event} · {event.site}'


def event_field():
    return EventChoice(label=_('Health event'), queryset=HealthEvent.objects.none(), required=False,
                       help_text=_('Optional: the health event (Operations › Health events) these fish died or were '
                                   'culled under; it counts them.'))


# LAW-1: the cause is asked for on the day, since nobody can find it out when the report is due.
CAUSE_HELP = _('From January 2027 every loss is reported to Fiskeridirektoratet with its cause: choose the one you know.')


# 0 is a record of its own (farm/stock/looked.py): that somebody looked, which akvakulturdriftsforskriften § 16 asks every day.
WITH_THE_DEAD = _('Enter the number of dead fish: a cause, a remark, a weight or a health event is kept with dead fish only.')


class MortalityForm(OperationForm):
    unit_by_unit = True
    rare = ('measured_weight_kg', 'health_event', 'notes')

    count = FishField(label=_('Dead fish'), min_value=0,
                      help_text=_('0: you looked in the unit and found none dead. That is kept as the day’s round.'))
    cause = forms.ChoiceField(label=pgettext_lazy('mortality', 'Cause'), choices=MortalityCause.choices,
                              initial=MortalityCause.UNKNOWN, help_text=CAUSE_HELP)
    measured_weight_kg = forms.DecimalField(
        label=_('Weight of the dead fish (kg)'), max_digits=14, decimal_places=3, min_value=Decimal('0.001'),
        required=False, localize=True, widget=forms.TextInput(attrs=DECIMAL),
        help_text=_('Optional, when they were weighed. The stock takes them out at the average weight of the '
                    'batch in this unit; the weighed figure is kept beside it.'))
    health_event = event_field()

    field_order = ['batch', 'date', 'count', 'cause', 'measured_weight_kg', 'health_event', 'notes']

    def clean(self):
        data = super().clean()
        if data.get('count') == 0 and (data.get('notes') or data.get('measured_weight_kg') or data.get('health_event')
                                       or data.get('cause') not in ('', None, MortalityCause.UNKNOWN)):
            self.add_error('count', WITH_THE_DEAD)
        return data

    def save(self, user, rows=None):
        """The mortality, or the day's round of the unit when none were dead: ([new], [there already]) of looked.record_none_dead."""
        data = self.cleaned_data
        if data['count'] == 0:
            return looked.record_none_dead(user, [self.unit], data['date'], answer=self.answer)
        return services.record_mortality(
            user, unit=self.unit, batch=data['batch'], day=data['date'], count=data['count'], cause=data['cause'],
            measured_weight_kg=data['measured_weight_kg'], notes=data['notes'],
            health_event=data.get('health_event'), replaces=data['replaces'], answer=self.answer, token=data['token'],
            withdrawal_ack=data['withdrawal_ack'])


class MortalityRoundForm(ServiceErrors, forms.Form):
    """What the rows of a mortality round share: the day the fish died on, the site's today unless changed. `lost`: what was
    typed on rows that can no longer be drawn (farm/stock/mortality_round.py)."""

    token = forms.UUIDField(widget=forms.HiddenInput)
    opened_on = forms.DateField(required=False, widget=forms.HiddenInput)
    # a changed day draws the rows again, with what is recorded on it
    date = forms.DateField(label=_('Date'), widget=DayInput(attrs={'data-refresh': DRAFT}))
    none_dead = forms.BooleanField(
        label=_('I looked in every unit listed: none were dead where no number is entered'), required=False,
        help_text=_('Every row left empty is then kept as looked at, with none dead. Otherwise an empty row is not recorded, and a 0 '
                    'says it of its own unit.'))

    def __init__(self, *args, today, lost=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.lost = lost
        self.fields['token'].initial = uuid.uuid4()
        self.fields['date'].initial = self.fields['opened_on'].initial = today

    def clean(self):
        if self.lost:
            self.add_error(None, _('Dead fish were entered on a row that is no longer here (%(counts)s): its unit or its batch was '
                                   'moved, closed or voided since this page was opened. Nothing is saved yet: check those fish, '
                                   'then record the other rows.') % {'counts': ', '.join(self.lost)})
        return super().clean()


class MortalityRowForm(FiguresAsked, Acknowledged, ServiceErrors, forms.Form):
    """One batch in one unit of a mortality round: the dead, their cause and a remark, with the questions of its own. Its
    prefix names both (`prefix_of`). `share`: the batch there now (farm.stock.read.BatchShare), None when it left since the
    page was opened; `dead`: its deaths of the day recorded already, whose ids travel with the row (`shown_mark`), so that
    what somebody else recorded meanwhile is asked about (farm/stock/unusual.py)."""

    count = FishField(label=_('Dead fish'), min_value=0, required=False)
    cause = forms.ChoiceField(label=pgettext_lazy('mortality', 'Cause'), choices=MortalityCause.choices, required=False,
                              initial=MortalityCause.UNKNOWN)
    notes = forms.CharField(label=_('Remark'), max_length=2000, required=False)
    shown_mark = forms.CharField(required=False, widget=forms.HiddenInput)

    ack_fields = ('unusual_ack',)
    none_dead = False                   # 0 was typed: looked, and found none dead

    def __init__(self, *args, unit, batch, share=None, dead=(), **kwargs):
        super().__init__(*args, prefix=self.prefix_of(unit.pk, batch.pk), **kwargs)
        self.unit, self.batch, self.share, self.dead = unit, batch, share, dead
        self.fields['shown_mark'].initial = ','.join(str(line.operation_id) for line in dead)

    @staticmethod
    def prefix_of(unit_id, batch_id):
        return f'dead-{unit_id}-{batch_id}'

    def entered(self):
        """Whether the row records dead fish. A row without a number is skipped, unless the round says that none were dead there;
        0 records that somebody looked (`none_dead`, farm/stock/looked.py)."""
        return bool(self.cleaned_data.get('count'))

    def left_empty(self):
        """Whether nothing was typed for its dead: what the round's own "none were dead" is said of."""
        return not self.entered() and not self.none_dead

    def clean(self):
        data = super().clean()
        if 'count' in self.errors:
            return data
        self.none_dead = data.get('count') == 0
        if data.get('count'):
            if not data.get('cause') and 'cause' not in self.errors:
                self.add_error('cause', self.fields['cause'].error_messages['required'])
        elif data.get('notes') or data.get('cause') not in ('', None, MortalityCause.UNKNOWN):
            self.add_error('count', WITH_THE_DEAD)
        else:
            # A row without dead fish holds no cause: the one it was drawn with would otherwise be said to be changed in a round
            # sent twice (core.already).
            data['count'], data['cause'] = None, ''
        return data

    def row(self, opened):
        """What the service is told of it (services.DeadRow), the page opened on the day `opened`."""
        data = self.cleaned_data
        return services.DeadRow(
            self.unit, self.batch, data['count'], data['cause'], data['notes'], withdrawal_ack=data['withdrawal_ack'],
            answer=unusual.Answer(data['unusual_ack'], opened, frozenset(filter(None, data['shown_mark'].split(',')))))


class CullForm(OperationForm):
    rare = ('health_event', 'notes')

    count = FishField(label=_('Culled fish'))
    reason = forms.ChoiceField(label=_('Reason'), choices=CullReason.choices, help_text=CAUSE_HELP)
    method = forms.ChoiceField(
        label=_('How they were killed'), choices=[EMPTY_CHOICE, *CullMethod.choices],
        help_text=_('Fish are stunned before they are killed and are unconscious when they die (akvakulturdriftsforskriften § 34).'))
    medicine = forms.ModelChoiceField(label=_('Anaesthetic used'), queryset=Medicine.objects.none(), required=False,
                                      help_text=_('When one was used. The list is Reference data › Medicines, kind Anaesthetic.'))
    by = forms.CharField(label=_('Killed by'), max_length=200, required=False,
                         help_text=_('Optional: who did it, when it was not you.'))
    health_event = event_field()

    field_order = ['batch', 'date', 'count', 'reason', 'method', 'medicine', 'by', 'health_event', 'notes']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._offer(self.data.get('medicine'))
        # A cleaner fish's reasons are Mattilsynet's causes, a production fish's the others (services.cull_reasons);
        # with both in the unit, each list under its own heading. None is chosen beforehand: a reason nobody gave
        # ("Grading", until LAW-1) would be reported to the authority as the cause.
        groups = {}
        for share in self.present.values():
            groups[share.batch.species.is_cleaner_fish] = services.cull_reasons(share.batch)
        field = self.fields['reason']
        if len(groups) == 1:
            reasons, = groups.values()
            field.choices = [EMPTY_CHOICE, *((reason.value, reason.label) for reason in reasons)]
        elif groups:
            field.choices = [EMPTY_CHOICE] + [
                (heading, [(reason.value, reason.label) for reason in groups[cleaner]])
                for cleaner, heading in ((False, _('Production fish')), (True, _('Cleaner fish')))]

    def starts_from(self, values):
        super().starts_from(values)
        self._offer(values.get('medicine'))

    def _offer(self, used):
        """The anaesthetics in use, and the one the record had that is entered again: it may be off the list since."""
        try:
            used = uuid.UUID(str(used))
        except ValueError:
            used = None
        self.fields['medicine'].queryset = Medicine.objects.filter(
            Q(status=Medicine.Status.ACTIVE) | Q(pk=used), kind=MedicineKind.ANAESTHETIC)

    def save(self, user, rows=None):
        data = self.cleaned_data
        return services.record_cull(
            user, unit=self.unit, batch=data['batch'], day=data['date'], count=data['count'], reason=data['reason'],
            notes=data['notes'], health_event=data.get('health_event'), replaces=data['replaces'], answer=self.answer, token=data['token'],
            withdrawal_ack=data['withdrawal_ack'], method=data['method'], medicine=data['medicine'], by=data['by'])


class WeighingForm(Sedated, OperationForm):
    """A sample weighed: the number of fish and their weight together (bulk weighing), or the average."""

    unit_by_unit = True
    sample_count = FishField(label=_('Fish weighed'), required=False)
    sample_weight_kg = forms.DecimalField(
        label=_('Their weight (kg)'), max_digits=12, decimal_places=4, min_value=Decimal('0.0001'), required=False,
        localize=True, widget=forms.TextInput(attrs=DECIMAL))
    avg_weight_g = forms.DecimalField(
        label=_('Average weight (g)'), max_digits=12, decimal_places=4, min_value=Decimal('0.0001'), required=False,
        localize=True, widget=forms.TextInput(attrs=DECIMAL),
        help_text=_('Or, instead of a sample, the average weight as measured.'))

    field_order = ['batch', 'date', 'sample_count', 'sample_weight_kg', 'avg_weight_g', 'weight_source', 'notes']
    refresh_on = ('batch', 'date', 'sample_count', 'sample_weight_kg', 'avg_weight_g')
    sampled_for = SampledFor.WEIGHING

    # How it was measured (Setup › Reference data › Weight sources): asked only when the farm has more than the sample
    # weighed by hand, which a weighing without a source is.
    weight_source = forms.ModelChoiceField(label=_('Weight source'), queryset=WeightSource.objects.none(),
                                           required=False, empty_label=None,
                                           help_text=_('How the weight was measured.'))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        sources = list(WeightSource.objects.order_by('name'))
        if len(sources) > 1:
            self.fields['weight_source'].queryset = WeightSource.objects.order_by('name')
            self.fields['weight_source'].initial = next(source.pk for source in sources
                                                        if source.code == WeightSource.MANUAL)
        else:
            del self.fields['weight_source']

    def clean(self):
        cleaned = super().clean()
        count, kilos, average = (cleaned.get(name) for name in ('sample_count', 'sample_weight_kg', 'avg_weight_g'))
        if any(name in self.errors for name in ('sample_count', 'sample_weight_kg', 'avg_weight_g')):
            return cleaned
        if average is not None and (count is not None or kilos is not None):
            self.add_error('avg_weight_g', _('Give the average or the sample, not both.'))
        elif average is None and (count is None) != (kilos is None):
            self.add_error('sample_weight_kg' if kilos is None else 'sample_count',
                           _('A sample is the number of fish weighed and their weight together.'))
        elif average is None and count is None:
            self.add_error('sample_count', _('Give the sample, or the average weight.'))
        return cleaned

    def save(self, user, rows=None):
        data = self.cleaned_data
        return self.save_sample(user, self.unit, lambda ack: services.record_weighing(
            user, unit=self.unit, batch=data['batch'], day=data['date'], avg_weight_g=data['avg_weight_g'],
            sample_count=data['sample_count'], sample_weight_kg=data['sample_weight_kg'], notes=data['notes'],
            replaces=data['replaces'], answer=self.answer, token=data['token'],
            withdrawal_ack=ack, source=data.get('weight_source')))


class SpeciesChoice(forms.ModelChoiceField):
    def label_from_instance(self, species):
        return f'{species.shown_name} ({species.code})'


class SupplierChoice(forms.ModelChoiceField):
    """The suppliers of live fish and eggs (the link's limit_choices_to), with the status of those not active."""

    def label_from_instance(self, supplier):
        if supplier.status == Supplier.Status.ACTIVE:
            return str(supplier)
        return f'{supplier} · {supplier.get_status_display()}'


def medicine_given_field():
    return forms.ModelChoiceField(
        label=_('Which medicine'), queryset=Medicine.objects.order_by('name'), required=False, empty_label=_('None'),
        help_text=_('With “Yes”: the medicine as in Reference data › Medicines. With several, give the one whose withdrawal '
                    'ends last here, and the others in the batch’s details afterwards.'))


def medicine_last_day_field():
    return forms.DateField(label=_('Last treatment day'), widget=DATE, required=False,
                           help_text=_('With “Yes”: the last day it was given, as the supplier’s papers say. The '
                                       'withdrawal counts from it.'))


def medicine_prescription_field():
    return forms.CharField(label=_('Prescription number'), max_length=100, required=False,
                           help_text=_('With “Yes”: the number on the supplier’s papers, when it is there.'))


def medicine_withdrawal_field(name, **more):
    """The withdrawal the supplier's papers give, as a treatment's own columns bound it."""
    return Treatment._meta.get_field(name).formfield(required=False, **more)


def medicine_withdrawal_degree_days_field():
    return medicine_withdrawal_field(
        'withdrawal_degree_days', label=_('Withdrawal on the papers (degree-days)'), localize=True, widget=forms.TextInput(attrs=DECIMAL),
        help_text=_('With “Yes”: what the prescription or the supplier’s papers say, in degree-days, in days or both. The longer '
                    'of it and the product’s withdrawal holds the fish.'))


def medicine_withdrawal_days_field():
    return medicine_withdrawal_field('withdrawal_days', label=_('Withdrawal on the papers (days)'))


MEDICINE_BEFORE_HELP = _('What the supplier or the transport papers say. “Yes” holds the fish until the withdrawal has '
                         'ended; “Not known” holds them as an unknown end does, until it is answered in the batch’s '
                         'details.')


class BatchInputForm(LooksWrong, DiseaseAsked, EnteredAgain, ServiceErrors, BoundedModelForm):
    """A new batch: who the fish are and where they come from, how many arrive at what average weight;
    the units they go into are rows below it (InputLineFormSet), whose fish must add up to the fish
    arriving (the source never checked, STK-05)."""

    rare = ('supplier_batch_ref', 'strain', 'name', 'expected_harvest_date', 'notes')
    whole = ('medicine_given',)     # of several medicines, the one that holds the fish longest

    token = forms.UUIDField(widget=forms.HiddenInput)
    species = SpeciesChoice(label=pgettext_lazy('singular', 'Species'),
                            queryset=Species.objects.filter(status__in=services.STOCKABLE_SPECIES))
    count = FishField(label=_('Fish arriving'))
    avg_weight_g = forms.DecimalField(
        label=_('Average weight (g)'), max_digits=12, decimal_places=4, min_value=Decimal('0.0001'), localize=True,
        widget=forms.TextInput(attrs=DECIMAL), help_text=_('As weighed on arrival; to 0.0001 g for eggs and larvae.'))
    medicine_given = medicine_given_field()
    medicine_last_day = medicine_last_day_field()
    medicine_prescription = medicine_prescription_field()
    medicine_withdrawal_degree_days = medicine_withdrawal_degree_days_field()
    medicine_withdrawal_days = medicine_withdrawal_days_field()
    over_capacity_ack = acknowledgement()
    size_mix_ack = size_mix_acknowledgement()
    water_type_ack = water_type_acknowledgement()
    fallow_ack = fallow_acknowledgement()

    ack_fields = ('over_capacity_ack', 'size_mix_ack', 'water_type_ack', 'fallow_ack', *DISEASE_FIELDS, 'unusual_ack')
    service_fields = {'date': 'input_date', 'unit': NON_FIELD_ERRORS, 'batch': NON_FIELD_ERRORS,
                      'count': NON_FIELD_ERRORS, 'replaces': NON_FIELD_ERRORS}

    class Meta:
        model = Batch
        fields = ['species', 'input_stage', 'origin', 'provenance', 'supplier', 'supplier_batch_ref', 'strain',
                  'year_class', 'medicine_before', 'name', 'input_date', 'expected_harvest_date', 'notes']
        field_classes = {'supplier': SupplierChoice}
        widgets = {'supplier_batch_ref': forms.TextInput(attrs=CODE), 'input_date': DATE, 'expected_harvest_date': DATE, 'notes': NOTES}
        help_texts = {
            'supplier': _('Who sold the fish: a supplier of live fish and eggs (Purchasing › Suppliers); none for '
                          'the own hatchery or wild-caught fish.'),
            'strain': _('E.g. AquaGen, SalmoBreed.'),
            'provenance': _('For bought fish: farmed, or caught in the wild. Required for cleaner fish (their report '
                            'asks it); the own hatchery’s fish are farmed, the farm’s catch wild-caught.'),
            'year_class': _('The year class (årsklasse) the reports give, e.g. 2026. Whether it is the hatch year or '
                            'the year the fish went to sea is not confirmed with the authorities: enter it as the '
                            'farm counts it.'),
            'medicine_before': MEDICINE_BEFORE_HELP,
            'name': _('Optional; the batch number is given on saving.'),
        }

    field_order = ['species', 'input_stage', 'input_date', 'count', 'avg_weight_g', 'origin', 'provenance',
                   'supplier', 'supplier_batch_ref', *MEDICINE_FIELDS, 'strain', 'year_class', 'name',
                   'expected_harvest_date', 'notes', 'over_capacity_ack', 'size_mix_ack',
                   'water_type_ack', 'fallow_ack']

    def __init__(self, *args, unit=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['species'].queryset = in_reading_order(self.fields['species'].queryset)
        # Asked with no default and never left out (HLT-2): "Not known" is an answer.
        self.fields['medicine_before'].required = True
        self.fields['medicine_before'].choices = [('', _('Choose')), *self.fields['medicine_before'].choices[1:]]
        self.fields['input_stage'].initial = InputStage.FRY
        self.fields['origin'].initial = Origin.PURCHASED
        self.fields['input_date'].initial = self.fields['opened_on'].initial = services.local_today(unit)
        self.fields['token'].initial = uuid.uuid4()
        self.fields['supplier'].empty_label = _('None')
        self.fields['provenance'].choices = [('', _('Not given')), *self.fields['provenance'].choices[1:]]

    def clean(self):
        cleaned = super().clean()
        origin = cleaned.get('origin')
        said = PROVENANCE_OF_ORIGIN.get(origin)
        if said is not None:
            # The origin says it: the person need not, and may not say otherwise.
            if cleaned.get('provenance') not in ('', said):
                self.add_error('provenance', _('Fish of the own hatchery are farmed, fish caught in the wild '
                                               'wild-caught.'))
            else:
                cleaned['provenance'] = said
        species = cleaned.get('species')
        if (species is not None and species.is_cleaner_fish and origin == Origin.PURCHASED
                and not cleaned.get('provenance') and 'provenance' not in self.errors):
            self.add_error('provenance', _('Farmed or wild-caught? The cleaner-fish report asks it of every cleaner '
                                           'fish.'))
        purchased = origin == Origin.PURCHASED
        if purchased and not cleaned.get('supplier') and 'supplier' not in self.errors:
            self.add_error('supplier', _('Who sold the fish?'))
        elif 'origin' in cleaned and not purchased:
            if cleaned.get('supplier'):
                self.add_error('supplier', _('Only bought fish have a supplier.'))
            if cleaned.get('supplier_batch_ref', '').strip():
                self.add_error('supplier_batch_ref', _('Only bought fish have a supplier.'))
        return cleaned

    def save(self, user, lines):
        data = self.cleaned_data
        return services.record_input(
            user, species=data['species'], input_stage=data['input_stage'], origin=data['origin'],
            day=data['input_date'], lines=[(unit, count, data['avg_weight_g']) for unit, count in lines],
            supplier=data['supplier'], supplier_batch_ref=data['supplier_batch_ref'].strip(),
            strain=data['strain'].strip(), name=data['name'].strip(),
            expected_harvest_date=data['expected_harvest_date'], notes=data['notes'],
            provenance=data['provenance'], year_class=data['year_class'], ack=data['over_capacity_ack'],
            size_mix_ack=data['size_mix_ack'], water_type_ack=data['water_type_ack'],
            fallow_ack=data['fallow_ack'], replaces=data['replaces'],
            answer=self.answer, token=data['token'], withdrawal_ack=data['withdrawal_ack'], disease=self.disease,
            **{name: data[name] for name in MEDICINE_FIELDS})


class OpeningBalanceForm(BatchInputForm):
    """An opening balance (services.record_opening_balance): a batch the farm already had when it started using the
    platform, as on the takeover day (its fish, their average weight, the units they are in), with the real stocking date
    (beyond the correction window by design), the year class and the document the counts come from."""

    day = forms.DateField(label=_('Takeover day'), widget=DATE,
                          help_text=_('The day the counts and the average weight are of: inside the correction window, '
                                      'like every record.'))
    listed_disease_ack = mattilsynet_permission = infection_ack = None        # never asked: its fish are at the site already
    document = forms.CharField(label=_('Source document'), max_length=300,
                               help_text=_('Where the counts come from: the old system’s export, a count sheet, a '
                                           'delivery note.'))

    service_fields = {'date': 'day', 'stocked_on': 'input_date', 'unit': NON_FIELD_ERRORS, 'batch': NON_FIELD_ERRORS,
                      'count': NON_FIELD_ERRORS, 'replaces': NON_FIELD_ERRORS}
    field_order = ['species', 'input_stage', 'input_date', 'year_class', 'day', 'count', 'avg_weight_g', 'document',
                   'origin', 'provenance', 'supplier', 'supplier_batch_ref', *MEDICINE_FIELDS, 'strain', 'name',
                   'expected_harvest_date', 'notes', 'over_capacity_ack', 'size_mix_ack',
                   'water_type_ack', 'fallow_ack']

    def __init__(self, *args, unit=None, **kwargs):
        super().__init__(*args, unit=unit, **kwargs)
        self.fields['input_date'].label = _('Stocked on (the real date)')
        self.fields['input_date'].help_text = _('The day the fish were stocked, however long ago: their days stocked count '
                                                'from it.')
        self.fields['input_date'].initial = None
        self.fields['day'].initial = services.local_today(unit)
        self.fields['year_class'].required = True
        self.fields['count'].label = _('Fish on the takeover day')
        self.fields['medicine_before'].label = _('Medicine before the takeover day, withdrawal not over?')
        self.fields['avg_weight_g'].help_text = _('Their average on the takeover day; to 0.0001 g for eggs and larvae.')
        self.order_fields(self.field_order)

    def save(self, user, lines):
        data = self.cleaned_data
        return services.record_opening_balance(
            user, species=data['species'], input_stage=data['input_stage'], origin=data['origin'],
            stocked_on=data['input_date'], day=data['day'], year_class=data['year_class'], document=data['document'],
            lines=[(unit, count, data['avg_weight_g']) for unit, count in lines],
            supplier=data['supplier'], supplier_batch_ref=data['supplier_batch_ref'].strip(),
            strain=data['strain'].strip(), name=data['name'].strip(),
            expected_harvest_date=data['expected_harvest_date'], notes=data['notes'],
            provenance=data['provenance'], ack=data['over_capacity_ack'], size_mix_ack=data['size_mix_ack'],
            water_type_ack=data['water_type_ack'],
            fallow_ack=data['fallow_ack'], replaces=data['replaces'], answer=self.answer, token=data['token'],
            withdrawal_ack=data['withdrawal_ack'], **{name: data[name] for name in MEDICINE_FIELDS})


class BatchDetailsForm(ServiceErrors, BoundedModelForm):
    """What a batch says of itself, put right after the stocking (farm/stock/services.py `correct_batch`), of the batch as
    the person saw it (`version`), and whether its fish were given medicine before they came. Fish that were not bought have
    no supplier and no number of the supplier's. The question about medicine never answered may stay so here: the rest is
    put right without it."""

    version = forms.IntegerField(widget=forms.HiddenInput, required=False)

    service_fields = {'batch': NON_FIELD_ERRORS}
    medicine_given = medicine_given_field()
    medicine_last_day = medicine_last_day_field()
    medicine_prescription = medicine_prescription_field()
    medicine_withdrawal_degree_days = medicine_withdrawal_degree_days_field()
    medicine_withdrawal_days = medicine_withdrawal_days_field()

    class Meta:
        model = Batch
        fields = ['name', 'supplier', 'supplier_batch_ref', 'strain', 'year_class', 'provenance', 'medicine_before',
                  'expected_harvest_date', 'notes']
        field_classes = {'supplier': SupplierChoice}
        widgets = {'supplier_batch_ref': forms.TextInput(attrs=CODE), 'expected_harvest_date': DATE, 'notes': NOTES}
        help_texts = {field: BatchInputForm.Meta.help_texts[field]
                      for field in ('supplier', 'strain', 'year_class', 'provenance', 'medicine_before')}

    field_order = ['name', 'supplier', 'supplier_batch_ref', 'strain', 'year_class', 'provenance', *MEDICINE_FIELDS,
                   'expected_harvest_date', 'notes']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial['version'] = self.instance.version
        self.stored = {name: getattr(self.instance, name) for name in ('year_class', 'provenance')}
        self.fields['provenance'].choices = [('', _('Not given')), *self.fields['provenance'].choices[1:]]
        self.fields['medicine_before'].choices = [
            *([('', _('Not asked'))] if not self.initial.get('medicine_before') else []),
            *self.fields['medicine_before'].choices[1:]]
        self.fields['medicine_given'].help_text = _('With “Yes”: the medicine to add, as in Reference data › Medicines; '
                                                    'none when nothing is added to what is recorded.')
        if self.instance.origin == Origin.PURCHASED:
            self.fields['supplier'].required = True
            self.fields['supplier'].error_messages['required'] = _('Who sold the fish?')
        else:
            del self.fields['supplier'], self.fields['supplier_batch_ref']
        # A field the page did not send stays as stored: a dialog opened before the field was on it does not empty it.
        if self.is_bound:
            for name in self.Meta.fields:
                if name in self.fields and self.fields[name].widget.value_omitted_from_data(
                        self.data, self.files, self.add_prefix(name)):
                    del self.fields[name]

    def save(self, user):
        data = self.cleaned_data
        given = {name: data[name] for name in services.CORRECTED_FIELDS if name in self.fields}
        said = data.get('medicine_before') or any(data[name] not in (None, '') for name in MEDICINE_FIELDS[1:])
        medicine = {name: data.get(name, '') for name in MEDICINE_FIELDS} if said else {}
        return services.correct_batch(user, batch=self.instance, seen=data['version'], withdrawal_ack=data['withdrawal_ack'],
                                      **{**self.stored, **given}, **medicine)


class UnitChoice(forms.ModelChoiceField):
    def __init__(self, *args, labels=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.labels = labels or {}

    def label_from_instance(self, unit):
        return self.labels.get(unit.pk, unit.code)


class InputLineForm(forms.Form):
    """A unit the new batch goes into and how many of its fish."""

    unit = UnitChoice(label=_('Unit'), queryset=Tank.objects.none())
    count = FishField(label=_('Fish'))

    def __init__(self, *args, units=None, labels=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['unit'].queryset = units if units is not None else Tank.objects.none()
        self.fields['unit'].labels = labels or {}


InputLineFormSet = formset_factory(InputLineForm, min_num=1, validate_min=True, max_num=20)


def stockable_units():
    """The units fish can go into: on a site, with a status that takes fish; on a site closed lately too, for fish that
    came before the close (farm.models.stock.arriving: the write path judges the day)."""
    return (Tank.objects.filter(arriving())
            .select_related('production_department__site').order_by('code'))


def destinations(source):
    """The units the fish in `source` can be moved or graded into: those that take fish, on a Closed site its own, and
    those of a site closed lately for a move dated before the close (farm.models.stock.arrivals_from); never the source
    itself."""
    return (Tank.objects.filter(arrivals_from(source)).exclude(pk=source.pk)
            .select_related('production_department__site').order_by('code'))


class LegForm(InputLineForm):
    """A unit fish move into and how many."""


class OutputForm(InputLineForm):
    """A size class of a grading: the unit it goes into, its fish and their measured average."""

    avg_weight_g = forms.DecimalField(label=_('Average weight (g)'), max_digits=12, decimal_places=4,
                                      min_value=Decimal('0.0001'), localize=True, widget=forms.TextInput(attrs=DECIMAL))
    size_class = forms.CharField(label=_('Size class'), max_length=30, required=False,
                                 widget=forms.TextInput(attrs={'placeholder': _('e.g. Large, > 250 g')}))


LegFormSet = formset_factory(LegForm, min_num=1, validate_min=True, max_num=12)
OutputFormSet = formset_factory(OutputForm, min_num=1, validate_min=True, max_num=12)


def kept_rows(formset):
    """The cleaned rows that name a unit (a row added and left blank is dropped)."""
    return [row.cleaned_data for row in formset.forms if row.cleaned_data and row.cleaned_data.get('unit')]


class PlannedForm:
    """A dialog that can fulfil a plan (Operations › Harvest › Harvest plan): the plan's id travels hidden, and
    the service links the operation to it."""

    plan_kind = None

    def __init__(self, *args, plan=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.plan = plan
        self.fields['plan_item'] = forms.ModelChoiceField(
            queryset=HandlingPlanItem.objects.filter(kind=self.plan_kind, unit=self.unit), required=False,
            widget=forms.HiddenInput)
        if plan is not None:
            # The day is today's, as of every operation, never the plan's (11-G2): a plan that slipped, saved on the day it
            # was meant for, passed the fast check on feedings it could not see. The planned day is named beside it.
            self.initial.update({'plan_item': plan.pk, 'batch': str(plan.batch_id)})
            self.fields['date'].help_text = _('Planned for %(date)s.') % {
                'date': formats.date_format(plan.date, 'DATE_FORMAT')}


class TransferForm(PlannedForm, HandlingChecked, CourseAsked, OperationForm):
    """Fish of one batch moved to one or several units (a split is a transfer into several). They leave at
    the batch's average in this unit and keep their batch. A transfer is a transport: the handling check
    runs its rule."""

    reason = forms.ChoiceField(label=_('Reason'), choices=TransferReason.choices, initial=TransferReason.DENSITY)
    over_capacity_ack = acknowledgement()
    size_mix_ack = size_mix_acknowledgement()
    water_type_ack = water_type_acknowledgement()
    fallow_ack = fallow_acknowledgement()

    handling_kind = HandlingKind.TRANSPORT
    plan_kind = HandlingPlanItem.Kind.TRANSPORT
    service_fields = {**OperationForm.service_fields, 'plan_item': NON_FIELD_ERRORS}
    rows = LegFormSet
    rows_label = _('To units')
    ack_fields = ('over_capacity_ack', 'size_mix_ack', 'water_type_ack', 'fallow_ack', *COURSE_FIELDS, *DISEASE_FIELDS, 'unusual_ack')
    field_order = ['batch', 'date', 'reason', 'notes', 'over_capacity_ack', 'size_mix_ack', 'water_type_ack', 'fallow_ack']

    def save(self, user, rows):
        data = self.cleaned_data
        return services.record_transfer(
            user, source=self.unit, batch=data['batch'], day=data['date'],
            legs=[(row['unit'], row['count']) for row in rows], reason=data['reason'], notes=data['notes'],
            ack=data['over_capacity_ack'], size_mix_ack=data['size_mix_ack'],
            water_type_ack=data['water_type_ack'],
            fallow_ack=data['fallow_ack'], handling_ack=data['handling_ack'],
            plan_item=data['plan_item'],
            replaces=data['replaces'], answer=self.answer, token=data['token'],
            withdrawal_ack=data['withdrawal_ack'], disease=self.disease, course=self.course)


class GradingForm(HandlingChecked, CourseAsked, OperationForm):
    """The fish of one batch graded by size into other units, each size class with its measured average;
    the fish that stay are weighed too. A grading moves the fish: the handling check takes the longer of
    the grading and the transport rules."""

    remainder_avg_weight_g = forms.DecimalField(
        label=_('Average weight of the fish that stay (g)'), max_digits=12, decimal_places=4,
        min_value=Decimal('0.0001'), required=False, localize=True, widget=forms.TextInput(attrs=DECIMAL),
        help_text=_('Required when fish stay in this unit: the grading weighs them too.'))
    over_capacity_ack = acknowledgement()
    size_mix_ack = size_mix_acknowledgement()
    water_type_ack = water_type_acknowledgement()
    fallow_ack = fallow_acknowledgement()

    handling_kind = HandlingKind.GRADING
    service_fields = {**OperationForm.service_fields, 'avg_weight_g': 'remainder_avg_weight_g'}
    rows = OutputFormSet
    rows_label = _('Size classes')
    ack_fields = ('over_capacity_ack', 'size_mix_ack', 'water_type_ack', 'fallow_ack', *COURSE_FIELDS, *DISEASE_FIELDS, 'unusual_ack')
    field_order = ['batch', 'date', 'remainder_avg_weight_g', 'notes', 'over_capacity_ack', 'size_mix_ack',
                   'water_type_ack', 'fallow_ack']

    def save(self, user, rows):
        data = self.cleaned_data
        return services.record_grading(
            user, source=self.unit, batch=data['batch'], day=data['date'],
            outputs=[(row['unit'], row['count'], row['avg_weight_g'], row['size_class'].strip()) for row in rows],
            remainder_avg_weight_g=data['remainder_avg_weight_g'], notes=data['notes'],
            ack=data['over_capacity_ack'], size_mix_ack=data['size_mix_ack'],
            water_type_ack=data['water_type_ack'],
            fallow_ack=data['fallow_ack'], handling_ack=data['handling_ack'],
            replaces=data['replaces'], answer=self.answer, token=data['token'],
            withdrawal_ack=data['withdrawal_ack'], disease=self.disease, course=self.course)


class TransportChoice(forms.ModelChoiceField):
    """The suppliers of wellboat and transport, with the status of those not active."""

    def label_from_instance(self, supplier):
        if supplier.status == Supplier.Status.ACTIVE:
            return str(supplier)
        return f'{supplier} · {supplier.get_status_display()}'


def transport_suppliers():
    return Supplier.objects.filter(supplies__contains=[SupplyCategory.TRANSPORT]).order_by('name')


class HarvestForm(PlannedForm, HandlingChecked, DiseaseAsked, OperationForm):
    """Fish harvested: their count and their round (live) kilos as weighed, and where they went: the slaughter facility, and
    who carried them. Fish that do not go to food may have gone to no facility: the dialog is drawn again once they are said
    to be destroyed or ensiled (`refresh_on`), and says so before the save (HRV-LATE-1)."""

    rare = ('transport', 'vessel', 'notes')

    ack_fields = (*DISEASE_FIELDS, 'unusual_ack')
    count = FishField(label=_('Fish harvested'))
    measured_weight_kg = forms.DecimalField(
        label=_('Round weight (kg)'), max_digits=14, decimal_places=3, min_value=Decimal('0.001'), localize=True,
        widget=forms.TextInput(attrs=DECIMAL),
        help_text=_('The live weight as weighed at the harvest, before bleeding and gutting. The stock takes the '
                    'fish out at their book weight; the difference is shown with the harvest.'))
    everything = forms.BooleanField(
        label=_('This empties the unit of this batch'), required=False,
        help_text=_('Fish the book still holds beyond the count are then recorded as an unaccounted loss.'))
    facility = forms.ModelChoiceField(
        label=_('Slaughter facility'), queryset=SlaughterFacility.objects.none(),
        help_text=_('Where the fish go: an active facility that takes this species (Harvest and logistics › '
                    'Slaughter facilities).'))
    transport = TransportChoice(label=_('Transport'), queryset=Supplier.objects.none(), required=False,
                                help_text=_('Optional: the wellboat or haulage company that carries them.'))
    vessel = forms.CharField(label=_('Wellboat or vehicle'), max_length=100, required=False,
                             widget=forms.TextInput(attrs={'placeholder': _('e.g. MS Ronja Harvest')}))
    purpose = forms.TypedChoiceField(
        label=_('Where the fish go'), choices=HarvestPurpose.choices, initial=HarvestPurpose.FOOD, required=False,
        empty_value=HarvestPurpose.FOOD,
        help_text=_('Inside a medicine withdrawal the fish cannot be harvested for food: only destroyed or sent to '
                    'ensilage, which is logged as critical.'))
    loss_reason = forms.ChoiceField(
        label=_('Why they do not go to food'), choices=[EMPTY_CHOICE, *HarvestLossReason.choices],
        error_messages={'required': _('Say why they do not go to food: they are reported as a loss with its cause.')},
        help_text=_('Only for fish destroyed or sent to ensilage: from January 2027 they are reported as a loss, with '
                    'this cause.'))

    handling_kind = HandlingKind.HARVEST
    plan_kind = HandlingPlanItem.Kind.HARVEST
    service_fields = {**OperationForm.service_fields, 'plan_item': NON_FIELD_ERRORS}
    field_order = ['batch', 'date', 'count', 'measured_weight_kg', 'everything', 'purpose', 'loss_reason', 'facility',
                   'transport', 'vessel', 'notes']
    refresh_on = ('purpose',)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        species = next(iter(self.present.values())).batch.species if self.present else None
        self.fields['facility'].queryset = offered_facilities(species)
        self.why = self.fields['loss_reason']
        self._ask_for(self.data.get('purpose'))
        self.fields['transport'].queryset = transport_suppliers()
        self.fields['transport'].empty_label = _('None')
        if self.plan is not None:
            self.initial.update({'count': self.plan.planned_count, 'facility': self.plan.facility_id,
                                 'transport': self.plan.transport_id, 'vessel': self.plan.vessel})
        if self.is_bound and not self.for_food:       # saved before it was drawn again (the network down): the same, and refused
            self.data = self.data.copy()
            self.data['facility'] = self._facility_after(self.data)

    def starts_from(self, values):
        super().starts_from(values)
        self._ask_for(self.initial.get('purpose'))
        if DRAFT in values:
            self.initial['facility'] = self._facility_after(values)

    def _facility_after(self, values):
        """The facility the dialog goes on with once the person has said where the fish go. The plan's was offered for fish for
        food: fish now said to be destroyed or ensiled are offered "No facility" in its place, once (a dialog that asked why
        they do not go to food has done so, and what is chosen there stays), and fish for food after all the plan's again.
        Another facility than the plan's stays."""
        chosen = values.get('facility') or ''
        planned = str(self.plan.facility_id or '') if self.plan is not None else ''
        if self.for_food:
            return chosen or planned
        return '' if chosen == planned and 'loss_reason' not in values else chosen

    def _ask_for(self, purpose):
        """What the dialog asks for fish of this `purpose`. Fish for food need their facility (needs_facility), and no reason is
        asked; one that was posted with them stays in sight, refused. Fish destroyed or sent to ensilage need the reason, and
        "No facility" is an answer."""
        self.for_food = purpose not in NOT_FOR_FOOD
        self.why.required = not self.for_food
        if self.for_food and not self.data.get('loss_reason'):
            self.fields.pop('loss_reason', None)
        else:
            self.fields['loss_reason'] = self.why
            self.order_fields(self.field_order)
        field = self.fields['facility']
        field.required = needs_facility(purpose)
        field.empty_label = _('Select a slaughter facility') if self.for_food else words.NO_FACILITY
        if not self.for_food:
            field.help_text = _('Choose “No facility” when the fish went to no slaughterhouse: destroyed at the site, or taken '
                                'to an ensilage tank. Fish sorted out at a slaughterhouse name it.')

    @property
    def handling(self):
        """The handling check, and a note when the harvest is recorded from a plan on another day or at another
        facility than planned: the planned-slaughter report counts it as it is recorded (reports.compute.slaughter.placed,
        12a-G3), or not at all when the fish do not go to food. Said, never refused."""
        found = HandlingChecked.handling.fget(self)
        if self.plan is not None and not getattr(self, '_plan_noted', False):
            self._plan_noted = True
            day = self.checked_day
            facility = getattr(self, 'cleaned_data', {}).get('facility')
            facility_id = facility.pk if facility is not None else self.initial.get('facility')
            planned = self.plan.slaughter_on or self.plan.date
            said = {'date': formats.date_format(self.plan.date, 'DATE_FORMAT'), 'facility': self.plan.facility}
            if not self.for_food:
                found.notes.append(_('Planned for %(date)s to %(facility)s: fish that do not go to food are not in the '
                                     'planned-slaughter notice; correct the notice if it was filed.') % said)
            elif day is not None and (max(day, self.plan.slaughter_on or day) != planned
                                      or str(facility_id) != str(self.plan.facility_id)):       # a draft's is its text
                found.notes.append(_('Planned for %(date)s to %(facility)s: the planned-slaughter notice reports this harvest '
                                     'on the day and at the facility it is recorded with here; correct the notice if it was '
                                     'filed.') % said)
        return found

    def save(self, user, rows=None):
        data = self.cleaned_data
        return services.record_harvest(
            user, unit=self.unit, batch=data['batch'], day=data['date'], count=data['count'],
            measured_weight_kg=data['measured_weight_kg'], facility=data['facility'], transport=data['transport'],
            vessel=data['vessel'], everything=data['everything'], notes=data['notes'],
            handling_ack=data['handling_ack'], plan_item=data['plan_item'], replaces=data['replaces'], answer=self.answer,
            token=data['token'], withdrawal_ack=data['withdrawal_ack'], purpose=data['purpose'],
            loss_reason=data.get('loss_reason', ''), disease=self.disease)


class EscapeForm(OperationForm):
    """Fish that escaped, or are suspected to have: how many (an estimate when only suspected, or not known yet: no fish then leave
    the book), the cause, when it was found, their health status and the fish caught again so far. The fish leave the book at the batch's average;
    Fiskeridirektoratet's notice is started from the escape (Production › Reports)."""

    count = FishField(label=_('Fish escaped'), required=False,
                      help_text=_('When it is only suspected and nobody has counted, leave it empty: no fish leave the book.'))
    suspected = forms.BooleanField(
        label=_('Only suspected'), required=False,
        help_text=_('Tick it when an escape is suspected but not confirmed: a number given is then an estimate.'))
    found_time = forms.TimeField(label=_('Time found'), required=False, widget=ClockInput(), help_text=_('Optional, on the site’s clock.'))
    cause = forms.CharField(label=_('Cause'), max_length=2000, widget=NOTES, required=False,
                            help_text=_('What caused it, or what is thought to have. May be empty while it is only suspected.'))
    health_status = forms.CharField(label=_('Health status of the fish'), max_length=1000, required=False,
                                    help_text=_('Optional: their state of health, e.g. treated or free of disease.'))
    recaptured = FishField(label=_('Fish recaptured'), min_value=0, required=False,
                                    help_text=_('Optional: the fish caught again so far.'))

    field_order = ['batch', 'date', 'suspected', 'count', 'found_time', 'cause', 'health_status', 'recaptured', 'notes']

    def clean(self):
        data = super().clean()
        for name in ('count', 'cause') if not data.get('suspected') else ():
            if data.get(name) in (None, '') and name not in self.errors:
                self.add_error(name, self.fields[name].error_messages['required'])
        return data

    def save(self, user, rows=None):
        data = self.cleaned_data
        return services.record_escape(
            user, unit=self.unit, batch=data['batch'], day=data['date'], count=data['count'], cause=data['cause'],
            suspected=data['suspected'], found_time=data['found_time'], health_status=data['health_status'],
            recaptured=data['recaptured'], notes=data['notes'], replaces=data['replaces'], answer=self.answer, token=data['token'],
            withdrawal_ack=data['withdrawal_ack'])


class CountCorrectionForm(OperationForm):
    """A recount that found fewer or more fish of a batch than the book (a vaccination count, a counter at a transfer:
    REVIEW-06-08 M3): the difference, either way, and why the counts differ (required). Never a mortality nor an
    escape: the monthly biomass report counts it as its counting error. Fish found are asked about as an arrival is."""

    rare = ()           # no notes: why the counts differ is asked
    whole = ('reason',)     # dead and escaped fish are not a counting error

    FEWER, MORE = 'fewer', 'more'
    direction = forms.ChoiceField(label=_('The count found'), widget=forms.RadioSelect, initial=FEWER,
                                  choices=[(FEWER, _('Fewer fish than the book')), (MORE, _('More fish than the book'))])
    count = FishField(label=_('Fish'),
                               help_text=_('How many fewer or more than the book: the difference, not the count.'))
    reason = forms.CharField(label=_('Why the count differs'), max_length=2000, widget=NOTES,
                             help_text=_('How and when the fish were counted, e.g. counted at vaccination. It is not a '
                                         'mortality nor an escape: record those with their own dialogs.'))
    notes = None
    over_capacity_ack = acknowledgement()
    size_mix_ack = size_mix_acknowledgement()
    large_count_ack = forms.BooleanField(
        label=_('The count is right'), required=False,
        help_text=_('Many more fish than the book were found: tick it once the count is checked (the activity log marks '
                    'it critical).'))

    ack_fields = ('over_capacity_ack', 'size_mix_ack', 'large_count_ack', 'unusual_ack')
    field_order = ['batch', 'date', 'direction', 'count', 'reason', 'over_capacity_ack', 'size_mix_ack',
                   'large_count_ack']

    def save(self, user, rows=None):
        data = self.cleaned_data
        delta = data['count'] if data['direction'] == self.MORE else -data['count']
        return services.record_count_correction(
            user, unit=self.unit, batch=data['batch'], day=data['date'], count_delta=delta, reason=data['reason'],
            ack=data['over_capacity_ack'], size_mix_ack=data['size_mix_ack'], large_count_ack=data['large_count_ack'],
            replaces=data['replaces'], answer=self.answer, token=data['token'], withdrawal_ack=data['withdrawal_ack'])


class DeliveryForm(HandlingChecked, DiseaseAsked, OperationForm):
    """Live fish delivered out of the company, to whom and where. Moving fish alive is a transport: the handling check
    runs (a medicine withdrawal in force, a fast too short)."""

    ack_fields = (*DISEASE_FIELDS, 'unusual_ack')
    count = FishField(label=_('Fish delivered'))
    measured_weight_kg = forms.DecimalField(
        label=_('Weight of the fish (kg)'), max_digits=14, decimal_places=3, min_value=Decimal('0.001'),
        required=False, localize=True, widget=forms.TextInput(attrs=DECIMAL),
        help_text=_('Optional, when they were weighed. The stock takes them out at the average weight of the batch in '
                    'this unit; the weighed figure is kept beside it.'))
    destination = forms.CharField(label=_('Delivered to'), max_length=200,
                                  help_text=_('Who received them: the customer or the receiving site.'))
    destination_site_number = forms.IntegerField(
        label=_('Receiving site’s lokalitetsnummer'), min_value=10000, max_value=99999, required=False,
        help_text=_('Optional: the receiving site’s locality number (5 digits).'))

    handling_kind = HandlingKind.TRANSPORT
    operation = OperationKind.DELIVERY       # fish sold alive: the withdrawal is asked (the owner's decision 12)
    field_order = ['batch', 'date', 'count', 'measured_weight_kg', 'destination', 'destination_site_number', 'notes']

    def save(self, user, rows=None):
        data = self.cleaned_data
        return services.record_delivery(
            user, unit=self.unit, batch=data['batch'], day=data['date'], count=data['count'],
            destination=data['destination'], destination_site_number=data['destination_site_number'],
            measured_weight_kg=data['measured_weight_kg'], handling_ack=data['handling_ack'], notes=data['notes'],
            replaces=data['replaces'], answer=self.answer, token=data['token'],
            withdrawal_ack=data['withdrawal_ack'], disease=self.disease)


class VoidForm(ServiceErrors, forms.Form):
    reason = forms.CharField(label=_('Reason for voiding'), max_length=500, widget=forms.Textarea(attrs={'rows': 3}),
                             help_text=_('E.g. “typed 1000 instead of 100”. The operation stays in the history, '
                                         'struck through, with this reason.'))

    service_fields = {}


class StockVoidForm(Acknowledged, VoidForm):
    """The void of a stock operation: fish it brings back that leave a unit over its capacity or holding a mix are asked
    about with the same boxes as an arrival (farm/stock/services.py `void`)."""

    over_capacity_ack = acknowledgement()
    size_mix_ack = size_mix_acknowledgement()

    ack_fields = ('over_capacity_ack', 'size_mix_ack')
