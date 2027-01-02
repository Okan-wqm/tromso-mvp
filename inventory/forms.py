"""The store's forms: the storage location tab (core.crud) with its reorder levels, and the dialogs of
Operations › Storage, each one call of the write path (inventory/services.py). They are the stock's
dialogs (farm/forms/stock.py): a token so a form sent twice records once, the farm's today, the service's
reasons on the field they concern. Every reference is a choice from a list: a site, a location, a product (a feed or
a medicine), a supplier, a lot in a location; the only typed texts are a new lot's number as printed on the bag or box
and the supplier's document number."""
import uuid
from decimal import Decimal

from django import forms
from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.utils.translation import gettext_lazy as _, ngettext_lazy

from core.crud import BoundedModelForm, CodedFormMixin, Fieldset, RowFormSet, TabbedForm, tab_fields
from core.formsets import formset_factory, inlineformset_factory
from core.widgets import CODE, EMPTY_CHOICE, ClockInput, DependentSelect
from farm.forms.equipment import WORKING_FIRST, FeederChoice
from farm.forms.health import dose_acknowledgement
from farm.forms.stock import DATE, DECIMAL, NOTES, Acknowledged, ServiceErrors
from farm.models import Equipment, EquipmentType, Feed, Medicine, Site, Supplier
from farm.models.feed import currency_code
from farm.models.supplier import SupplyCategory
from farm.stock.dates import shown_date, site_today

from . import services
from .templatetags.inventory import shown_quantity
from .models import (
    DELIVERY_ACKS, MEDICINE_ACK, MEDICINE_UNITS, QUANTITY, CountSide, InventoryLot, InventoryOperation, IssueReason, ReorderLevel,
    StorageLocation, WriteOffReason,
)

QUANTITY_FIELD = {**QUANTITY, 'min_value': Decimal('0.001'), 'localize': True, 'widget': forms.TextInput(attrs=DECIMAL)}
# The categories the store keeps, whose suppliers a delivery offers.
STOCKED = [SupplyCategory.FEED, SupplyCategory.MEDICINES]


# ---- a product: a feed or a medicine ----------------------------------------------------------------
def product_label(product):
    """Grower 4 (GR-4) for a feed; "Salmosan (medicine)" for a medicine."""
    if isinstance(product, Medicine):
        return _('%(medicine)s (medicine)') % {'medicine': product}
    return str(product)


def product_key(product):
    """A product as one value of a choice: "feed:<id>" or "medicine:<id>"."""
    return f'{"medicine" if isinstance(product, Medicine) else "feed"}:{product.pk}'


class ProductChoice(forms.ChoiceField):
    """A feed or a medicine, as one choice (ProductRows gives the lists, read once per list of rows); it cleans to the
    Feed or the Medicine."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.set_products(())

    def set_products(self, products):
        self.products = {product_key(product): product for product in products}
        self.choices = [('', _('Select a feed or a medicine'))] + [
            (key, product_label(product)) for key, product in self.products.items()]

    def clean(self, value):
        value = super().clean(value)
        return self.products.get(value) if value else None


# Said at the box of a quantity whose product is chosen beside it: what the figure is of (500 kg, never 500 bags).
COUNTED_IN = _('Feed in kg; a medicine in kg or L, as it is counted.')


def unit_choice():
    """What a medicine the store never held is counted in (inventory.services.item_for): asked, no default."""
    return forms.ChoiceField(
        label=_('Counted in'), required=False,
        # said in the choice itself: a row of products shows no help, and a feed needs none chosen
        choices=[('', _('Only for a new medicine')), *((unit.value, unit.label) for unit in MEDICINE_UNITS)],
        help_text=_('For a medicine the store has not held before: kg or L. Feed is in kg.'))


class ProductRows(forms.BaseFormSet):
    """Rows that choose a product: the feeds and medicines are read once for the whole list (`products()`), not per
    row."""

    def products(self):
        raise NotImplementedError

    def get_form_kwargs(self, index):
        if not hasattr(self, '_products'):
            self._products = list(self.products())
        return {**super().get_form_kwargs(index), 'products': self._products}


# ---- Company › Facility › Storage locations ------------------------------------------------------
LOCATION_TABS = [
    ('general', _('General'), ['site', 'name', 'code', 'kind', 'status', 'feeder']),
    ('capacity', _('Capacity and notes'), [
        Fieldset(_('Capacity'), ['capacity', 'capacity_unit'],
                 _('Optional. Above it the overview warns; nothing is refused. Feed is counted in kg.')),
        'notes',
    ]),
]


class StorageLocationForm(CodedFormMixin, TabbedForm):
    """A storage location: its site, chosen once; a silo may name the feeder it fills, a feeder of its site."""

    rare = ('feeder',)
    again = ('site', 'kind')
    mine = 'site'

    tabs = LOCATION_TABS
    fixed_after_creation = ('site',)

    class Meta:
        model = StorageLocation
        fields = tab_fields(LOCATION_TABS)
        field_classes = {'feeder': FeederChoice}
        localized_fields = ['capacity']
        help_texts = {
            'site': _('A location stays on the site it was created on.'),
            'code': _('Your own short code: capital letters, digits, hyphens and underscores.'),
            'status': _('An inactive location takes no new stock; what it holds still shows and can leave.'),
            'feeder': _('A silo only: the feeder it fills, on the same site.'),
        }
        widgets = {
            'name': forms.TextInput(attrs={'placeholder': _('e.g. Feed store 1')}),
            'code': forms.TextInput(attrs={'placeholder': _('e.g. FS-01'), 'data-uppercase': ''}),
            'capacity': forms.TextInput(attrs=DECIMAL),
            'notes': NOTES,
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        site = self.fields['site']
        site.queryset = Site.objects.all()
        site.required = True
        site.empty_label = _('Select a site')
        self.fields['kind'].choices = [('', _('Select a kind'))] + list(StorageLocation.Kind.choices)
        self.fields['capacity_unit'].choices = [EMPTY_CHOICE] + list(StorageLocation._meta.get_field(
            'capacity_unit').choices)
        feeders = (Equipment.objects.filter(equipment_type__category=EquipmentType.Category.FEEDING,
                                            production_department__site__isnull=False)
                   .select_related('production_department').order_by(WORKING_FIRST, 'name'))
        feeder = self.fields['feeder']
        feeder.queryset = feeders
        feeder.empty_label = _('None')
        DependentSelect.apply(feeder, 'site', {str(item.pk): str(item.production_department.site_id)
                                               for item in feeders})


NO_MEDICINE_LEVEL = _('A medicine has no reorder level: it is ordered on prescription for one treatment, and none is kept for '
                      'later use. Remove this row.')


class ReorderLevelForm(BoundedModelForm):
    """A row of a location's reorder levels: a feed and the quantity below which it is low there. The row stores the
    feed's item of the store (RowList.values). A medicine has none (LAW-2): one kept from before is shown, warns of
    nothing (inventory.read.overview) and is removed at the list's next save."""

    product = ProductChoice(label=_('Product'))

    class Meta:
        model = ReorderLevel
        fields = ['product', 'level']
        localized_fields = ['level']
        widgets = {'level': forms.TextInput(attrs={**DECIMAL, 'placeholder': _('e.g. 2000')})}
        labels = {'level': _('Reorder level')}
        help_texts = {'level': _('In kg.')}

    def __init__(self, *args, products=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['product'].set_products(products)
        if self.instance.pk:
            self.initial['product'] = product_key(self.instance.item.product)

    def clean_product(self):
        product = self.cleaned_data['product']
        if isinstance(product, Medicine):
            raise ValidationError(NO_MEDICINE_LEVEL)
        return product

    def validate_constraints(self):
        # One row per item spans the whole list, saved as a full replace: the formset checks it.
        pass


class BaseReorderLevelFormSet(RowFormSet):
    default_error_messages = {
        'too_many_forms': ngettext_lazy('A location has at most %(num)d reorder level.',
                                        'A location has at most %(num)d reorder levels.', 'num'),
    }

    def get_form_kwargs(self, index):
        if not hasattr(self, '_products'):
            kept = Medicine.objects.filter(inventory_items__reorder_levels__location=self.instance.pk).order_by('name')
            self._products = [*Feed.objects.order_by('name'), *(kept if self.instance.pk else ())]
        return {**super().get_form_kwargs(index), 'products': self._products}

    def clean(self):
        super().clean()
        products = [product_key(row['product']) for row in self.kept_rows() if row.get('product')]
        if len(products) != len(set(products)):
            raise ValidationError(_('One reorder level per product.'))


ReorderLevelFormSet = inlineformset_factory(
    StorageLocation, ReorderLevel, form=ReorderLevelForm, formset=BaseReorderLevelFormSet,
    can_delete=True, max_num=100,
)


# ---- the dialogs of Operations › Storage ---------------------------------------------------------
class Dialog(Acknowledged, ServiceErrors, forms.Form):
    """What every dialog has: the token, the date (the farm's today on the site's clock), the time it happened and
    notes."""

    rare = ('at', 'notes')

    token = forms.UUIDField(widget=forms.HiddenInput)
    date = forms.DateField(label=_('Date'), widget=DATE)
    # The time it happened (REVIEW-2 of core-fixes-3): never offered, so a time is always the person's (a time shown for
    # today would be sent for the counted day the date is changed to); the service asks it when the day has a count.
    at = forms.TimeField(label=_('Time'), required=False, widget=ClockInput(),
                         help_text=_('On the site’s clock. Asked when the day has a count; left empty, it is now on '
                                     'today and the start of the day on another day.'))
    notes = forms.CharField(label=_('Notes'), max_length=2000, required=False, widget=NOTES)
    # On which side of the day's count whose time was not given it happened: shown only once the service asks
    # (`shown_acks`), with no default.
    side = forms.ChoiceField(label=_('Side of the count'), choices=CountSide.choices, required=False,
                             widget=forms.RadioSelect)
    ack_fields = ('side',)
    # The voided operation it is entered again in place of (the movements' "Enter again"): on its day at its locations it
    # keeps that one's time (H1 of REVIEW-1, H2-2 of REVIEW-2 of core-fixes-3).
    replaces = forms.ModelChoiceField(queryset=InventoryOperation.all_objects.filter(is_deleted=True), required=False,
                                      widget=forms.HiddenInput)

    service_fields = {'replaces': NON_FIELD_ERRORS}

    def __init__(self, *args, site=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['date'].initial = site_today(site)
        self.fields['token'].initial = uuid.uuid4()

    def placed(self):
        """The keywords that place the operation in its day (inventory.services `_placed`: `at`, `replaces`)."""
        return {'at': self.cleaned_data.get('at'), 'side': self.cleaned_data.get('side') or None,
                'replaces': self.cleaned_data.get('replaces')}


class SupplierChoice(forms.ModelChoiceField):
    """Live suppliers of what the store keeps, with the status of those not active."""

    def label_from_instance(self, supplier):
        if supplier.status == Supplier.Status.ACTIVE:
            return str(supplier)
        return f'{supplier} · {supplier.get_status_display()}'


def suppliers():
    return Supplier.objects.filter(supplies__overlap=STOCKED).order_by('name')


class LocationChoice(forms.ModelChoiceField):
    def label_from_instance(self, location):
        return f'{location.code} · {location.name} ({location.site.name})'


def active_locations():
    return StorageLocation.objects.filter(status=StorageLocation.Status.ACTIVE).select_related('site').order_by(
        'site__name', 'code')


class ReceiptForm(Dialog):
    """A delivery: the supplier (a live supplier of feed or of medicines, Purchasing › Suppliers; each line's product
    is checked against what it supplies), the day, the supplier's document number; its lines below
    (ReceiptLineFormSet)."""

    supplier = SupplierChoice(label=_('Supplier'), queryset=Supplier.objects.none())
    reference = forms.CharField(label=_('Supplier’s document number'), max_length=100, required=False,
                                help_text=_('Optional: the number of the delivery note or invoice.'))
    # Asked by the service, each shown once it applies (`shown_acks`): it warns, it never refuses.
    supplier_ack = forms.BooleanField(
        label=_('Record it from this supplier all the same'), required=False,
        help_text=_('A supplier on hold or blocked is not bought from. Tick it when the goods were taken in all the same '
                    '(the activity log marks it critical).'))
    expired_ack = forms.BooleanField(
        label=_('The expired lot was taken in'), required=False,
        help_text=_('Check the date on the bag or box first. Tick it when the goods were taken in all the same (the '
                    'activity log marks it critical), and write off what is not to be used.'))
    no_lot_ack = forms.BooleanField(
        label=_('The medicated feed came without its lot number or expiry'), required=False,
        help_text=_('Fill them in when the bag or the delivery note has them. Tick it only when neither does (the '
                    'activity log marks it critical).'))
    ack_fields = ('side', *DELIVERY_ACKS)

    field_order = ['supplier', 'date', 'at', 'reference', 'notes']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['supplier'].queryset = suppliers()
        self.fields['supplier'].empty_label = _('Select a supplier')

    def save(self, user, lines):
        data = self.cleaned_data
        return services.receive(
            user, supplier=data['supplier'], day=data['date'], reference=data['reference'], notes=data['notes'],
            lines=[(row['product'], row['lot_number'], row['expiry_date'], row['location'], row['quantity'],
                    row['unit_cost'], row['currency'], row['prescription_ref'], row['ordered_for']) for row in lines],
            token=data['token'], units=units_of(lines), acks=[name for name in DELIVERY_ACKS if data[name]],
            **self.placed())


def units_of(rows):
    """{medicine: unit} of the rows that say what a medicine is counted in (item_for asks it of a medicine the store
    never held); two units said for one medicine are refused."""
    units = {}
    for row in rows:
        product, unit = row.get('product'), row.get('unit')
        if unit and isinstance(product, Medicine):
            if units.setdefault(product, unit) != unit:
                raise ValidationError({'lines': _('%(medicine)s is given two units: say one.') % {'medicine': product}})
    return units


# A lot's expiry is a day (SPEC 2.3): a label with a month only is that month's last day, never its first, which would
# read the lot expired a month early (REVIEW-slice1 L5).
MONTH_ONLY = _('A label with a month only (EXP 03/2027): its last day, 31.03.2027.')


class ReceiptLineForm(forms.Form):
    """A line of a delivery: the product (a feed or a medicine), its lot (the number and expiry printed on the bag or
    box; both optional for feed, required for a medicine), the location it goes into, the quantity in the product's
    unit (kg for feed; kg or L for a medicine, said once, "Counted in"), what one unit cost, and what a medicine was
    ordered for: its prescription and its site (inventory/ordered.py; LAW-2)."""

    rare = ('unit', 'unit_cost', 'currency', 'prescription_ref', 'ordered_for')

    product = ProductChoice(label=_('Product'))
    lot_number = forms.CharField(label=_('Lot number'), max_length=100, required=False, widget=forms.TextInput(attrs=CODE))
    expiry_date = forms.DateField(label=_('Expiry date'), required=False, widget=DATE, help_text=MONTH_ONLY)
    location = LocationChoice(label=_('Location'), queryset=StorageLocation.objects.none())
    quantity = forms.DecimalField(label=_('Quantity'), help_text=COUNTED_IN, **QUANTITY_FIELD)
    unit = unit_choice()
    unit_cost = forms.DecimalField(label=_('Cost per unit'), max_digits=14, decimal_places=4, min_value=0,
                                   required=False, localize=True, widget=forms.TextInput(attrs=DECIMAL))
    currency = forms.CharField(label=_('Currency'), max_length=3, required=False,
                               widget=forms.TextInput(attrs={'placeholder': 'NOK', 'data-uppercase': '',
                                                             'maxlength': 3}))
    prescription_ref = forms.CharField(
        label=_('Prescription number'), max_length=100, required=False,
        help_text=_('A medicine only: the prescription it was ordered on.'))
    ordered_for = forms.ModelChoiceField(
        label=_('Ordered for'), queryset=Site.objects.none(), required=False, empty_label=_('The location’s own site'),
        help_text=_('A medicine only: the site whose fish it was ordered for.'))

    def __init__(self, *args, products=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['product'].set_products(products)
        self.fields['location'].queryset = active_locations()
        self.fields['ordered_for'].queryset = Site.objects.order_by('name')

    def clean(self):
        cleaned = super().clean()
        currency = (cleaned.get('currency') or '').strip().upper()
        cleaned['currency'] = currency
        if currency:
            try:
                currency_code(currency)          # the database check's rule (G-B: "kr" was a server error)
            except ValidationError as error:
                self.add_error('currency', error)
                return cleaned
        if 'unit_cost' in cleaned and (cleaned['unit_cost'] is None) != (not currency):
            self.add_error('currency' if cleaned['unit_cost'] is not None else 'unit_cost',
                           _('A unit cost needs its currency, and a currency a unit cost.'))
        return cleaned


class ReceiptRows(ProductRows):
    def products(self):
        return [*Feed.objects.filter(status=Feed.Status.ACTIVE).order_by('name'),
                *Medicine.objects.filter(status=Medicine.Status.ACTIVE).order_by('name')]


ReceiptLineFormSet = formset_factory(ReceiptLineForm, formset=ReceiptRows, min_num=1, validate_min=True, max_num=30)


def kept_rows(formset):
    """The cleaned rows that name what they are about (a row added and left blank is dropped)."""
    return [row.cleaned_data for row in formset.forms if row.cleaned_data and any(
        row.cleaned_data.get(name) for name in ('product', 'lot'))]


class BucketChoice(forms.ChoiceField):
    """A lot in a location with stock, as one choice: "FS-01 · Feed 3 mm (F3) · lot 4711, expires
    1 Mar 2027 — 1,200 kg". Its value is "<location id>:<lot id>"; it cleans to (location, lot)."""

    def __init__(self, *args, buckets=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.set_buckets(buckets)

    def set_buckets(self, buckets):
        self.buckets = {f'{row.location.pk}:{row.lot.pk}': row for row in buckets}
        self.choices = [('', _('Select a lot in a location'))] + [
            (key, bucket_label(row)) for key, row in self.buckets.items()]

    def clean(self, value):
        value = super().clean(value)
        row = self.buckets[value]
        return row.location, row.lot


def bucket_label(row):
    """FS-01 · Feed 3 mm (F3) · lot 4711, expires 1 Mar 2027 — 1,200 kg"""
    params = {'location': row.location.code, 'item': row.item, 'lot': services.lot_label(row.lot),
              'quantity': shown_quantity(row.quantity, row.item.unit), 'unit': row.item.get_unit_display()}
    if row.lot.number and row.lot.expiry_date:
        return _('%(location)s · %(item)s · lot %(lot)s, expires %(date)s — %(quantity)s %(unit)s') % {
            **params, 'date': shown_date(row.lot.expiry_date)}
    return _('%(location)s · %(item)s · lot %(lot)s — %(quantity)s %(unit)s') % params


def medicine_acknowledgement():
    return forms.BooleanField(
        label=_('Use this medicine all the same'), required=False,
        help_text=_('Mattilsynet: medicine left over from a treatment is not stored at the site for later use, nor used at '
                    'another site. Going on is stored with the movement and logged as critical.'))


class DepartureForm(Dialog):
    """A lot leaving a location: which (a lot in a location with stock), when, how much."""

    source = BucketChoice(label=_('Lot in location'))
    quantity = forms.DecimalField(label=_('Quantity'), **QUANTITY_FIELD)

    service_fields = {'location': 'source', 'lot': 'source', 'lines': NON_FIELD_ERRORS, 'replaces': NON_FIELD_ERRORS}
    field_order = ['source', 'date', 'at', 'quantity']

    def __init__(self, *args, buckets=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['source'].set_buckets(buckets)

    def common(self, user):
        data = self.cleaned_data
        location, lot = data['source']
        return {'location': location, 'lot': lot, 'day': data['date'], 'quantity': data['quantity'],
                'notes': data['notes'], 'token': data['token'], **self.placed()}


# "Treatment" is the reason of takings only, made from the treatment (SPEC 5.17, M6).
ISSUE_REASONS = [choice for choice in IssueReason.choices if choice[0] != IssueReason.TREATMENT]


class IssueForm(DepartureForm):
    reason = forms.ChoiceField(label=_('Reason'), choices=ISSUE_REASONS)
    field_order = ['source', 'date', 'at', 'quantity', 'reason', 'notes']

    def save(self, user):
        return services.issue(user, reason=self.cleaned_data['reason'], **self.common(user))


class TakeForm(DepartureForm):
    """Take from the store (plan/medicine-stock/SPEC.md v2, 4.2): a lot of the treatment's medicine out of a location, on
    a day of its course, dated by default on today within the course. No notes: a taking says nothing of its own. A lot
    ordered for other fish, or left over from an earlier treatment, is asked about (`medicine_ack`; LAW-2), and so is more
    in all than the treatment's dose gives (`dose_ack`; farm/health/dose.py)."""

    medicine_ack = medicine_acknowledgement()
    dose_ack = dose_acknowledgement()
    ack_fields = ('side', MEDICINE_ACK, services.DOSE_ACK)
    field_order = ['source', 'date', 'at', 'quantity']

    def __init__(self, *args, treatment, **kwargs):
        super().__init__(*args, **kwargs)
        self.treatment = treatment
        del self.fields['notes']
        today = self.fields['date'].initial
        self.fields['date'].initial = min(max(today, treatment.start_date), treatment.end_date)

    def save(self, user):
        data = self.cleaned_data
        location, lot = data['source']
        return services.draw_for_treatment(user, treatment=self.treatment, location=location, lot=lot,
                                           day=data['date'], quantity=data['quantity'], token=data['token'],
                                           acks=[name for name in (MEDICINE_ACK, services.DOSE_ACK) if data[name]],
                                           **self.placed())


class WriteOffForm(DepartureForm):
    reason = forms.ChoiceField(label=_('Reason'), choices=WriteOffReason.choices)
    field_order = ['source', 'date', 'at', 'quantity', 'reason', 'notes']

    def save(self, user):
        return services.write_off(user, reason=self.cleaned_data['reason'], **self.common(user))


class ReturnForm(DepartureForm):
    supplier = SupplierChoice(label=_('Supplier'), queryset=Supplier.objects.none(),
                              help_text=_('Who it goes back to.'))
    reference = forms.CharField(label=_('Supplier’s document number'), max_length=100, required=False,
                                help_text=_('Optional: the number of the return note.'))
    field_order = ['source', 'date', 'at', 'quantity', 'supplier', 'reference', 'notes']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['supplier'].queryset = suppliers()
        self.fields['supplier'].empty_label = _('Select a supplier')

    def save(self, user):
        data = self.cleaned_data
        return services.return_to_supplier(user, supplier=data['supplier'], reference=data['reference'],
                                           **self.common(user))


class TransferForm(DepartureForm):
    destination = LocationChoice(label=_('To location'), queryset=StorageLocation.objects.none(),
                                 help_text=_('Any active location, on this site or another.'))
    medicine_ack = medicine_acknowledgement()
    ack_fields = ('side', MEDICINE_ACK)
    field_order = ['source', 'destination', 'date', 'at', 'quantity', 'notes']
    service_fields = {**DepartureForm.service_fields, 'location': 'source'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['destination'].queryset = active_locations()
        self.fields['destination'].empty_label = _('Select a location')

    def save(self, user):
        common = self.common(user)
        return services.transfer(user, source=common.pop('location'), destination=self.cleaned_data['destination'],
                                 acks=[MEDICINE_ACK] if self.cleaned_data[MEDICINE_ACK] else [], **common)


class CountForm(Dialog):
    """A count of one location at a time of a day: the location and the day decide the lots listed (the
    book then, computed on read); changing either renders the form again (core.crud's draft)."""

    location = LocationChoice(label=_('Location'), queryset=StorageLocation.objects.none())

    service_fields = {'lines': NON_FIELD_ERRORS, 'lot': NON_FIELD_ERRORS, 'quantity': NON_FIELD_ERRORS,
                      'replaces': NON_FIELD_ERRORS}
    field_order = ['location', 'date', 'at', 'notes']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['location'].queryset = StorageLocation.objects.select_related('site').order_by('site__name', 'code')
        self.fields['location'].empty_label = _('Select a location')
        for name in ('location', 'date', 'at'):          # the time decides the book shown too
            self.fields[name].widget.attrs['data-refresh'] = '_draft'

    def clean(self):
        """The figures typed are those of the location their lots were listed for (`listed`, which inventory/count.html
        writes with the lots), never those of a location chosen since whose lots were not drawn (INV-V1: a slow or lost
        redraw recorded one location's figures as another's)."""
        cleaned = super().clean()
        location = cleaned.get('location')
        if location is not None and self.data.get('listed', str(location.pk)) != str(location.pk):
            self.add_error('location', _('The dialog did not show the lots of %(location)s yet, so nothing was recorded. '
                                         'It does now: fill it in.') % {'location': location.code})
        return cleaned


class CountLineForm(forms.Form):
    """A lot the book has in the location: the quantity found (0 when none is left)."""

    lot = forms.ModelChoiceField(queryset=InventoryLot.objects.all(), widget=forms.HiddenInput)
    quantity = forms.DecimalField(label=_('Counted'), max_digits=14, decimal_places=3, min_value=0, localize=True,
                                  widget=forms.TextInput(attrs=DECIMAL))


CountLineFormSet = formset_factory(CountLineForm, max_num=500)


class FoundLotForm(forms.Form):
    """A lot found in the location that the book did not have there: its product (any feed or medicine), number and
    expiry (a known lot is reused; a medicine's needs both), what a medicine never held is counted in, and the quantity
    found."""

    product = ProductChoice(label=_('Product'))
    lot_number = forms.CharField(label=_('Lot number'), max_length=100, required=False, widget=forms.TextInput(attrs=CODE))
    expiry_date = forms.DateField(label=_('Expiry date'), required=False, widget=DATE, help_text=MONTH_ONLY)
    unit = unit_choice()
    quantity = forms.DecimalField(label=_('Counted'), help_text=COUNTED_IN, **QUANTITY_FIELD)

    def __init__(self, *args, products=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['product'].set_products(products)


class FoundRows(ProductRows):
    def products(self):
        return [*Feed.objects.order_by('name'), *Medicine.objects.order_by('name')]


FoundLotFormSet = formset_factory(FoundLotForm, formset=FoundRows, max_num=30)
