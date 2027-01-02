"""How the stock's numbers read on the page, in the person's language: grouped digits, the decimals a
farmer reads them with, the unit after the number, and a dash for a value there is none of. The values
are computed at full precision (farm/stock/read.py); only here are they rounded."""
from decimal import ROUND_HALF_UP, Decimal

from django import template
from django.utils import formats
from django.utils.translation import gettext as _

register = template.Library()
DASH = '–'


def number(value, decimals=0):
    """A quantity as the language writes it, digits grouped, rounded half up to `decimals` (Django's
    number_format cuts the decimals off instead of rounding them)."""
    value = Decimal(value).quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP)
    return formats.number_format(value, decimals, use_l10n=True, force_grouping=True)


_number = number


# A value a template asks for on a unit without fish (stock.count of None) comes as '' or None: a dash.
@register.filter
def fish(value):
    """12,400"""
    return DASH if value in (None, '') else _number(value, 0)


@register.filter
def signed(value):
    """A change in fish: +5,000 or −12."""
    return DASH if value in (None, '') else ('+' if value > 0 else '−') + _number(abs(value), 0)


def weight_decimals(grams):
    """145 g, 62.5 g, 4.25 g, and under a gram as many decimals as it takes (0.075 g; eggs to 0.0001 g)."""
    if grams >= 100:
        return 0
    if grams >= 10:
        return 1
    if grams >= 1:
        return 2
    exponent = Decimal(grams).quantize(Decimal('0.0001')).normalize().as_tuple().exponent
    return max(2, -exponent)


@register.filter
def grams(value):
    """An average weight: 145 g."""
    if value in (None, ''):
        return DASH
    # Translators: an average weight in grams, e.g. 145 g.
    return _('%(value)s g') % {'value': _number(value, weight_decimals(value))}


@register.filter
def kilos(value):
    """A biomass: 1,798 kg, or 4.25 kg under 10 kg."""
    if value in (None, ''):
        return DASH
    # Translators: a weight in kilograms, e.g. 1,798 kg.
    return _('%(value)s kg') % {'value': _number(value, 2 if value < 10 else 0)}


@register.filter
def tonnes(value):
    """A total biomass: 3.2 t from a tonne up, else in kg."""
    if value in (None, ''):
        return DASH
    if value >= 1000:
        # Translators: a weight in tonnes, e.g. 3.2 t.
        return _('%(value)s t') % {'value': _number(value / 1000, 1)}
    return kilos(value)


@register.filter
def density(value):
    """35.9 kg/m³"""
    if value in (None, ''):
        return DASH
    return _('%(value)s kg/m³') % {'value': _number(value, 1)}


@register.filter
def times(value):
    """A ratio, as a species' size limit reads: 2×, 2.5× (no decimals a limit was not given with)."""
    if value in (None, ''):
        return DASH
    value = Decimal(value)
    decimals = 0 if value == value.to_integral_value() else 2 if value * 10 % 1 else 1
    # Translators: a ratio, how many times as much, e.g. 2× (a size limit).
    return _('%(value)s×') % {'value': _number(value, decimals)}


@register.filter
def percent(value, decimals=0):
    """97.4 % in English and Norwegian, %97,4 in Turkish."""
    if value in (None, ''):
        return DASH
    # Translators: a percentage; write the sign where your language puts it (Turkish: %%%(value)s).
    return _('%(value)s %%') % {'value': _number(value, int(decimals))}


@register.filter
def share(value):
    """A limit's percentage with the decimals it was given with, three at most: 0.05 %, 0.025 %, 1 %."""
    if value in (None, ''):
        return DASH
    value = Decimal(value).quantize(Decimal('0.001'), rounding=ROUND_HALF_UP).normalize()
    return percent(value, max(0, -value.as_tuple().exponent))


@register.filter
def bar_width(value):
    """The filled part of a capacity bar, in % (at most 100)."""
    if value in (None, ''):
        return '0'
    return f'{min(Decimal(value), Decimal(100)):.1f}'


@register.filter
def join_codes(batches):
    """B-2026-001 + B-2026-002: the codes of the batches of a unit's fish."""
    return ' + '.join(batch.code for batch in batches)


def measured_unread(share):
    """Whether the day a share's (a unit's, a day's line's) average was measured is not for the person looking
    (farm.stock.read.day_unread): of a unit, the day of any of its batches measured then."""
    from farm.stock.read import day_unread
    return any(day_unread(getattr(each, 'batch_id', None) or each.batch.pk, share.last_weighed)
               for each in (share.counted if hasattr(share, 'shares') else [share]) if each.last_weighed == share.last_weighed)


@register.filter
def last_weighed_said(stock):
    """The day a unit's fish were last weighed: the date, and the fish weighed; what it was when it was a stocking, and that the day is not
    shown, in words (`weighed_said`)."""
    if stock.last_weighed is None or stock.as_stocked or measured_unread(stock):
        return weighed_said(stock)
    return _with_sample(formats.date_format(stock.last_weighed, 'DATE_FORMAT'), stock)


def _with_sample(said, share):
    """`said` and how many fish that weight was weighed on, where it is known (farm.stock.sampled.said)."""
    from farm.stock.sampled import said as sample_said
    sample = sample_said(getattr(share, 'sample', None))
    return f'{said}, {sample}' if sample else said


@register.filter
def since_said(share):
    """Since when a batch is in its unit: "since 23.11.2026"; without the day where it is not for the person looking."""
    if share.since_unread:
        return _('since a day not shown')
    return _('since %(date)s') % {'date': formats.date_format(share.since, 'DATE_FORMAT') if share.since else ''}


@register.filter
def weighed_said(share):
    """When a share's (a unit's, a day's line's) average was measured, in words (7-G3): "weighed 23.11.2026"; "as
    stocked 23.11.2026" for a stocking's mean weight, never said as a farm weighing; "as stocked" when no day is known.
    With the fish weighed, where they are known: "weighed 23.11.2026, only 3 fish weighed, ±62 %" (farm/stock/sampled.py).
    Anything with `last_weighed` and `as_stocked` (stock.read BatchShare and UnitStock, feeding.projection ShareDay)."""
    day = getattr(share, 'last_weighed', None)
    if day is None:
        return _('as stocked')
    if measured_unread(share):
        return _('as stocked, the day not shown') if getattr(share, 'as_stocked', False) else _('weighed, the day not shown')
    words = _('as stocked %(date)s') if getattr(share, 'as_stocked', False) else _('weighed %(date)s')
    return _with_sample(words % {'date': formats.date_format(day, 'DATE_FORMAT')}, share)


@register.filter
def measured_said(share):
    """The share's measured average and when it was measured (`weighed_said`): "50.0 g as stocked 23.11.2026"."""
    weight = grams(share.measured_g)
    day = share.last_weighed
    if day is None:
        return _('%(weight)s as stocked') % {'weight': weight}
    if measured_unread(share):
        return f'{weight} {weighed_said(share)}'
    words = _('%(weight)s as stocked %(date)s') if share.as_stocked else _('%(weight)s weighed %(date)s')
    return _with_sample(words % {'weight': weight, 'date': formats.date_format(day, 'DATE_FORMAT')}, share)
