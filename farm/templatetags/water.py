"""How water values read on the pages, in the person's language: each at its parameter's precision with
the language's decimal sign, a limit row as a short sentence, and how old a value is."""
from decimal import ROUND_CEILING, ROUND_DOWN, ROUND_FLOOR, ROUND_HALF_UP, Decimal

from django import template
from django.utils import timezone
from django.utils.timesince import timesince
from django.utils.translation import gettext as _

from core import text

from ..models.site import zone_of
from ..models.water_point import site_of
from ..water import messages, parameters, read as water_read
from ..water.evaluate import ANY_WATER, Status
from .stock import DASH, number

register = template.Library()


@register.filter
def water_value(value, code):
    """A value of a parameter, at its precision: 7.45, 12.0, 0.0123."""
    if value in (None, ''):
        return DASH
    return number(value, parameters.get(code).decimals)


# How many decimals more than its parameter keeps a worked-out value may be said with, to read on the side of a bound it
# is on (`value_past`).
EXTRA_DECIMALS = 3


def _proof(reading, limit, below):
    """(the value, its decimals) that read past `limit` for a worked-out value that is past it but whose shown value
    would not, else None: the exact value with the fewest extra decimals that read past, at most `EXTRA_DECIMALS` and,
    past them, cut toward the side it is on, so it is never rounded onto the bound."""
    exact = reading.exact
    if exact is None or not _past(exact, limit, below) or _past(reading.value, limit, below):
        return None
    decimals = parameters.get(reading.code).decimals
    for places in range(decimals + 1, decimals + EXTRA_DECIMALS + 1):
        rounded = exact.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
        if _past(rounded, limit, below):
            return rounded, places
    return exact.quantize(Decimal(1).scaleb(-places), rounding=ROUND_FLOOR if below else ROUND_CEILING), places


def _past(value, limit, below):
    return value < limit if below else value > limit


def value_past(reading, limit, below):
    """The reading's value as a sentence says it beside `limit`, the bound its judgement named (evaluate.crossed: `below`
    is whether it was past it from under). A worked-out value is judged unrounded (`Reading.exact`, the audit of
    2026-11-19, F3) and shown at its parameter's decimals, so a true 59.988221 % past a limit of 60.0 is shown 60.0 and a
    sentence that set it beside the bound read "60.0 < critical limit 60.0". Where the shown value reads past the bound,
    it is said as `water_value` says it; where it reads on it (rounded onto it), the exact value with the fewest extra
    decimals that read past ("59.99 < 60.0", `_proof`). Display only: nothing here judges, and a value the bound does
    not name, or one judged as entered (`exact` None: it has no more decimals than are shown), is said as it always
    was."""
    proof = _proof(reading, limit, below)
    return water_value(reading.value, reading.code) if proof is None else number(*proof)


def proof_of(reading):
    """(the value, its decimals) a worked-out reading is said with wherever its figure stands alone (a cell, a tile, an
    alarm's summary), or None where its plain figure stands: when its own value was judged past a bound (the nearest of
    them, read.past_bound) and rounds onto it, the decimals that read past it (owner decision of 2026-11-22: a value
    judged past a bound shows the decimals that prove it everywhere it is shown). Measured values are judged as entered:
    always None."""
    if reading is None or reading.value is None or reading.exact is None:
        return None
    found = water_read.past_bound(reading)
    return None if found is None else _proof(reading, found[1], found[0].endswith('low'))


def figure_past(reading):
    """The text of `proof_of` (the figure of a reading rounded onto the bound it is past), else None."""
    proof = proof_of(reading)
    return None if proof is None else number(*proof)


def figure_of(reading, decimals=None):
    """The number a reading's figure on its own says, for a sentence that writes it in its reader's language
    (core.sentences.say): `proof_of`'s where there is one, else its value (cut to `decimals`, when they are given, as
    Django's number_format cuts it)."""
    proof = proof_of(reading)
    if proof is not None:
        return proof[0]
    return reading.value if decimals is None else reading.value.quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_DOWN)


@register.filter
def reading_figure(reading):
    """A reading's value as a figure on its own says it: at its parameter's decimals (`water_value`), and where it is
    judged past a bound the shown value would read as on, with the decimals that read past it (`figure_past`)."""
    if reading is None:
        return DASH
    return figure_past(reading) or water_value(reading.value, reading.code)


@register.filter
def bound(row, name):
    """One bound of a limit row, at its parameter's precision; a dash when open."""
    return water_value(getattr(row, name), row.parameter)


def limit_text(row):
    """A limit row as the forms and the drawer say it: "Atlantic salmon (sea water): critical below 60,
    warning below 80, warning above 110"."""
    def show(value):
        return number(value, row.measure.decimals)

    parts = []
    if row.critical_low is not None:
        parts.append(_('critical below %(value)s') % {'value': show(row.critical_low)})
    if row.warning_low is not None:
        parts.append(_('warning below %(value)s') % {'value': show(row.warning_low)})
    if row.warning_high is not None:
        parts.append(_('warning above %(value)s') % {'value': show(row.warning_high)})
    if row.critical_high is not None:
        parts.append(_('critical above %(value)s') % {'value': show(row.critical_high)})
    who = row.species.shown_name
    which = [text.lower(each) for each in (row.stage_said, row.get_water_type_display() if row.water_type != ANY_WATER else '') if each]
    if which:
        who = f'{who} ({", ".join(which)})'
    return f'{who}: {", ".join(parts)}'


register.filter('limit_text', limit_text)


@register.filter
def age(moment, now=None):
    """How long ago, the largest unit only: "3 hours", "2 days". `now`: the moment the rest of what is said was read at."""
    if not moment:
        return DASH
    return timesince(moment, now or timezone.now(), depth=1)


@register.filter
def sample_clock(sample):
    """When a sample was taken, on the clock of its site, as a naive time the date filter shows as it is."""
    return timezone.make_naive(sample.measured_at, zone_of(site_of(sample.point)))


@register.filter
def status_label(status):
    return Status(status).label


@register.filter
def ionic_strength_unit(equilibria):
    """The unit of a water's ionic strength (messages.ionic_strength_unit): mol/kg H₂O or mol/L."""
    return messages.ionic_strength_unit(equilibria)


@register.filter
def amount(value, decimals):
    """A worked-out value (the calculator's) at `decimals` decimals as the language writes it; a dash when
    there is none."""
    return DASH if value is None else number(value, int(decimals))


@register.filter
def ph_margin(value):
    """How far a pH is from a limit's border on the safe side, with its sign: +0.42, −0.10."""
    return signed_amount(value, 2)


@register.filter
def signed_amount(value, decimals):
    """A change with its sign, at `decimals` decimals as the language writes it: +0.500, −1.25, 0."""
    if value is None:
        return DASH
    rounded = round(value, int(decimals))
    return ('+' if rounded > 0 else '−' if rounded < 0 else '') + number(abs(rounded), int(decimals))


def short_age(moment, now=None):
    """How long ago: the seconds of a live value under a minute ("12 s"), else as `age` says it ("3 hours")."""
    if not moment:
        return DASH
    now = now or timezone.now()
    seconds = int((now - moment).total_seconds())
    if seconds < 60:
        return _('%(count)d s') % {'count': max(seconds, 0)}
    return timesince(moment, now, depth=1)


@register.filter
def source(reading, now=None):
    """Where a value comes from and how old it is, as every page with a latest value shows it (owner rule A1), for
    farm/_water_source.html: {'origin': 'unit sensor #12', 'age': '12 s ago'}, 'system sensor #3' and '40 s ago',
    'manual' and '2 days ago'; `now`: the moment the age is counted to (a past moment's Deffeyes), else now."""
    if not reading:
        return None
    # Translators: how old a value is, e.g. "12 s ago", "2 days ago".
    return {'origin': water_read.origin_text(reading), 'age': _('%(age)s ago') % {'age': short_age(reading.at, now or None)}}


class Decided:
    """The fresh value that decided a reading's status where it is not the value the reading shows (the worst fresh
    value decides the status: owner's P2, farm.water.read.worst_fresh): its figure, where it came from in ONE word
    (sample, sensor, calc.), its point where that is not the reading's own, the status it decided, and the shown
    value's OWN status (the judgement worst_fresh found on it before the deciding value overwrote it, `own_judged`:
    through the oxygen's other unit and "cannot be evaluated" too), so the shown figure never wears a colour that is
    not its own. What a monitoring card's tile (the owner's decision of 2026-11-29, TT-01: "worst 5.00 · sample") and the
    unit's drawer (REVIEW-FINAL-2 N1) both say: one rule."""

    def __init__(self, figure, source, place, status, own):
        self.figure, self.source, self.place, self.status, self.own = figure, source, place, status, own


def decided(reading):
    """The Decided of a reading whose status another fresh value decided (`Reading.worse`), else None (never where the
    shown value is itself the worst: then there is no `worse`)."""
    worse = getattr(reading, 'worse', None) if reading is not None else None
    if worse is None or worse.value is None:
        return None
    if getattr(worse, 'derived', False):
        said = _('calc.')
    else:
        said = _('sample') if getattr(worse.sample, 'sample', None) is not None else _('sensor')
    place = str(worse.point) if worse.point is not None and worse.point != reading.point else ''
    # (its own judgement as worst_fresh found it before the deciding value overwrote it: one source, through the
    # oxygen's other unit and "cannot be evaluated" too; REVIEW-FINAL-3 F3-4)
    own = getattr(reading, 'own_judged', '') or str(Status.OK)
    return Decided(reading_figure(worse), said, place, str(reading.status), own)


@register.filter(name='decided')
def decided_filter(reading):
    """{% with d=reading|decided %}: the Decided of a reading, or None."""
    return decided(reading)
