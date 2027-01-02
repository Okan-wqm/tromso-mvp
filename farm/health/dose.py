"""A treatment's dose against the amount of medicine typed or taken from the store (the owner's suggestions, A1): a zero too many or
a wrong unit is found before the treatment is saved. THE one place that works out what a dose gives:

    mg/kg biomass per day     dose × the fish's biomass × the days of the course ÷ the medicine's strength
    mg/L                      dose × the units' water × the days ÷ the strength; a bath only
    mL per fish               dose × the fish, once however many days the work took

The biomass is the program's one estimate of the first day (farm.feeding.read.thresholds_of, what the question about a day's feed
reads), the water a unit's water volume, or its whole volume. An amount further from it than the farm's limit
(core.platform.unusual_dose_percent) is asked about where it is entered: with the treatment, when its paperwork is completed, or as
it is taken from the store. Never refused. **A bath has a smaller limit of its own** (core.platform.unusual_bath_percent): its water
is measured, not estimated, and too much acts on all the fish at once. What an amount gives in the water is always said as a
concentration (`in_water`), so whoever reads the label's mg/L sees it beside the dose's. Too little is not asked about in two
cases, because it is right in ordinary work: a bath (the water is lowered, or the bath is in a tarpaulin or a wellboat, whose water
nobody records: what the amount is enough for is said) and a taking from the store, which may be one of several.

What cannot be compared is said with its reason, never passed over: no dose, no strength, a strength per mL of an amount that is
weighed. The strength of a percent is by weight for an amount that is weighed, and grams in 100 mL for one in litres."""
from dataclasses import dataclass
from decimal import Decimal

from django.utils.translation import gettext as _, ngettext

from core import platform
from farm.feeding import read as feeding_read
from farm.models import Medicine
from farm.models.health import AmountUnit, DoseUnit, StrengthUnit, TreatmentMethod
from farm.stock.dates import shown_date
from farm.templatetags.feeding import exact
from farm.templatetags.stock import number

# One amount unit in g, or in mL for a litre.
SIZE = {AmountUnit.GRAM: Decimal(1), AmountUnit.KILO: Decimal(1000), AmountUnit.TONNE: Decimal(1000000),
        AmountUnit.LITRE: Decimal(1000)}
# The mg of active substance in a g of the medicine, or in a mL where the strength is per mL.
MG_IN_ONE = {StrengthUnit.MG_PER_G: Decimal(1), StrengthUnit.G_PER_KG: Decimal(1), StrengthUnit.MG_PER_KG: Decimal('0.001'),
             StrengthUnit.MG_PER_ML: Decimal(1), StrengthUnit.PERCENT: Decimal(10)}


@dataclass(frozen=True)
class Given:
    """What a dose gives: the amount of the medicine in the unit asked, and how it was worked out (`parts`: a sign and what
    says each factor, in the language of the moment: a question is asked in the person's language and logged in English). `water_m3`: the
    water of a bath, which may be less than the units'."""
    amount: Decimal
    parts: tuple
    water_m3: Decimal = None
    mg_per_l: Decimal = None                 # of a bath: its dose, and the days it is given on, one bath a day
    days: int = 1

    @property
    def basis(self):
        return ' '.join(f'{sign} {say()}' if sign else say() for sign, say in self.parts)

    def in_water(self, amount, unit):
        """The concentration `amount` gives in the bath's water, beside its dose; '' of what is no bath."""
        if self.water_m3 is None:
            return ''
        params = {'amount': said(amount, unit, typed=True), 'water': figure(self.water_m3),
                  'strength': figure(self.mg_per_l * amount / self.amount), 'dose': exact(self.mg_per_l), 'count': self.days}
        if self.days > 1:
            return ngettext(
                '%(amount)s over %(count)d day in %(water)s m³ of water gives %(strength)s mg/L each day; the dose is %(dose)s mg/L.',
                '%(amount)s over %(count)d days in %(water)s m³ of water gives %(strength)s mg/L each day; the dose is %(dose)s mg/L.',
                self.days) % params
        return _('%(amount)s in %(water)s m³ of water gives %(strength)s mg/L; the dose is %(dose)s mg/L.') % params


@dataclass(frozen=True)
class OffDose:
    """An amount further from its dose than the farm's limit: asked, and an entry of the log that is critical when gone past."""
    medicine: Medicine
    amount: Decimal
    unit: str                                # an AmountUnit
    given: Given
    limit: int
    taken: bool = False                      # from the store, this taking with those before it
    entered: tuple = ()                      # what the person entered, which an answer is about

    warning = ''                             # not a handling warning: nothing is stored but the log entry
    critical = True

    @property
    def percent(self):
        return 100 * (self.amount - self.given.amount) / self.given.amount

    def key(self):
        return f'dose:{self.medicine.pk}:{self.percent > 0}:' + ':'.join(map(str, self.entered))

    def message(self):
        text = self._off()
        if self.given.water_m3 is None:
            return text
        return ' '.join([text, self.given.in_water(self.amount, self.unit), *(
            [_('A bath too strong can kill the fish: if it is not given yet, have the vet confirm it first.')] if self.percent > 0 else [])])

    def _off(self):
        params = {'amount': said(self.amount, self.unit, typed=True), 'medicine': self.medicine,
                  'percent': number(abs(self.percent)), 'given': said(self.given.amount, self.unit), 'basis': self.given.basis,
                  'limit': self.limit}
        if self.taken:
            return _('With this, %(amount)s of %(medicine)s is taken for the treatment: %(percent)s %% above the %(given)s its dose '
                     'gives (%(basis)s; asked above %(limit)s %%). Check the quantity, the dose and their units.') % params
        if self.percent > 0:
            return _('%(amount)s of %(medicine)s is %(percent)s %% above the %(given)s its dose gives (%(basis)s; asked above '
                     '%(limit)s %%). Check the amount, the dose and their units.') % params
        return _('%(amount)s of %(medicine)s is %(percent)s %% below the %(given)s its dose gives (%(basis)s; asked above '
                 '%(limit)s %%). Check the amount, the dose and their units.') % params


def figure(value):
    """A worked-out amount to three figures: 17.5, 0.0035, 6,061."""
    decimals = min(max(2 - value.adjusted(), 0), 6) if value else 0
    shown = value.quantize(Decimal(1).scaleb(-decimals)).normalize()
    return number(shown, max(-shown.as_tuple().exponent, 0))


def said(amount, unit, typed=False):
    return f'{exact(amount) if typed else figure(amount)} {AmountUnit(unit).label}'


def _strength(medicine, unit):
    """(the mg of active substance in a g or a mL of the medicine, what says it), or (None, why it does not compare with an amount in
    `unit`)."""
    value, of, litres = medicine.strength_value, medicine.strength_unit, unit == AmountUnit.LITRE
    if not value:
        return None, _('the strength of %(medicine)s is not registered (Reference data › Medicines)') % {'medicine': medicine}
    if of != StrengthUnit.PERCENT and litres != (of == StrengthUnit.MG_PER_ML):
        return None, _('the strength of %(medicine)s is %(strength)s and the amount is in %(unit)s') % {
            'medicine': medicine, 'strength': f'{exact(value)} {StrengthUnit(of).label}', 'unit': AmountUnit(unit).label}

    def said():
        label = f'{exact(value)} {StrengthUnit(of).label}'
        return _('%(strength)s (%(grams)s g in a litre)') % {'strength': label, 'grams': exact(value * 10)} \
            if litres and of == StrengthUnit.PERCENT else label
    return value * MG_IN_ONE[of], said


def _codes(units):
    return ', '.join(sorted(unit.code for unit in units))


def _held(units, day):
    """(the biomass in kg, the fish, the Threshold whose measured point is the oldest of them or None) of the units on `day`."""
    books = feeding_read.books_on([unit.pk for unit in units], day)
    found = feeding_read.thresholds_of(books, day).values()
    oldest = min((each for each in found if each.anchor), key=lambda each: each.measured_on, default=None)
    return (sum((each.biomass_kg for each in found), Decimal(0)), sum(sum(book.fish.values()) for book in books.values()),
            oldest)


def given(units, first, last, method, medicine, dose, dose_unit, unit):
    """(Given, '') of a course's dose as an amount in `unit`, or (None, why it cannot be worked out)."""
    if not dose:
        return None, _('no dose is said')
    days = (max(first, last or first) - first).days + 1
    parts = [('', lambda: f'{exact(dose)} {DoseUnit(dose_unit).label}')]
    if dose_unit == DoseUnit.ML_PER_FISH:
        if unit != AmountUnit.LITRE:
            return None, _('the dose is in mL and the amount in %(unit)s') % {'unit': AmountUnit(unit).label}
        fish = _held(units, first)[1]
        if not fish:
            return None, _no_fish(units, first)
        return Given(dose * fish / 1000, (*parts, ('×', lambda: _('%(fish)s fish') % {'fish': number(fish)}))), ''
    strength, how = _strength(medicine, unit)
    if strength is None:
        return None, how
    if dose_unit == DoseUnit.MG_PER_L:
        if method != TreatmentMethod.BATH:
            return None, _('a dose in mg/L is of the water it is given in, and only a bath’s is the unit’s')
        volumes = [each.water_volume_m3 or each.volume_m3 for each in units]
        if not all(volumes):
            return None, _('the volume of %(units)s is not known') % {
                'units': _codes(each for each, volume in zip(units, volumes) if not volume)}
        water = sum(volumes)
        milligrams = dose * water * 1000 * days
        parts.append(('×', lambda: _('%(volume)s m³ of water') % {'volume': figure(water)}))
    else:
        water = None
        kilos, _fish, oldest = _held(units, first)
        if not kilos:
            return None, _no_fish(units, first)
        milligrams = dose * kilos * days
        parts.append(('×', lambda: _('%(kilos)s kg of fish, %(anchor)s and the growth since') % {
            'kilos': figure(kilos), 'anchor': oldest.anchor} if oldest else _('%(kilos)s kg of fish') % {'kilos': figure(kilos)}))
    if days > 1:
        parts.append(('×', lambda: ngettext('%(count)d day', '%(count)d days', days) % {'count': days}))
    bath = (water, dose, days) if water is not None else ()
    return Given(milligrams / strength / SIZE[unit], (*parts, ('÷', how)), *bath), ''


def _no_fish(units, day):
    return _('how much fish %(units)s held on %(date)s is not known') % {'units': _codes(units), 'date': shown_date(day)}


def compare(units, first, last, method, medicine, dose, dose_unit, amount, unit, taken=False):
    """(OffDose or None, what is said and not asked or '') of `amount` in `unit` of a course's medicine: nothing of a course
    without a medicine or whose amount is not said, nor of a dose without its unit (the form's own error)."""
    if medicine is None or amount is None or not unit or first is None or not units or dose and not dose_unit:
        return None, ''
    found, why = given(units, first, last, method, medicine, dose, dose_unit, unit)
    if found is None:
        return None, _('The amount is not checked against the dose: %(why)s.') % {'why': why}
    bath = found.water_m3 is not None
    limit = platform.unusual_bath_percent() if bath else platform.unusual_dose_percent()
    entered = (amount, unit, dose, dose_unit, first, last, *sorted(str(each.pk) for each in units))
    off = OffDose(medicine, amount, unit, found, limit, taken, entered)
    if off.percent > limit:
        return off, ''
    if -off.percent <= limit or taken:
        return None, found.in_water(amount, unit)
    if not bath:
        return off, ''
    return None, found.in_water(amount, unit) + ' ' + _('At this dose %(amount)s is enough for %(enough)s m³ of water; the units hold %(water)s m³. That is right when the '
                   'water was lowered, or the bath was in a tarpaulin or a wellboat; otherwise check the amount.') % {
        'amount': said(amount, unit, typed=True), 'enough': figure(found.water_m3 * amount / found.amount),
        'water': figure(found.water_m3)}


def _course(treatment):
    return (list(treatment.units.select_related('production_department__site')), treatment.start_date, treatment.end_date,
            treatment.method, treatment.medicine, treatment.dose_value, treatment.dose_unit)


def of(treatment, amount, unit, taken=False):
    """`compare` for a stored treatment, with an amount typed for it or taken from the store for it."""
    return compare(*_course(treatment), amount, unit, taken=taken)


def before_taking(treatment, unit, taken):
    """What Take from the store says before anything is taken, in `unit` as the store counts the medicine: what the dose gives, or
    why it is not known, and how much was `taken` already."""
    found, why = given(*_course(treatment), unit)
    text = (_('Its dose gives %(given)s (%(basis)s).') % {'given': said(found.amount, unit), 'basis': found.basis} if found
            else _('The amount is not checked against the dose: %(why)s.') % {'why': why})
    if not taken:
        return text
    return ' '.join(filter(None, (text, _('Taken so far: %(taken)s.') % {'taken': said(taken, unit, typed=True)},
                                  found.in_water(taken, unit) if found else '')))


def after_taking(treatment, unit, taken):
    """The concentration all that is `taken` from the store for a bath gives in its water; '' of what is no bath or cannot be worked
    out (Take from the store said why before it was taken)."""
    found, _why = given(*_course(treatment), unit)
    return found.in_water(taken, unit) if found else ''
