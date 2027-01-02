"""Figures that look typed wrong, asked about before a stock operation is written (audit STK-12; the field's list, point 6:
"a zero too many, the wrong tank, yesterday's date"): THE one place that decides what is unusual. Asked, never refused: the
book may be the wrong one. The person's answer is the fingerprint of the very questions they were shown, so a tick never
answers a question that came up after it; what they went on past is kept word for word in the operation's log entry, which is
then critical (services `_log`). A caller with no person at a page (a command, a test) has no answer and is asked nothing.

Asked, in this order:
- a dialog opened on an earlier day and still dated that day: a tablet left open overnight saves yesterday (STK-V7);
- a loss (a mortality, a cull, an escape, fish a recount found missing) above the farm's share of the batch's fish in the unit
  (core.platform.unusual_loss_percent); never one fish, nor exactly all of them: neither is a zero too many (STK-V3);
- deaths that take the unit to critical by the farm's mortality limits, or its day past the day's critical one (farm/stock/
  raised.py, Setup › Reference data › Mortality limits): a count to check, and what is to be done when it is right;
- a sample of more fish than the unit holds (STK-12), and one of fewer than the farm's least (core.platform.least_weighed_fish)
  that is not every fish there: with how far its average may be off by chance (farm/stock/sampled.py);
- a weighing, or a grading's lots together, above what the fish can have grown to: their last measured weight and the feed recorded
  for them since, at the least feed that can give a kilo of growth (core.platform.least_feed_per_growth), and what chance
  adds to an average of the farm's least sample (`_too_grown`);
- a weight further from the estimate of that day than the farm's limit (core.platform.unusual_weight_percent): a weighing,
  the kilos of a harvest or a delivery; dead fish only when heavier, as the dead are often the small ones (STK-V2). A
  grading sorts by size, so its large lot is above the mean: its lots are compared together, one alone when lighter, and a
  heavy one with what the largest so many of the fish can average at the farm's limit (`_too_large`);
- the same fish recorded already: the same kind, day, units, batch (a stocking's species) and numbers (STK-V4), with who
  recorded it and when. A weighing recorded twice changes no figure and is not asked about;
- deaths recorded for that batch, unit and day that are no longer what the page showed (`Answer.shown`, a round's row: farm/
  stock/mortality_round.py): someone else recorded some, or voided one, while the round was walked.

Fish a recount finds above the book have a question of their own, at the same share (services
`_check_count_corrections`)."""
import hashlib
from collections import Counter
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from statistics import NormalDist

from django.utils import formats
from django.utils.translation import gettext as _

from core import audit, platform, sentences
from core.people import recorder
from core.templatetags.dates import site_clock

from ..models import StockOperation
from ..models.stock import AdjustmentReason, MovementKind, OperationKind
from ..templatetags.stock import kilos, number
from . import raised, read, said, sampled

LOSSES = (MovementKind.MORTALITY, MovementKind.CULL)


@dataclass(frozen=True)
class Answer:
    """What a person's dialog says with its save: the questions ticked (`ack`, their fingerprint; '' none), the day it
    was opened on, at the farm, the ids of what was recorded of the day it showed beside the entry (`shown`; None: it shows
    none), and the questions of its whole round the person went on past, kept with each of its records (`passed`)."""
    ack: str = ''
    opened: date | None = None
    shown: frozenset | None = None
    passed: tuple = ()


def left_open(day, opened, today):
    """[the question] of what is still dated the day it was opened on, earlier than `today`; [] of anything else."""
    if opened is None or not day == opened < today:
        return []
    return [lambda: _('This was opened on %(opened)s and is still dated that day; today is %(today)s. Change the '
                      'date if it happened today.') % {'opened': _day(day), 'today': _day(today)}]


def questions(kind, day, entries, answer, today, species=None, by=None, place=None, rise=None):
    """What looks typed wrong of an operation about to be written: a list of `() -> words`, each said in the language of
    whoever reads it. Read before its rows are written: the book and the estimate are those without it. `species`: a
    stocking's, whose batch is not there yet; `by`: who writes it; `place`: the place in the day it keeps, entered again;
    `rise`: what the dead of a whole round are judged by (raised.Asked), read once for its rows."""
    found = left_open(day, answer.opened, today)
    book = {}
    for entry in entries:
        key = _key(entry)
        if entry.batch is not None and entry.count_delta <= 0 and key not in book:
            book[key] = read.share_on(entry.unit.pk, entry.batch.pk, day, place=place).count
    limit = platform.unusual_loss_percent()
    for entry in entries:
        if _is_loss(entry) and 1 < -entry.count_delta < book[_key(entry)] and (
                -entry.count_delta * 100 > book[_key(entry)] * limit):
            found.append(_loss(entry, day, book[_key(entry)], limit))
    for entry in entries:
        if entry.kind == MovementKind.MORTALITY and book[_key(entry)]:
            rise = rise or raised.Asked([entry.unit], day)
            over = rise.question(entry, book[_key(entry)])
            found.append(_critical(entry, over) if over is not None else None)
    for entry in entries:
        if entry.sample_count and entry.sample_count > book.get(_key(entry), 0) > 0:
            found.append(_sample(entry, day, book[_key(entry)]))
        elif entry.sample_count and sampled.too_few(entry.sample_count, book.get(_key(entry), 0)):
            found.append(_few(entry, day, book[_key(entry)]))
    found.extend(_weights(kind, day, entries, book))
    again = _twice(kind, day, entries, species, by)
    found.extend(_again(operation, entries) for operation in again)
    if answer.shown is not None:
        found.extend(_not_as_shown(entry, day, answer.shown, {str(operation.pk) for operation in again})
                     for entry in entries)
    return [question for question in found if question is not None]


def fingerprint(asked):
    """What the tick of these questions carries; '' when nothing is asked."""
    if not asked:
        return ''
    with audit.source_language():
        words = '|'.join(say() for say in asked)
    return hashlib.sha256(words.encode()).hexdigest()[:20]


def _day(day):
    return formats.date_format(day, 'DATE_FORMAT')


def _key(entry):
    return (entry.unit.pk, entry.batch.pk) if entry.batch is not None else None


def _is_loss(entry):
    return entry.count_delta < 0 and (entry.kind in LOSSES or (
        entry.kind == MovementKind.ADJUSTMENT and entry.reason in (AdjustmentReason.ESCAPE,
                                                                   AdjustmentReason.COUNT_CORRECTION)))


def _loss(entry, day, book, limit):
    return lambda: _('%(count)s fish is %(percent)s %% of the %(book)s fish of %(batch)s in %(unit)s on %(date)s (asked '
                     'above %(limit)s %%). Check the number and the unit.') % {
        'count': number(-entry.count_delta), 'percent': number(Decimal(-100 * entry.count_delta) / book),
        'book': number(book), 'batch': entry.batch.code, 'unit': entry.unit.code, 'date': _day(day), 'limit': limit}


def _critical(entry, over):
    return lambda: _('With these, %(unit)s is at a critical number of deaths: %(said)s. Check the number and the unit. If it is '
                     'right: find the cause at once, have a vet or a fish-health biologist look at the fish, and record a rise in '
                     'mortality as a health event, which asks whether Mattilsynet must be told.') % {
        'unit': entry.unit.code, 'said': sentences.again(over.said.made_of)}


def _sample(entry, day, book):
    return lambda: _('A sample of %(count)s fish is more than the %(book)s fish of %(batch)s in %(unit)s on %(date)s. '
                     'Check the number of fish weighed and the unit.') % {
        'count': number(entry.sample_count), 'book': number(book), 'batch': entry.batch.code, 'unit': entry.unit.code,
        'date': _day(day)}


def _few(entry, day, book):
    def say():
        words = {'count': number(entry.sample_count), 'book': number(book), 'batch': entry.batch.code, 'unit': entry.unit.code,
                 'date': _day(day), 'spread': platform.weight_spread_percent(), 'least': platform.least_weighed_fish()}
        off = sampled.off_percent(entry.sample_count, book)
        if off is None:
            return _('Only 1 of the %(book)s fish of %(batch)s in %(unit)s was weighed on %(date)s. One fish does not say what they '
                     'average, and their ration, density and doses of medicine go by it. Weigh at least %(least)s.') % words
        return _('Only %(count)s of the %(book)s fish of %(batch)s in %(unit)s were weighed on %(date)s. Where weights spread by '
                 '%(spread)s %%, the average of so few is up to %(percent)s %% off by chance, and their ration, density and doses of '
                 'medicine go by it. Weigh at least %(least)s.') % {**words, 'percent': number(off)}
    return say


def _entered(entry):
    """The average weight in grams a line's figures say, or None."""
    if entry.avg_weight_g is not None:
        return entry.avg_weight_g
    if entry.measured_weight_kg is not None and entry.count_delta:
        return entry.measured_weight_kg * 1000 / -entry.count_delta
    return None


def _weights(kind, day, entries, book):
    from ..feeding import read as feeding_read          # the feeding's walk reads the stock's fold
    weighed = [entry for entry in entries if entry.batch is not None and _entered(entry) is not None]
    if kind == OperationKind.INPUT or not weighed:
        return []
    limit = platform.unusual_weight_percent()
    pairs = sorted({(entry.unit.pk, day) for entry in weighed}, key=str)
    days = feeding_read.estimated([unit_id for unit_id, _date in pairs], pairs).days
    found = []
    for entry in weighed:
        unit_day = days.get((entry.unit.pk, day))
        share = next((share for share in (unit_day.shares if unit_day else []) if share.batch_id == entry.batch.pk), None)
        expected = share.start_g if share is not None else None
        if not expected:
            continue
        if kind == OperationKind.GRADING and entry is weighed[0]:       # one batch out of one unit: one estimate
            together = _together(weighed, book[_key(entry)])
            percent = 100 * (together - expected) / expected
            if abs(percent) > limit:
                found.append(_weight(entry, day, together, expected, percent, limit, graded=True))
            else:
                found.extend(_too_large(weighed, day, book[_key(entry)], max(together, expected), expected, limit)
                             or [_too_grown(entry, day, together, share)])
        percent = 100 * (_entered(entry) - expected) / expected
        if kind == OperationKind.WEIGHING and percent <= limit:         # further from the estimate it is asked about as that
            found.append(_too_grown(entry, day, _entered(entry), share))
        if (percent > limit and kind != OperationKind.GRADING) or (percent < -limit and entry.kind not in LOSSES):
            found.append(_weight(entry, day, _entered(entry), expected, percent, limit))
    return found


def _too_grown(entry, day, grams, share):
    """The question of an average no feed can have given these fish, or None. Growth is made of feed: their biomass at their last
    measured weight and the feed recorded for them since (projection.ShareDay.eaten_kg, that day's too), a kilo of growth for
    every so many kilos of it (the farm's setting, 0.5: the lowest feed conversion a feeding table here takes). What chance adds
    to an average of the farm's least sample is let through, so that a true weighing soon after another is not asked about."""
    if not share.measured_g or not share.fish:
        return None
    least, feed = platform.least_weighed_fish(), platform.least_feed_per_growth()
    chance = Decimal(sampled.off_percent(least, max(share.fish, least + 1)))
    most = (share.measured_g + share.eaten_kg / feed * 1000 / share.fish) * (1 + chance / 100)
    if grams <= most:
        return None

    def say():
        from ..feeding.read import anchor_of
        return _('%(batch)s in %(unit)s averaged %(from)s g (%(anchor)s). With the %(fed)s recorded as fed to them since, they can '
                 'average %(most)s g at most on %(date)s, and %(grams)s g was entered. Check the weight, the number of fish '
                 'weighed and the unit, and that every feeding is recorded.') % {
            'batch': entry.batch.code, 'unit': entry.unit.code, 'from': number(share.measured_g, 1),
            'anchor': anchor_of([share]) or _('as last measured'), 'fed': kilos(share.eaten_kg), 'most': number(most, 1),
            'date': _day(day), 'grams': number(grams, 1)}
    return say


def _together(lots, book):
    """The average weight in grams of a grading's lots together, the fish that stay among them."""
    stay = book + sum(lot.count_delta for lot in lots)
    fish = [(-lot.count_delta or stay, _entered(lot)) for lot in lots]
    return sum(count * grams for count, grams in fish) / sum(count for count, _grams in fish)


def _too_large(lots, day, book, mean, expected, limit):
    """The small lots of a grading heavier than the largest so many of the unit's fish can be: a small lot typed ten times
    too heavy hardly moves the average of them all, a large one takes it over the limit. Small: nine times its share, what
    a zero too many adds to the average, is within the limit. The mean of the largest share p of fish whose weights are normally spread
    lies i spreads above the mean of all, i = φ(z)/p (the selection intensity: Falconer & Mackay, Introduction to
    Quantitative Genetics, 4th ed. 1996, ch. 11). The spread is the farm's limit, wider than the 20 to 30 % farmed fish of
    one batch have; under the limit itself nothing is asked. `mean`: the heavier of the estimate and what the lots average
    together; a batch put together of size classes is measured from its heaviest one (farm/stock/sizes.py)."""
    def most(mean, lot):
        share, normal = -lot.count_delta / book, NormalDist()
        return mean * (1 + Decimal(limit * max(1, normal.pdf(normal.inv_cdf(1 - share)) / share)) / 100)
    heavy = [lot for lot in lots if 0 < 900 * -lot.count_delta <= limit * book and _entered(lot) > most(mean, lot)]
    if heavy:
        stock = read.stock_on([heavy[0].unit], day).get(heavy[0].unit.pk)
        share = next((each for each in stock.shares if each.batch.pk == heavy[0].batch.pk), None) if stock else None
        if share is not None and len(share.lots) > 1:
            mean = max(mean, max(lot.avg_g for lot in share.lots) * expected / share.avg_weight_g)
    return [_too_large_said(lot, mean, most(mean, lot), book, limit) for lot in heavy if _entered(lot) > most(mean, lot)]


def _too_large_said(lot, mean, most, book, limit):
    return lambda: _('A lot of %(count)s fish of %(batch)s was entered at %(grams)s g. The largest %(count)s of %(book)s fish '
                     'that average %(mean)s g would average %(most)s g at most, where weights spread by %(limit)s %%. Check '
                     'the weight and the number of fish of that lot.') % {
        'count': number(-lot.count_delta), 'batch': lot.batch.code, 'grams': number(_entered(lot), 1),
        'book': number(book), 'mean': number(mean, 1), 'most': number(most, 1), 'limit': limit}


def _weight(entry, day, grams, expected, percent, limit, graded=False):
    def say():
        if graded:
            text = (_('The graded fish and those that stay average %(grams)s g together, %(percent)s %% above the '
                      '%(expected)s g estimated for %(batch)s in %(unit)s on %(date)s (asked above %(limit)s %%). Check the '
                      'weights and the numbers of fish.') if percent > 0 else
                    _('The graded fish and those that stay average %(grams)s g together, %(percent)s %% below the '
                      '%(expected)s g estimated for %(batch)s in %(unit)s on %(date)s (asked above %(limit)s %%). Check the '
                      'weights and the numbers of fish.'))
        else:
            text = (_('An average of %(grams)s g is %(percent)s %% above the %(expected)s g estimated for %(batch)s in '
                      '%(unit)s on %(date)s (asked above %(limit)s %%). Check the weight, the number of fish and the unit.')
                    if percent > 0 else
                    _('An average of %(grams)s g is %(percent)s %% below the %(expected)s g estimated for %(batch)s in '
                      '%(unit)s on %(date)s (asked above %(limit)s %%). Check the weight, the number of fish and the unit.'))
        return text % {'grams': number(grams, 1), 'percent': number(abs(percent)),
                       'expected': number(expected, 1), 'batch': entry.batch.code, 'unit': entry.unit.code,
                       'date': _day(day), 'limit': limit}
    return say


def _fish(lines, species):
    """The fish of an operation's lines as compared: {(kind, unit, batch or a stocking's species, fish): how often}; an
    escape is not a recount of as many fish."""
    return Counter((line.kind, line.reason if line.kind == MovementKind.ADJUSTMENT else '', line.unit.pk,
                    species.pk if species is not None else line.batch.pk, line.count_delta)
                   for line in lines if line.reason != AdjustmentReason.UNACCOUNTED_LOSS)


def _reasons(lines):
    return sorted(line.reason for line in lines if line.count_delta < 0)


def _twice(kind, day, entries, species, by):
    """The live operations that recorded the very same fish of that day. Not the same: as many fish the same person records
    for another reason, who sorts the day's dead by their cause; someone else's of another cause may be the same fish."""
    if all(entry.kind == MovementKind.WEIGHING for entry in entries):
        return []
    recorded = (StockOperation.objects.filter(kind=kind, date=day, movements__unit__in={entry.unit.pk for entry in entries})
                .distinct().select_related('created_by').prefetch_related('movements__unit', 'movements__batch')
                .order_by('created_at'))
    found = []
    for operation in recorded:
        lines = list(operation.movements.all())
        if species is not None and {line.batch.species_id for line in lines} != {species.pk}:
            continue
        if by is not None and operation.created_by_id == by.pk and _reasons(lines) != _reasons(entries):
            continue
        if _fish(lines, species) == _fish(entries, species):
            found.append(operation)
    return found


def _not_as_shown(entry, day, shown, asked):
    """The question of a row whose deaths of the day, as the person may read them, are not those the page showed; None when
    they are, or when all that came since is asked about already (`asked`: ids of the very same fish, `_twice`)."""
    lines = read.deaths_on([entry.unit.pk], day).get((entry.unit.pk, entry.batch.pk), [])
    now = {str(line.operation_id) for line in lines}
    if now - asked <= shown <= now:
        return None
    site = entry.unit.production_department.site
    return lambda: _('What is recorded as dead of %(batch)s in %(unit)s on %(date)s is no longer what this page showed you. '
                     'Recorded now: %(now)s. Enter only fish that are not among them.') % {
        'batch': entry.batch.code, 'unit': entry.unit.code, 'date': _day(day),
        'now': '; '.join(said.death_said(line, day, site) for line in lines) or _('nothing')}


def _again(operation, entries):
    units = ', '.join(dict.fromkeys(entry.unit.code for entry in entries))
    fish = max(sum(entry.count_delta for entry in entries if entry.count_delta > 0),
               -sum(entry.count_delta for entry in entries if entry.count_delta < 0))
    site = entries[0].unit.production_department.site
    if not fish:                                                     # a suspected escape nobody has counted
        return lambda: _('A suspected escape from %(units)s on %(date)s is recorded already, by %(name)s %(moment)s. If it is the '
                         'same one, do not save this.') % {
            'units': units, 'date': _day(operation.date), 'name': recorder(operation.created_by),
            'moment': formats.date_format(site_clock(operation.created_at, site), 'DATETIME_FORMAT')}
    return lambda: _('The same is recorded already: %(operation)s of %(date)s, %(count)s fish, %(units)s, by %(name)s '
                     '%(moment)s. If these are the same fish, do not save this.') % {
        'operation': operation.kind_label(), 'date': _day(operation.date), 'count': number(fish), 'units': units,
        'name': recorder(operation.created_by),
        'moment': formats.date_format(site_clock(operation.created_at, site), 'DATETIME_FORMAT')}
