"""How the feeding figures read on the page, in the person's language (farm/templatetags/stock.py does the
same for the stock): a recorded amount as it was typed, to the gram, a ratio to two decimals, a day as
today, yesterday or its date, and a dash for a value there is none of."""
from dataclasses import dataclass
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django import template
from django.template.defaultfilters import floatformat
from django.utils import formats
from django.utils.translation import gettext as _, ngettext

from ..feeding.ration import band_range
from .stock import DASH, number, percent

register = template.Library()


def amount(kilos):
    """A mass in kilograms as it reads, without trailing zeros: under a kilogram to the gram (0.035: the source rounded to
    0.1 kg, so a 40 g ration read 0.0, FDR-40), from a kilogram up to at most two decimals (12.5, 251.8, 1,250): three
    decimals after the separator read as a group of thousands beside grouped figures, so 251.804 kg read as 251 tonnes
    next to 1,420 kg. The one rule for a mass in every language (the feeding's kilograms, the store's kg items); what is
    recorded keeps its grams. Things counted are shown as recorded (`exact`)."""
    places = Decimal(1).scaleb(-3 if abs(Decimal(kilos)) < 1 else -2)
    shown = Decimal(kilos).quantize(places, rounding=ROUND_HALF_UP)
    return number(shown, max(-shown.normalize().as_tuple().exponent, 0))


def exact(value):
    """A quantity of things counted (doses, bottles) as it was recorded, to its three decimals, trailing zeros dropped:
    never rounded, 4.125 units stay 4.125."""
    shown = Decimal(value).quantize(Decimal('0.001'), rounding=ROUND_HALF_UP)
    return number(shown, max(-shown.normalize().as_tuple().exponent, 0))


@register.filter
def sfr_entered(value):
    """An SFR as it stands in a table: two decimals, the third where one was entered (FED-12: 2.105 % was shown as 2.11 %, and
    the ration is worked out from 2.105)."""
    return percent(value, 2 if value in (None, '') or value == round(value, 2) else 3)


@register.filter
def feed_kg(value):
    """12.5 kg"""
    if value in (None, ''):
        return DASH
    # Translators: an amount of feed in kilograms, e.g. 12.5 kg.
    return _('%(value)s kg') % {'value': amount(value)}


@register.filter
def fcr(value):
    """A feed conversion ratio: 0.86"""
    return DASH if value in (None, '') else number(value, 2)


@register.filter
def fed_on(day, today):
    """Today, Yesterday, or the date."""
    if day in (None, ''):
        return DASH
    if day == today:
        return _('Today')
    if day == today - timedelta(days=1):
        return _('Yesterday')
    return formats.date_format(day, 'DATE_FORMAT')


@register.filter
def celsius(value):
    """13.2 °C"""
    if value in (None, ''):
        return DASH
    # Translators: a water temperature, e.g. 13.2 °C.
    return _('%(value)s °C') % {'value': number(value, 1)}


@register.filter
def age(delta):
    """How old a reading is: 45 min, 3 h, 2 d."""
    if delta in (None, ''):
        return DASH
    minutes = int(delta.total_seconds() // 60)
    if minutes < 60:
        return _('%(count)d min') % {'count': minutes}
    if minutes < 48 * 60:
        return _('%(count)d h') % {'count': minutes // 60}
    return _('%(count)d d') % {'count': minutes // (24 * 60)}


@register.filter
def weights(band):
    """A weight band: 50–100 g, or from 500 g (a band of a protocol, stored or as the ration reads it)."""
    return band_range(band.min_weight_g, band.max_weight_g)


@register.filter
def lookup(mapping, key):
    """A value of a dict a page was given, by key: the fish an assignment row feeds now."""
    return mapping.get(key) if mapping else None


@register.filter
def difference(value, decimals=1):
    """A signed difference, to `decimals`: +3.5, −42."""
    if value in (None, ''):
        return DASH
    shown = number(abs(value), int(decimals))
    return shown if not value else ('+' if value > 0 else '−') + shown


def _pips(done, planned, coming):
    """The pips of `done` meals of `planned`: 'done' each, 'next' for the first to come when a next meal is offered
    (`coming`), '' for the others; none when none is planned."""
    done = min(done, planned)
    coming = coming and done < planned
    return ['done'] * done + (['next'] if coming else []) + [''] * (planned - done - (1 if coming else 0))


@register.filter
def meal_pips(share):
    """The day's meals of a batch line as the meal board draws them (docs/design/system, MealBoard): one state per
    planned meal, 'done' for each meal recorded, 'next' for the first one still to come when there is a next meal, ''
    for the others; none when no meals are planned. The counts are the line's own (ShareDay.planned_meals, .meals: the
    meals the records say, a record without them one) and the next meal is the one rule's (ShareDay.next_meal_kg, by the
    kilos left: 8-G4): a day's ration given in fewer records leaves no meal "next", four rounds without meals leave
    all four done while kilos are still due. Nothing is worked out here."""
    return _pips(share.meals, share.planned_meals or 0, share.next_meal_kg is not None)


@dataclass(frozen=True)
class DayMeals:
    """A batch line's meals of the day: the ONE count and the ONE wording of them wherever they are said, the meal board
    in both looks and Operations › Monitoring's card (monitor-design-2 REVIEW-2 R2-L2, the coordinator's decision of
    2026-12-07, amended by REVIEW-3 R3-H1 on 2026-12-11: a count belongs to the fish it counts). `meals`: the meals the
    line's OWN fish were fed that day (ShareDay.fed_meals: every feeding split to its batch, a record that does not
    say counting as one), never capped at the plan, never only those fed while the line had a ration, never another
    batch's (a cage's lumpfish line never says the salmon's meals); `planned_meals`: the meals the line's table plans
    (ShareDay.planned_meals). Said in two clauses, which a card keeps whole where it draws them ("5 meals done",
    "4 planned": REVIEW-3 R3-L1), joined as the language joins them."""
    meals: int
    planned_meals: int
    coming: bool = True       # a next meal is offered (ShareDay.next_meal_kg, the one rule of 8-G4): its pip is rung

    @property
    def pips(self):
        """The board's pips of them (`meal_pips`): the meals fed past the plan fill it, 'next' only when a next meal is
        offered; none when none is planned."""
        return _pips(self.meals, self.planned_meals, self.coming)

    @property
    def done_said(self):
        """'5 meals done'."""
        return ngettext('%(done)s meal done', '%(done)s meals done', self.meals) % {'done': self.meals}

    @property
    def planned_said(self):
        """'4 planned'."""
        return _('%(planned)s planned') % {'planned': self.planned_meals}

    @property
    def words(self):
        """'5 meals done, 4 planned': what the pips say in words, never only their picture ('' when none is planned)."""
        if not self.planned_meals:
            return ''
        return _('%(done)s, %(planned)s') % {'done': self.done_said, 'planned': self.planned_said}

    @property
    def kept(self):
        """The words as a narrow place draws them: each clause kept whole (its spaces no-break spaces), a line breaking
        only between them, never "0 meals done, 4" over "planned" (REVIEW-3 R3-L1)."""
        if not self.planned_meals:
            return ''
        whole = {'done': self.done_said.replace(' ', '\u00a0'), 'planned': self.planned_said.replace(' ', '\u00a0')}
        return _('%(done)s, %(planned)s') % whole


@register.simple_tag
def day_meals(share):
    """The DayMeals of a batch line (`share`, a ShareDay): its own fish's meals of the day against its table's."""
    return DayMeals(share.fed_meals, share.planned_meals or 0, share.next_meal_kg is not None)


@register.filter
def feed_said(feed):
    """A feed as the meal board says it beside the next meal (both looks): its code and its pellet size ("TF-3, 3 mm"),
    the classic template's words and figure (floatformat "-2"). The monitoring card's "Next meal" box says the same
    (REVIEW-3: the design's box names the feed)."""
    if not feed.pellet_size_mm:
        return feed.code
    return '{}, {}'.format(feed.code, _('%(size)s mm') % {'size': floatformat(feed.pellet_size_mm, '-2')})
