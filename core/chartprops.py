"""The props of a finished chart (frontend/islands/lib/charts.tsx, drawn with ChartFrame and SeriesChart): the server reads,
rounds and words everything, and the browser only places the values on one axis and draws them. A page gives a list of
charts (`charts`) to the `charts` island (the classic look), to the list page (`ListPage`'s `charts`) or to a record's
page (core/formpanels.py `charts`).

A chart's x axis is time (`time_axis`: moments in seconds, ticks on the site's clock) or a quantity (`quantity_axis`: a
fish's weight in grams, read on an arcsinh scale so a fry of 0.2 g and a fish of 5 kg are both legible). Its series are
given sparsely: each `series` names the points it has, as (x, value) pairs, and the chart puts every series' x on one
axis (`chart`), so a series without a value at an x is simply not drawn there; a value None is a break in the line, never
bridged. Every series has its style, so a value worked out is never drawn like one measured:
    line     the plan or a value the table gives (the part ahead of `ahead` is drawn dashed)
    dashed   a line worked out again from another start (the plan from each measured point)
    thin     the same, a thin line
    dotted   a line in its colour's third look (a batch plan's 11th to 15th unit, after the plain and the dashed)
    points   values measured (a weighing)
    hollow   points worked out from what was measured (the biomass of a weighing)
`notes`, one per point, are the words shown when the pointer is on that point (how a weight was measured). A chart's
`band` tints between two of its series (the uneaten feed between the feed given and the feed eaten), `guides` are
labelled lines across it (a target), `markers` labelled moments (today, the day a target is reached, a change of the
temperature's source), `spans` labelled stretches (the fasting days), and `said` the chart in words for whoever cannot
see it. `keys` say what each colour and style is; `caption` where the values come from; `empty` what is said when the
chart has nothing to draw."""
from datetime import datetime, time

from django.utils.translation import get_language

STYLES = {'line', 'dashed', 'dotted', 'thin', 'points', 'hollow'}
COLOURS = {1, 2, 3, 4, 5}
SPANS = {12, 6}


def moment(day, zone):
    """The start of a day on a clock (a site's), in seconds since 1970: where a day's value stands on a time axis."""
    return int(datetime.combine(day, time.min, tzinfo=zone).timestamp())


def time_axis(zone, daily=False):
    """A time axis on the clock `zone` (a ZoneInfo): dd.mm at a midnight, HH:MM otherwise; `daily`: the times are whole
    days (a plan's), so it ticks whole days only."""
    return {'kind': 'time', 'zone': zone.key, 'daily': bool(daily)}


def quantity_axis(unit, pattern, decimals, scale='linear'):
    """An axis of a quantity: its unit on the axis, its value as the page writes it (`pattern`, '{}' the figure), the
    decimals, and its scale (`linear`, or `asinh`: logarithmic away from zero, linear near it)."""
    if scale not in ('linear', 'asinh'):
        raise ValueError(f'no scale {scale!r}')
    return {'kind': 'quantity', 'unit': str(unit), 'pattern': str(pattern), 'decimals': int(decimals), 'scale': scale}


def pattern(words, value='{}'):
    """A figure's pattern from the msgid that writes it ('%(value)s g' as the language says it): '{} g', '%{}'."""
    return str(words) % {'value': value}


def _number(value):
    return None if value is None else float(value)


def series(key, label, colour, style, points, notes=None, step=False):
    """A series: its key, its label (the keys and the readout say it), its colour 1–5, its style (STYLES), its points as
    (x, value) pairs (value None: a break), `notes` the words of each point (or None), `step` a value held up to the next
    point (a table read with a step at each band's edge)."""
    if style not in STYLES:
        raise ValueError(f'no series style {style!r}')
    if colour not in COLOURS:
        raise ValueError(f'no series colour {colour!r}')
    points = [(x if isinstance(x, int) else float(x), value) for x, value in points]
    if notes is not None and len(notes) != len(points):
        raise ValueError('one note per point')
    return {'key': str(key), 'label': str(label), 'colour': colour, 'style': style, 'step': bool(step),
            'points': [(x, _number(value)) for x, value in points],
            'notes': None if notes is None else [None if note in (None, '') else str(note) for note in notes]}


def key(label, colour, style='line'):
    """A key under the chart: a colour (None: the ink, for a key of every colour) and a style."""
    if style not in STYLES | {'band'}:
        raise ValueError(f'no key style {style!r}')
    return {'label': str(label), 'colour': colour, 'style': style}


def chart(key, title, label, *, axis, unit, value_pattern, decimals, series, keys=(), said=(), caption='', empty,
          span=12, band=None, guides=(), markers=(), spans=(), ahead=None, x_range=None, floor=None):
    """A finished chart. Its x axis (`axis`, `time_axis` or `quantity_axis`), its values' unit, pattern and decimals,
    its `series` (`series`) put on one axis here: `times` (every x of every series, in order) and each series' `at` (the
    indexes of its points) and `values`. `band`: (lower series key, upper series key, colour, label) tinted between;
    `guides`: (value, label); `markers`: (x, label, listed: for the pointer only, said elsewhere); `spans`: (from, to,
    label); `ahead`: the x from which a line is the plan ahead (drawn dashed); `x_range`: the x axis's ends (charts on one
    time axis line up); `floor`: the lowest the value axis goes (0 for a share or an amount). `label` is the drawing's
    accessible name, `said` the drawing in words."""
    if span not in SPANS:
        raise ValueError(f'no chart span {span!r}')
    xs = sorted({x for each in series for x, _value in each['points']})
    index = {x: at for at, x in enumerate(xs)}
    drawn = [{**{name: value for name, value in each.items() if name != 'points'},
              'at': [index[x] for x, _value in each['points']], 'values': [value for _x, value in each['points']]}
             for each in series]
    keys_of = {each['key'] for each in series}
    if band is not None and not {band[0], band[1]} <= keys_of:
        raise ValueError(f'a band between series the chart does not have: {band[:2]!r}')
    return {
        'key': str(key), 'title': str(title), 'label': str(label), 'span': span, 'axis': axis, 'unit': str(unit),
        'pattern': str(value_pattern), 'decimals': int(decimals), 'times': xs, 'series': drawn,
        'band': None if band is None else {'low': band[0], 'high': band[1], 'colour': band[2], 'label': str(band[3])},
        'guides': [{'value': float(value), 'label': str(text)} for value, text in guides],
        'markers': [{'at': at, 'label': str(text), 'listed': bool(listed)} for at, text, listed in markers],
        'spans': [{'from': start, 'to': end, 'label': str(text)} for start, end, text in spans],
        'ahead': ahead, 'range': list(x_range) if x_range is not None else None,
        'floor': None if floor is None else float(floor),
        'keys': list(keys), 'said': [[str(term), str(text)] for term, text in said if text],
        'caption': str(caption), 'empty': str(empty),
    }


def drawn(chart_props):
    """Whether a chart has a value to draw (else it says its `empty` in words)."""
    return any(value is not None for each in chart_props['series'] for value in each['values'])


def charts(label, items, readout):
    """The props of a page's charts: their accessible group name, the charts, the language of the request (the figures
    are written as it writes them) and the words of the readout under a chart ('Point at a chart to read a day')."""
    return {'label': str(label), 'charts': list(items), 'locale': get_language() or 'en', 'readout': str(readout)}
