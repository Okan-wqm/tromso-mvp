"""The harvest tabs' forms: a slaughter facility (Setup › Reference data), a batch's production plan and a
planned harvest or transport (Operations › Harvest). Every rule is the model's or the database's; the forms
narrow the choices and put the message on the field."""
from decimal import ROUND_HALF_UP, Decimal

from django import forms
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from core import asking
from core.crud import TabbedForm, tab_fields
from core.widgets import ClockInput, DependentSelect

from ..handling import check
from ..harvest import enough
from ..models import Batch, HandlingPlanItem, ProductionPlan, SlaughterFacility, Species, Supplier, Tank
from ..models.harvest import PlanKind, offered_facilities
from ..models.species import in_reading_order, with_linked_species
from ..models.stock import on_a_closed_site, on_an_open_site
from ..stock import read as stock_read, unusual
from ..stock.dates import local_today, shown_date
from ..stock.services import refuse_withheld
from .species import say_deleted_species
from .stock import DATE, DECIMAL, AcknowledgeInput, TransportChoice, transport_suppliers


class SupplierOf(forms.ModelChoiceField):
    """Suppliers of one category, with the status of those not active."""

    def label_from_instance(self, supplier):
        if supplier.status == Supplier.Status.ACTIVE:
            return str(supplier)
        return f'{supplier} · {supplier.get_status_display()}'


# ---- slaughter facilities -----------------------------------------------------------------------------
SLAUGHTER_FACILITY_TABS = [
    ('basic', _('Basic info'), ['name', 'approval_number', 'operator', 'status']),
    ('location', _('Location'), ['address', 'municipality', 'latitude', 'longitude']),
    ('intake', _('Species and capacity'), ['species', 'capacity_tonnes_per_day']),
    ('notes', _('Notes'), ['notes']),
]


class SlaughterFacilityForm(TabbedForm):
    tabs = SLAUGHTER_FACILITY_TABS

    class Meta:
        model = SlaughterFacility
        fields = tab_fields(SLAUGHTER_FACILITY_TABS)
        field_classes = {'operator': SupplierOf}
        localized_fields = ['latitude', 'longitude', 'capacity_tonnes_per_day']
        help_texts = {
            'approval_number': _('Mattilsynet’s approval number of the slaughterhouse (godkjenningsnummer), as the '
                                 'slaughter reports name it.'),
            'operator': _('The company that runs it: a supplier of slaughter and processing (Purchasing › '
                          'Suppliers).'),
            'status': _('Active: harvests can go to it. Inactive: kept for the harvests that went there.'),
            'species': _('The species it takes. None ticked: it takes every species.'),
            'capacity_tonnes_per_day': _('Round weight it can take a day, in tonnes. A harvest plan of a day with more is warned, never refused.'),
        }
        widgets = {
            'name': forms.TextInput(attrs={'placeholder': _('e.g. Fjord Slakteri')}),
            'approval_number': forms.TextInput(attrs={'placeholder': _('e.g. M123'), 'data-uppercase': '',
                                                      'maxlength': 6}),
            'latitude': forms.TextInput(attrs={'placeholder': _('e.g. 60.3913'), 'inputmode': 'decimal'}),
            'longitude': forms.TextInput(attrs={'placeholder': _('e.g. 5.3221'), 'inputmode': 'decimal'}),
            'capacity_tonnes_per_day': forms.TextInput(attrs=DECIMAL),
            'species': forms.CheckboxSelectMultiple(attrs={'class': 'choices'}),
            'notes': forms.Textarea(attrs={'rows': 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['operator'].empty_label = _('None')
        self.fields['species'].queryset = in_reading_order(Species.objects)
        if not self.instance._state.adding:
            say_deleted_species(self)

    def clean_approval_number(self):
        return self.cleaned_data['approval_number'].strip().upper()

    def clean(self):
        cleaned = super().clean()
        latitude, longitude = cleaned.get('latitude'), cleaned.get('longitude')
        if (latitude is None) != (longitude is None) and not {'latitude', 'longitude'} & set(self.errors):
            self.add_error('longitude' if longitude is None else 'latitude',
                           _('Latitude and longitude must be provided together.'))
        return cleaned


# ---- production plans ---------------------------------------------------------------------------------
PRODUCTION_PLAN_TABS = [('plan', _('Production plan'), ['batch', 'target_weight_g', 'notes'])]


class BatchChoice(forms.ModelChoiceField):
    def label_from_instance(self, batch):
        name = f' · {batch.called}' if batch.called else ''
        return f'{batch.code}{name} · {batch.species.shown_name}'


class ProductionPlanForm(TabbedForm):
    """A batch's target weight. The batch is chosen once: a batch in stock without a production plan."""

    tabs = PRODUCTION_PLAN_TABS
    fixed_after_creation = ('batch',)

    class Meta:
        model = ProductionPlan
        fields = tab_fields(PRODUCTION_PLAN_TABS)
        field_classes = {'batch': BatchChoice}
        localized_fields = ['target_weight_g']
        help_texts = {
            'target_weight_g': _('The average weight the fish are grown to for harvest, in grams. When they reach '
                                 'it is worked out from the feeding protocols’ projection.'),
        }
        widgets = {'target_weight_g': forms.TextInput(attrs={**DECIMAL, 'placeholder': _('e.g. 5000')}),
                   'notes': forms.Textarea(attrs={'rows': 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        planned = ProductionPlan.objects.exclude(pk=self.instance.pk).values('batch_id')
        # A target weight is for fish that are harvested: cleaner fish are culled, not harvested.
        batches = (Batch.objects.filter(pk__in=stock_read.batches_in_stock(), species__cleaner_fish_type='')
                   .exclude(pk__in=planned))
        if self.instance.batch_id:
            batches = batches | Batch.all_objects.filter(pk=self.instance.batch_id)
        self.fields['batch'].queryset = batches.order_by('-input_date', '-code')
        self.fields['batch'].empty_label = _('Select a batch')


# ---- planned harvests and transports ------------------------------------------------------------------
PLAN_ITEM_TABS = [
    ('plan', _('Plan'), ['kind', 'date', 'time', 'unit', 'batch', 'planned_count', 'planned_kg', 'facility',
                         'slaughter_on', 'destination_unit', 'transport', 'vessel', 'notes', 'cancelled_reason']),
]
FROM_ADDRESS = ('kind', 'unit', 'batch', 'date', 'planned_count', 'planned_kg')


class UnitChoice(forms.ModelChoiceField):
    def label_from_instance(self, unit):
        return f'{unit.code} · {unit.name}'


class HandlingPlanItemForm(TabbedForm):
    """A planned harvest (to a slaughter facility) or transport (to another unit) of one batch's fish in a
    unit. The kind is chosen once and decides the fields; the batches follow the unit, the facilities the
    batch's species. Cancelling is giving a reason, and clearing it plans the item again. A plan for more fish or kilos than
    its unit is expected to hold on the day is asked about once (farm/harvest/enough.py, `expected_ack`)."""

    rare = ('time', 'transport', 'vessel', 'notes', 'cancelled_reason')
    again = ('kind', 'date', 'facility')

    tabs = PLAN_ITEM_TABS
    fixed_after_creation = ('kind',)
    refresh_on = ('kind', 'unit', 'batch', 'date')     # the day's note reads them (`_day`)
    # what the question reads: a plan saved with none of them changed is not asked again
    ASKED_OF = frozenset({'unit', 'batch', 'date', 'planned_count', 'planned_kg', 'cancelled_reason'})

    expected_ack = forms.CharField(label=_('Plan it anyway'), required=False, widget=AcknowledgeInput,
                                   help_text=_('Going on is stored with what is shown here and logged as critical.'))

    class Meta:
        model = HandlingPlanItem
        fields = tab_fields(PLAN_ITEM_TABS)
        field_classes = {'unit': UnitChoice, 'destination_unit': UnitChoice, 'batch': BatchChoice,
                         'transport': TransportChoice}
        localized_fields = ['planned_kg']
        help_texts = {
            'planned_count': _('Optional: how many fish.'),
            'planned_kg': _('Optional: their round (live) weight, in kg.'),
            'transport': _('Optional: the wellboat or haulage company.'),
            'slaughter_on': _('Optional: when the fish wait in the wellboat or the slaughterhouse’s pens before they are '
                              'slaughtered. The planned-slaughter notice reports this day; without it, the day they leave '
                              'the unit.'),
            'cancelled_reason': _('Fill it in to cancel the plan; clear it to plan it again.'),
            'time': _('Optional: when the fish are handled, on the site’s clock. The fast is counted to it; without '
                      'it, to the start of the day, and the fish fast longer by the hours before the handling.'),
        }
        widgets = {'date': DATE, 'slaughter_on': DATE, 'time': ClockInput(),
                   'planned_kg': forms.TextInput(attrs=DECIMAL),
                   'vessel': forms.TextInput(attrs={'placeholder': _('e.g. MS Ronja Harvest')}),
                   'notes': forms.Textarea(attrs={'rows': 3})}

    def __init__(self, *args, editor=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.editor = editor                  # who writes it (HandlingPlanItemResource.form): the guard asks as them
        item = self.instance
        kind = self.current('kind') or item.kind or PlanKind.HARVEST
        self.fields['kind'].choices = list(PlanKind.choices)
        if kind == PlanKind.HARVEST:
            del self.fields['destination_unit']
        else:
            del self.fields['facility'], self.fields['slaughter_on']
        stock = stock_read.stock_of(list(Tank.objects.all()))
        units = Tank.objects.filter(pk__in=list(stock)) | Tank.objects.filter(pk=item.unit_id)
        self.fields['unit'].queryset = units.order_by('code')
        self.fields['unit'].empty_label = _('Select a unit')
        homes = {}
        for unit_id, unit_stock in stock.items():
            for share in unit_stock.counted:          # a cleaner fish is culled, not harvested
                homes.setdefault(str(share.batch.pk), []).append(unit_id)
        if item.batch_id:
            homes.setdefault(str(item.batch_id), []).append(item.unit_id)
        batches = Batch.all_objects.filter(pk__in=homes).select_related('species')
        self.fields['batch'].queryset = batches.order_by('-input_date', '-code')
        self.fields['batch'].empty_label = _('Select a batch')
        DependentSelect.apply(self.fields['batch'], 'unit', homes)
        if kind == PlanKind.HARVEST:
            # The plan is what the planned-slaughter notice reports: the form says what that notice needs, where the
            # field said "optional" and the notice then refused to be filed (flow fault M-12).
            self.fields['planned_kg'].help_text = _(
                'Their round (live) weight, in kg. The plan is saved without it, but the planned-slaughter notice of '
                'its week (Production › Reports) reports these kilos and cannot be filed for a plan that has none.')
            self.fields['facility'].help_text = _(
                'The planned-slaughter notice is filed per facility; it also needs the company that files for the '
                'facility (its operator, Purchasing › Suppliers) to have a 9-digit organisation number.')
        if 'facility' in self.fields:
            facilities = offered_facilities() | SlaughterFacility.objects.filter(pk=item.facility_id)
            self.fields['facility'].queryset = facilities.distinct().order_by('name')
            self.fields['facility'].required = True
            self.fields['facility'].empty_label = _('Select a slaughter facility')
            takes = {}
            for facility in with_linked_species(self.fields['facility'].queryset):
                species = {each.pk for each in facility.linked_species}         # a deleted one still limits it (FAC-5)
                takes[str(facility.pk)] = [str(batch.pk) for batch in batches
                                           if not species or batch.species_id in species]
            DependentSelect.apply(self.fields['facility'], 'batch', takes)
        if 'destination_unit' in self.fields:
            # No unit of a site closed on the plan's day (behaviour catalogue 2-G11, review 1 of core-fixes-1, L5; H2-11
            # of REVIEW-2 of core-fixes-3: on that day, not now): it takes no fish; the plan's own destination stays
            # offered, so an edit does not lose it unseen.
            self.fields['destination_unit'].queryset = (
                Tank.objects.filter(on_an_open_site(item.date) | Q(pk=item.destination_unit_id)).order_by('code'))
            self.fields['destination_unit'].empty_label = _('Not chosen yet')
        self.fields['transport'].queryset = transport_suppliers()
        self.fields['transport'].empty_label = _('None')
        if not self.is_bound:
            del self.fields['expected_ack']
        self._day(kind)

    def _day(self, kind):
        """The plan's day: a new one starts on the first day from today a harvest of these fish is suitable (11-G5), on none
        when the end of their withdrawal is not known; beside it, what the medicine withdrawal says of the day it has."""
        item = self.instance
        unit, batch = self.current('unit'), self.current('batch')
        harvest = kind == PlanKind.HARVEST and unit is not None
        said = []
        if not self.is_bound and item._state.adding and item.date is None and 'date' not in self.initial:
            today = local_today(unit) if unit is not None else local_today()
            earliest = check.earliest(unit, batch) if harvest and batch is not None else None
            if earliest is not None:
                said.append(earliest.text())            # '' when they were fed and nothing holds them
            if earliest is None or not earliest.decides:
                self.initial['date'] = today
            elif earliest.day is not None:
                self.initial['date'] = max(earliest.day, today)
        day = self.current('date')
        if harvest and day is not None:
            said.append(check.plan_text(unit, day))
        asking.remark(self, 'date', ' '.join(str(text) for text in said if text))

    def clean_cancelled_reason(self):
        return self.cleaned_data['cancelled_reason'].strip()

    def clean(self):
        """A destination chosen, or a day changed, onto a site closed on the plan's day is refused (H2-11): the list was
        drawn for the day the form opened with."""
        data = super().clean()
        edited = not self.instance._state.adding
        units = {data['unit'].pk} if data.get('unit') is not None else set()
        if edited and self.instance.unit_id:
            units.add(self.instance.unit_id)              # the unit it has, as stored (the choices are the person's)
        if units and data.get('date') is not None:
            # first, before anything else is said: a plan of this unit on that day must be one its writer may read
            # (core-fixes-6a-2 B3; REVIEW-1 of core-fixes-6a, M6: a plan dated inside a past cell's days, written through
            # crud past every guard, vanished for its writer into the trial's records). Its batch and destination are
            # chosen among what the writer may see (the choices are read through the sealed managers): `own`.
            if self.editor is None:
                raise TypeError('A plan is checked against who writes it: HandlingPlanItemForm(editor=...).')
            refuse_withheld(self.editor, units, [(HandlingPlanItem, [self.instance.pk])] if edited else (),
                            dated=(HandlingPlanItem, data['date']), own=True)
        unit, day = data.get('destination_unit'), data.get('date')
        if (unit is not None and day is not None and on_a_closed_site(unit, day)
                and (unit.pk != self.instance.destination_unit_id or day != self.instance.date)):
            site = unit.production_department.site
            self.add_error('destination_unit', _('%(unit)s is on %(site)s, which is closed from %(day)s: it takes '
                                                 'no fish on the plan’s day.') % {
                'unit': unit.code, 'site': site.name, 'day': shown_date(site.closed_on or day)})
        return data

    def _post_clean(self):
        """The question last, of a plan nothing refuses (the model's checks are done here): the box comes with what it
        answers, and its tick holds for those words only."""
        super()._post_clean()
        found = None
        if not self.errors and (self.instance._state.adding or self.ASKED_OF.intersection(self.changed_data)):
            found = enough.expected(self.instance)
        said = found.asked if found is not None else ''
        self.instance.unchecked = found.unchecked if found is not None else ''
        if not said:
            del self.fields['expected_ack']
            return
        shown = unusual.fingerprint([lambda: said])
        self.fields['expected_ack'].widget.fingerprint = shown
        self.tabs = [(key, label, [*names, 'expected_ack'] if key == 'plan' else names) for key, label, names in self.tabs]
        self.instance.gone_past = self.cleaned_data.get('expected_ack') == shown
        if not self.instance.gone_past:
            self.add_error('expected_ack', said)


def planned_kg(count, target_g):
    """The round kilos a count of fish weighs at a target weight, to the gram."""
    return (Decimal(count) * target_g / 1000).quantize(Decimal('0.001'), rounding=ROUND_HALF_UP)

