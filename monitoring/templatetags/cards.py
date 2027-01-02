"""What the card's templates ask of monitoring/cards/render.py and monitoring/read.py: a water value as a card says it
(`face`), what a value or bar widget is bound to (`bound`), a fitted card's value tile (`tile`), the bar of a value
against its limits (`bar`), the pH window (`ph_window`), a reason in short (`brief`) and the band's clock (`clock`). No figure is worked
out here."""
from django import template
from django.utils.formats import date_format
from django.utils.html import format_html

from farm.handling.withdrawal import harvest_from

from farm.water import parameters

from ..cards import render

register = template.Library()


@register.filter
def face(reading, now):
    return render.face(reading, now)


@register.filter
def clock(moment):
    """The time a screen's cards were computed, as the band's figure. The sentence around it is the translator's
    ("computed at %(time)s": the time comes first in Turkish), so the element is built here and its text escaped
    (`format_html`); a template never switches escaping off (core.tests_escaping). The band's template styles it."""
    return format_html('<b>{}</b>', date_format(moment, 'TIME_FORMAT'))


@register.simple_tag
def bound(card, view):
    """The face of what a value or bar widget shows: a water parameter at its point (the middle by default), or a value
    the unit's chart works out."""
    return render.bound(card, view)


@register.simple_tag
def tile(card, view):
    """A fitted card's value tile (render.Tile)."""
    return render.tile(card, view)


@register.simple_tag
def ph_window(card, view=None):
    """The pH window of a card (render.PhWindow), its words placed for the width its widget has."""
    return render.ph_window(card, view)


@register.simple_tag
def withdrawal_end(card):
    """When the card's fish may be harvested, beside the word on a fitted card (owner decision 16, 2026-11-16), in the
    product's one wording (farm.handling.withdrawal.harvest_from) with the day as day.month, a card's line having no
    room for a year: "harvest from 23.11", "harvest from about 23.11" when projected, "end unknown" when the day of
    one of its batches is not known. The day is the latest of its withdrawal blocks': every batch is free then."""
    blocks = list(card.withdrawal)
    if not blocks or any(block.until is None for block in blocks):
        return harvest_from(None)
    last = max(blocks, key=lambda block: block.until)
    return harvest_from(last.until, getattr(last, 'approximate', False), shown=lambda day: f'{day:%d.%m}')


@register.simple_tag
def opener(openers, card):
    """How the band's chip of a card opens its unit ({page, open, into}: monitoring/views.py _openers), or None when
    the screen's cards are not the kind that open a pane."""
    return (openers or {}).get(card.unit.pk)


@register.simple_tag
def water_rows(card, view=None):
    """Every value of the card's middle point as rows, in one or two columns (render.water_rows)."""
    return render.water_rows(card, view)


@register.simple_tag
def fold_reasons(state, fill=True, card=None):
    """What a fitted card folds of its reasons: a full-height card's (`fill`, as wide as its template's measure) or a
    Small card's (render.fold)."""
    return render.fold(state, 'big' if fill else 'small', card)


@register.simple_tag
def more_words():
    """("{n} more alert", "{n} more alerts") in the page's language: the words the page's guard says when it folds a
    card's reasons again where its place holds fewer or more lines than the server counted (frontend/cardfit.ts)."""
    from django.utils.translation import ngettext
    return tuple(ngettext('%(count)s more alert', '%(count)s more alerts', count) % {'count': '{n}'} for count in (1, 2))


@register.simple_tag
def tiled(card, view, columns):
    """How many of the design's tiles to a line a full-height card's water stands in, 0 for rows (render.tiled)."""
    return render.tiled(card, view, columns)


@register.simple_tag
def shown_widgets(card, next_look):
    """The widgets a fitted card draws in this look (render.shown)."""
    return render.shown(card, next_look)


@register.simple_tag
def big_parts(card):
    """The design's Big card's parts in its order (render.big_parts): the new look on the desk."""
    return render.big_parts(card)


@register.simple_tag
def other_points(card):
    """The unit's other sampling points with their oxygen, temperature and pH (render.other_points)."""
    return render.other_points(card)


@register.simple_tag
def chart(card):
    """The card's Deffeyes chart as a picture of its own size, with its words (render.DrawnChart)."""
    return render.chart(card)


@register.simple_tag
def flow_moves(card):
    """What a card that flows draws in the design's order (render.flow_moves)."""
    return render.flow_moves(card)


@register.simple_tag
def meal_line(card):
    """The one production batch line whose day's meals the "Next meal" box of a card that flows draws as the design's
    pips (the new look): None where the unit has not exactly one production batch, or where that batch has no ration
    (its line says why), fasts (a meal of nothing), or is cleaner fish: no pip is ringed for a meal that is not due."""
    lines = [line for line in card.lines if not getattr(line['share'].end, 'cleaner_fish', False)]
    if len(lines) != 1:
        return None
    line = lines[0]
    if line['why'] or not line['share'].planned_meals or not line['share'].meal_kg:
        return None
    return line


# What makes a sampling point's head worse than its water's own judgement of it, from the values the card shows: an old
# value, one with no figure, one not measured (no recent data); a value of a parameter that takes a limit and has none
# for these fish (no limit). A parameter that never takes a limit (NH₄-N, a worked-out figure shown for reading) never
# counts (REVIEW-2 R2-M1).
POINT_KEYS = {'critical': 'critical', 'warning': 'warning', 'unevaluated': 'warning', 'stale': 'blind',
              'not_measured': 'blind', 'no_limit': 'unjudged', 'partly': 'unjudged', 'ok': 'ok'}


@register.simple_tag
def meal_feeds(card):
    """[the feed of the day's meals, as the meal board says it beside the next meal ("TF-3, 3 mm")] of a card's batch
    lines that are fed by a table today (a ration: never a line that says why it has none), each once, in their order:
    what the design's "Next meal" box names before the day's figures (REVIEW-3). It names the feed only: the meal's
    figures, and a stand-in temperature's warning beside them, are the box's own."""
    from farm.templatetags.feeding import feed_said
    found = []
    for line in card.lines:
        basis = line['share'].end
        band = getattr(basis, 'band', None)
        if not line['why'] and getattr(basis, 'has_ration', False) and band is not None:
            said = feed_said(band.feed)
            if said not in found:
                found.append(said)
    return found


@register.simple_tag
def point_state(card, water, view):
    """(key, word) of a sampling point's water, as the head of a point says it on the design's Detailed card (the new
    look). ONE rule, the water's own (REVIEW-2 R2-H1): never better than the water's judgement of the point, the one
    that makes the card's state, the point standing for a stocked unit judged as the card's water is
    (read.water_rungs: its alerts, old ones too, the oxygen of a unit with fish with no fresh value, a value that
    cannot be evaluated, a missing or old key value, a timestamp in the future, live sensors not read, a value with no
    limit), any other point by its own status (farm.water.read.PointWater.status, `unevaluated` a warning). The values
    the card shows of the point may only make it worse (POINT_KEYS). In the card's order: critical, warning, no recent
    data, no limit, OK. None where the point has no value."""
    from .. import read
    from ..cards.catalogue import KEY_WATER
    from farm.water.parameters import LIMITED
    if not water.readings:
        return None
    if card.stock is not None and water is card.middle_water:
        worst = read.water_rungs(water, card.now).key
    else:
        worst = POINT_KEYS.get(str(water.status), read.BLIND)
        if water.unevaluated and read.RANK[read.WARNING] < read.RANK[worst]:
            worst = read.WARNING
    shown = list(water.readings.values()) if view.opts.get('parameters') == 'all' else [
        water.readings.get(code) for code in KEY_WATER]
    for reading in shown:
        if reading is None or reading.value is None or not reading.fresh(card.now):
            key = read.BLIND
        elif reading.code in LIMITED and reading.uncovered:
            key = read.UNJUDGED
        else:
            continue
        if read.RANK[key] < read.RANK[worst]:
            worst = key
    return worst, dict(read.STATES)[worst]


@register.filter
def atom(value):
    """A figure's words kept on one line, its spaces no-break spaces ("1 d", "22.11 07:42", "0.5 kg/m³"): a line breaks
    only between atoms, at their " · ". The design's Big card's (REVIEW-2 R2-L1: "07:42 · 1 / d" at 1920 px); the text
    says the same."""
    return str(value).replace(' ', chr(0xA0))                 # (a no-break space)


@register.filter
def bar(face):
    return render.bar(face)


@register.filter
def brief(reason):
    """A reason of a card's state in short (monitoring/read.py Brief): a value against the bound it is past, or its own
    words."""
    from .. import read
    return read.brief_of(reason)


@register.simple_tag
def key_water():
    """[(code, short label)] of the key water values (the catalogue's), for the key-values table."""
    from ..cards.catalogue import KEY_WATER
    return [(code, parameters.get(code).short) for code in KEY_WATER]


@register.simple_tag
def card_states():
    """[(key, word)] of the states a card can be in, worst first (monitoring/read.py STATES): the one place the words are
    spelled, for the announcer's words and the designer's "show as"."""
    from .. import read
    return read.STATES
