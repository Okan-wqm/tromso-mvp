"""A feeding table's values over the fish's weight, drawn (owner decision 14 of 2026-11-26: "the interpolation is visible
in the protocol, as a curve or a table, with the entered band values marked as the anchor points"). The table of them
is farm/resources/feeding_protocol.py `used_props`; these are its curves, from the same rows (ration.Table.used: the
functions the ration and the growth read), so a curve can never show another value than the table.

Three charts over the weight (core/chartprops.py, an arcsinh weight axis: a fry and a grown fish both legible): the
expected FCR, the uneaten share and the SFR at each temperature column, each a line through the values used (a step at
each band's edge where the protocol reads that quantity with a step, straight between the anchors where it reads it
smooth) and the values entered for each band as points at its anchor weight."""
from django.utils.translation import gettext as _

from core import chartprops as C

from .. import words
from ..templatetags.feeding import celsius, fcr
from ..templatetags.stock import percent, weight_decimals
from .ration import STEP, band_range


def _anchor_note(used, text):
    return f'{band_range(used.band.min_weight_g, used.band.max_weight_g)}: {text}'


def _chart(protocol, key, title, rule, rule_words, lines, unit, value_pattern, decimals, axis, write, floor=None):
    """A chart of one quantity: `lines` as (key, label, colour, [(weight, value)], anchors: [(weight, value, Used)])."""
    series, keys, entered = [], [], []
    for line_key, label, colour, points, anchors in lines:
        style = 'line' if colour <= 5 else 'dashed'
        colour = (colour - 1) % 5 + 1
        series.append(C.series(line_key, label, colour, style, points, step=rule == STEP))
        series.append(C.series(f'{line_key}-entered', words.ENTERED_AT_THE_BANDS_ANCHOR, colour, 'points',
                               [(weight, value) for weight, value, _used in anchors],
                               notes=[_anchor_note(used, write(value)) for _weight, value, used in anchors]))
        keys.append(C.key(label, colour, style))
        entered += [_anchor_note(used, write(value)) for _weight, value, used in anchors]
    keys.append(C.key(words.ENTERED_AT_THE_BANDS_ANCHOR, None, 'points'))
    return C.chart(key, title, f'{title} · {protocol.name}', axis=axis, unit=unit, value_pattern=value_pattern,
                   decimals=decimals, series=series, keys=keys, span=12 if key == 'sfr' else 6, floor=floor,
                   said=[(words.BETWEEN_THE_BANDS, rule_words), (words.ENTERED_AT_THE_BANDS_ANCHOR, '; '.join(entered))],
                   caption=_('Over the fish’s weight (a scale that spreads the small weights). Between the bands: %(rule)s.')
                   % {'rule': rule_words}, empty=str(words.NO_BAND_YET_USE_ADD_BAND))


def charts(protocol, table):
    """The props of a stored table's curves (core.chartprops.charts), from `table.used()`; None without a band."""
    if not table.bands:
        return None
    used = table.used()
    weights = [used_at.weight_g for used_at in used]
    axis = C.quantity_axis('g', C.pattern(_('%(value)s g')),
                           weight_decimals(min((each for each in weights if each > 0), default=1)), 'asinh')
    anchors = [each for each in used if each.anchor]

    def line(key, label, colour, value_of):
        return (key, label, colour, [(each.weight_g, value_of(each)) for each in used],
                [(each.weight_g, value_of(each), each) for each in anchors])

    sfr_lines = [line(f'sfr-{index}', words.sfr_at(celsius(temperature)), index + 1,
                      lambda each, index=index: each.sfr[index])
                 for index, temperature in enumerate(table.columns())]
    items = [
        _chart(protocol, 'fcr', words.EXPECTED_FCR, protocol.fcr_between, protocol.get_fcr_between_display(),
               [line('fcr', words.VALUE_USED, 1, lambda each: each.fcr)], 'FCR', '{}', 2, axis, fcr),
        _chart(protocol, 'uneaten', words.UNEATEN_FEED, protocol.uneaten_between, protocol.get_uneaten_between_display(),
               [line('uneaten', words.VALUE_USED, 1, lambda each: each.uneaten_pct)], '%',
               C.pattern(_('%(value)s %%')), 1, axis, lambda value: percent(value, 1), floor=0),
        _chart(protocol, 'sfr', _('SFR'), protocol.sfr_between, protocol.get_sfr_between_display(), sfr_lines,
               '%', C.pattern(_('%(value)s %%')), 3, axis, lambda value: percent(value, 3), floor=0),
    ]
    return C.charts(_('The values used over the fish’s weight, drawn: %(protocol)s') % {'protocol': protocol.name},
                    items, _('Point at a chart to read the values at a weight.'))
