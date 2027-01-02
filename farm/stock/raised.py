"""Whether the deaths in a unit are raised: THE one judge, from the ledger and the farm's own limits (farm.models.MortalityLimit,
Setup › Reference data › Mortality limits). Asked by the save of a count (unusual.py), Production units and the unit's drawer,
the overviews and the Control centre (`now`), and the alarms (alarms/sources.py). Nothing is kept: a death entered late, corrected
or voided changes the answer wherever it is asked next.

A unit's production fish and the cleaner fish beside them are judged each on their own, by the limit of their kind from the largest
weight they have reached: at the estimate of today where one is known, as their density is, for the book alone stays behind the fish
and a fish above half a kilo is judged twice as hard as one below it. Raised holds while
- a day is over its limit: today, or yesterday, so that what was found yesterday evening still stands in the morning;
- or the last seven days together are over the week's.
Fish put into a unit in which others died over the day's limit that day, or the day before, do not end it (read.Dead.before): what
killed the one may be there for the other.
A share is over a limit when it is more than it, and never for fewer dead fish than the limit's own least number. Where a part of the
seven days is in work the person may not read, today alone is judged (read.Dead.withheld)."""
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from datetime import timedelta
from decimal import Decimal
from functools import cached_property

from django.db.models import Sum
from django.utils.translation import gettext_lazy as _

from core.sentences import many, say

from ..models import MortalityLimit, Tank
from ..models.feeding import FeedTarget
from . import read
from .dates import local_today, shown_date

WARNING, CRITICAL = 'warning', 'critical'
RANK = {'': 0, WARNING: 1, CRITICAL: 2}
DAY, WEEK = 'day', 'week'
HUNDRED = Decimal(100)


@dataclass(frozen=True)
class Raised:
    """What is raised in a unit: how bad, on which day or in the days up to it, and the limit it is over."""
    unit: Tank
    level: str
    span: str               # DAY or WEEK
    day: object             # the day, or the last of the days
    days: int               # of how many days
    dead: int
    fish: int
    limit: Decimal          # the percentage it is over
    target: str = FeedTarget.PRODUCTION
    gone: bool = False      # the fish that stood there before those there now

    @property
    def percent(self):
        return HUNDRED * self.dead / self.fish

    @property
    def critical(self):
        return self.level == CRITICAL

    @property
    def said(self):
        """"600 of the 50,000 fish dead on 01.01.2027, 1.2 % (critical above 0.5 %)": a sentence of parts, for a page and an alarm."""
        what = (_('%(dead)s of the %(fish)s cleaner fish dead on %(day)s') if self.target == FeedTarget.CLEANER_FISH
                else _('%(dead)s of the %(fish)s fish dead on %(day)s')) if self.span == DAY else (
            _('%(dead)s of the %(fish)s cleaner fish dead in %(days)s days') if self.target == FeedTarget.CLEANER_FISH
            else _('%(dead)s of the %(fish)s fish dead in %(days)s days'))
        counted = {'dead': many(self.dead), 'fish': many(self.fish)}
        when = {'day': shown_date(self.day)} if self.span == DAY else {'days': self.days}
        said = say(_('%(what)s, %(percent)s %% (critical above %(limit)s %%)') if self.critical
                   else _('%(what)s, %(percent)s %% (raised above %(limit)s %%)'),
                   what=say(what, **counted, **when), percent=_rounded(self.percent), limit=_rounded(self.limit))
        return say(_('%(said)s; other fish have been put in since'), said=said) if self.gone else said


def _rounded(percent):
    """A share as it is said: two decimals, three under 0.1 %; rounded up, so that what is over a limit never reads as at it."""
    return percent.quantize(Decimal('0.001') if percent < Decimal('0.1') else Decimal('0.01'), rounding='ROUND_UP').normalize() + 0


def limits():
    """{target: [its limits]}."""
    found = {}
    for limit in MortalityLimit.objects.all():
        found.setdefault(limit.target, []).append(limit)
    return found


def unjudged():
    """[FeedTarget] of the kinds of fish in stock for which the farm has no limit on file: no rise in their deaths is raised
    anywhere (the Control centre says so, config/control.py)."""
    there = {FeedTarget.CLEANER_FISH if row['batch__species__cleaner_fish_type'] else FeedTarget.PRODUCTION
             for row in read.present('batch__species__cleaner_fish_type')}
    return [target for target in FeedTarget if target in there - limits().keys()]


def _limit_for(mine, weight_g):
    """The limit, of those of their kind, that fish of this average weight are judged by: the highest they have reached, the lowest
    for fish lighter than every limit on file, and the strictest where their weight is not known."""
    if weight_g is None:
        return min(mine, key=lambda limit: (limit.day_warning, limit.week_warning))
    reached = [limit for limit in mine if limit.from_weight_g <= weight_g]
    return max(reached, key=lambda limit: limit.from_weight_g) if reached else min(mine, key=lambda limit: limit.from_weight_g)


def _level(dead, fish, warning, critical, least):
    if not dead or not fish or dead < least:
        return ''
    percent = HUNDRED * dead / fish
    return CRITICAL if percent > critical else WARNING if percent > warning else ''


def _on_day(unit, dead, limit, day, target, back=0):
    """The Raised of the day `back` days before the Dead's last, or None."""
    if back >= len(dead.days):
        return None
    count, fish = dead.days[-1 - back], dead.there[-1 - back]
    level = _level(count, fish, limit.day_warning, limit.day_critical, limit.least_dead)
    return Raised(unit, level, DAY, day - timedelta(days=back), 1, count, fish,
                  limit.day_critical if level == CRITICAL else limit.day_warning, target) if level else None


def _in_week(unit, dead, limit, day, target):
    """The Raised of the days together, from the second one on: one day alone is the day's."""
    level = '' if dead.withheld or len(dead.days) < 2 else _level(dead.total, dead.fish, limit.week_warning, limit.week_critical, limit.least_dead)
    return Raised(unit, level, WEEK, day, len(dead.days), dead.total, dead.fish,
                  limit.week_critical if level == CRITICAL else limit.week_warning, target) if level else None


def _of_before(unit, dead, mine, day, target):
    """The Raised of today or yesterday of the fish that stood in the unit before those there now, or None (Dead.before)."""
    found = []
    for back, died, fish in dead.before:
        on = day - timedelta(days=back)
        limit = _limit_for(mine, _weight(read.stock_on([unit], on - timedelta(days=1)).get(unit.pk), target))
        rise = _on_day(unit, read.Dead((died,), fish, fish, there=(fish,)), limit, on, target)
        found.append(replace(rise, gone=True) if rise is not None else None)
    return _worst(found)


def _worst(found):
    """The worst of some Raised, None among them; of two as bad, the first."""
    return max((one for one in found if one is not None), key=lambda one: RANK[one.level], default=None)


def _judged(unit, dead, limit, day, target):
    """The worst Raised of a Dead by a limit, or None: today's, then yesterday's, then the week's."""
    return _worst([_on_day(unit, dead, limit, day, target), _on_day(unit, dead, limit, day, target, back=1),
                   _in_week(unit, dead, limit, day, target)])


def _weight(item, target, less=None):
    """The average weight of a unit's fish of one kind at the estimate of today where the stock has one, else the book's; None
    without fish. `less`: {batch id: the fish of it to leave out}."""
    less = less or {}
    shares = item.of(target).shares if item is not None else []
    factors = item.estimate.factors if item is not None and item.estimate is not None else {}
    there = [(share, max(0, share.count - less.get(share.batch.pk, 0))) for share in shares]
    fish = sum(count for _share, count in there)
    return sum(share.grams * count / share.count * (factors.get(share.batch.pk) or 1) for share, count in there) / fish if fish else None


def _left_at(unit, target, day, dead):
    """The average weight of the fish of a unit that holds none of the kind any more: on the day before the first of its dead."""
    first = day - timedelta(days=len(dead.days) - next(at for at, count in enumerate(dead.days) if count))
    return _weight(read.stock_on([unit], first).get(unit.pk), target)


def judged(units, stock, dead):
    """{unit id: Raised} of the units whose deaths are raised now. `stock`: their read.stock_of, with the estimates a page gave
    it; `dead`: their read.deaths_lately."""
    limits_of, found = limits(), {}
    for unit in units:
        own = dead.get(unit.pk)
        day, worst = local_today(unit), []
        for target, of_kind in ((FeedTarget.PRODUCTION, own), (FeedTarget.CLEANER_FISH, own.cleaner if own else None)):
            mine = limits_of.get(target)
            if not mine or of_kind is None:
                continue
            if of_kind.total:
                weight = _weight(stock.get(unit.pk), target)
                if weight is None and len(mine) > 1:
                    weight = _left_at(unit, target, day, of_kind)
                worst.append(_judged(unit, of_kind, _limit_for(mine, weight), day, target))
            worst.append(_of_before(unit, of_kind, mine, day, target))
        worst = _worst(worst)
        if worst is not None:
            found[unit.pk] = worst
    return found


def now(units=None):
    """{unit id: Raised} of the live units (or of `units`) whose deaths are raised now, the critical first, as the person looking
    may read them: what the overviews, the Control centre and an alarm pass ask. Only units with as many dead in these days as a
    limit asks for are read further."""
    from ..feeding.read import with_estimates
    least = min((limit.least_dead for mine in limits().values() for limit in mine), default=None)
    if least is None:
        return {}
    units = list(Tank.objects.select_related('production_department__site') if units is None else units)
    first = min((local_today(unit) for unit in units), default=None)
    if first is None:
        return {}
    dying = {row['unit_id'] for row in read.live_lines().filter(
        read.DIED, operation__date__gte=first - timedelta(days=read.DEAD_DAYS - 1)).order_by().values('unit_id').annotate(
            died=Sum('count_delta')) if -row['died'] >= least}
    units = [unit for unit in units if unit.pk in dying]
    shut = read.withheld(units)
    units = [unit for unit in units if unit.pk not in shut]
    if not units:
        return {}
    stock = with_estimates(read.stock_of(units))
    found = judged(units, stock, read.deaths_lately(units, stock))
    return dict(sorted(found.items(), key=lambda item: (-RANK[item[1].level], -item[1].percent, item[1].unit.code)))


class Asked:
    """What the counts of dead fish of one save are asked about by (`question`), read at the first of them and once for all: the
    limits, and the stock and the last days' dead of `units` up to `day`. A round of 200 rows reads it once; each row is judged
    with the counts before it, as in the unit's own dialog, where those are written by then."""

    def __init__(self, units, day):
        self.units, self.day = list(units), day
        self.counted = defaultdict(Counter)         # {(unit id, the kind of fish): {batch id: the fish counted in this save}}

    @cached_property
    def limits(self):
        return limits()

    @cached_property
    def stock(self):
        from ..feeding.read import with_estimates
        return with_estimates(read.stock_of(self.units))

    @cached_property
    def dead(self):
        return read.deaths_lately(self.units, self.stock, until={unit.pk: self.day for unit in self.units})

    def question(self, entry, book):
        """The Raised a count takes its unit to, where it is to be asked about: when it makes critical what was not, and whenever
        it takes its own day past the day's critical limit, also in a unit that is critical already (the fish of one more bad day
        are a new figure to check). None otherwise. `entry`: the count about to be written (Entry); `book`: the batch's fish there
        on that day."""
        target = FeedTarget.CLEANER_FISH if entry.batch.species.is_cleaner_fish else FeedTarget.PRODUCTION
        if target not in self.limits:
            return None
        counted = self.counted[entry.unit.pk, target]
        try:
            return self._question(entry, book, target, counted)
        finally:
            counted[entry.batch.pk] -= entry.count_delta

    def _question(self, entry, book, target, counted):
        unit, day = entry.unit, self.day
        dead = self.dead.get(unit.pk)
        dead = dead.cleaner if dead is not None and target == FeedTarget.CLEANER_FISH else dead
        if dead is None or not dead.there[-1]:
            dead = read.Dead((None,), book, book, there=(book,))
        limit = _limit_for(self.limits[target], _weight(self.stock.get(unit.pk), target, counted))
        if counted.total():
            dead = _and(dead, counted.total())
        return _newly(unit, dead, _and(dead, -entry.count_delta), limit, day, target)


def _and(dead, count):
    """A Dead with so many more on its last day."""
    return replace(dead, days=(*dead.days[:-1], (dead.days[-1] or 0) + count))


def _newly(unit, dead, after, limit, day, target):
    """The Raised to ask about when `dead` becomes `after`, or None."""
    was, of_day = _judged(unit, dead, limit, day, target), _on_day(unit, dead, limit, day, target)
    becomes, day_after = _judged(unit, after, limit, day, target), _on_day(unit, after, limit, day, target)
    if day_after is not None and day_after.critical and not (of_day is not None and of_day.critical):
        return day_after
    return becomes if becomes is not None and becomes.critical and not (was is not None and was.critical) else None
