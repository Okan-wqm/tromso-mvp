"""Whether the deaths in a unit are raised: THE one judge, from the ledger and the farm's own limits (farm.models.MortalityLimit,
Setup › Reference data › Mortality limits). Asked by the save of a count (unusual.py), Production units and the unit's drawer,
the overviews and the Control centre (`now`), and the alarms (alarms/sources.py). Nothing is kept: a death entered late, corrected
or voided changes the answer wherever it is asked next.

A unit's production fish and the cleaner fish beside them are judged each on their own, by the limit of their kind from the largest
weight they have reached: at the estimate of today where one is known, as their density is, for the book alone stays behind the fish
and a fish above half a kilo is judged twice as hard as one below it. Raised holds while
- a day is over its limit: today, or yesterday, so that what was found yesterday evening still stands in the morning;
- or the last seven days together are over the week's.
A share is over a limit when it is more than it, and never for fewer dead fish than the limit's own least number. Where a part of the
seven days is in work the person may not read, today alone is judged (read.Dead.withheld)."""
from dataclasses import dataclass, replace
from datetime import timedelta
from decimal import Decimal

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
        return say(_('%(what)s, %(percent)s %% (critical above %(limit)s %%)') if self.critical
                   else _('%(what)s, %(percent)s %% (raised above %(limit)s %%)'),
                   what=say(what, **counted, **when), percent=_rounded(self.percent), limit=_rounded(self.limit))


def _rounded(percent):
    """A share as it is said: two decimals, three under 0.1 %; rounded up, so that what is over a limit never reads as at it."""
    return percent.quantize(Decimal('0.001') if percent < Decimal('0.1') else Decimal('0.01'), rounding='ROUND_UP').normalize() + 0


def limits():
    """{target: [its limits]}."""
    found = {}
    for limit in MortalityLimit.objects.all():
        found.setdefault(limit.target, []).append(limit)
    return found


def _limit_for(mine, weight_g):
    """The limit fish of this average weight are judged by, None without one; the strictest there is where their weight is not
    known."""
    if weight_g is None:
        return min(mine, key=lambda limit: (limit.day_warning, limit.week_warning), default=None)
    return max((limit for limit in mine if limit.from_weight_g <= weight_g), key=lambda limit: limit.from_weight_g, default=None)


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


def _worst(found):
    """The worst of some Raised, None among them; of two as bad, the first."""
    return max((one for one in found if one is not None), key=lambda one: RANK[one.level], default=None)


def _judged(unit, dead, limit, day, target):
    """The worst Raised of a Dead by a limit, or None: today's, then yesterday's, then the week's."""
    return _worst([_on_day(unit, dead, limit, day, target), _on_day(unit, dead, limit, day, target, back=1),
                   _in_week(unit, dead, limit, day, target)])


def _weight(item, target):
    """The average weight of a unit's fish of one kind at the estimate of today where the stock has one, else the book's; None
    without fish."""
    shares = item.of(target).shares if item is not None else []
    factors = item.estimate.factors if item is not None and item.estimate is not None else {}
    fish = sum(share.count for share in shares)
    return sum(share.grams * (factors.get(share.batch.pk) or 1) for share in shares) / fish if fish else None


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
            if not mine or of_kind is None or not of_kind.total:
                continue
            weight = _weight(stock.get(unit.pk), target)
            if weight is None and len(mine) > 1:
                weight = _left_at(unit, target, day, of_kind)
            limit = _limit_for(mine, weight)
            if limit is not None:
                worst.append(_judged(unit, of_kind, limit, day, target))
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


def question(entry, day, book):
    """The Raised a count of dead fish takes its unit to, where it is to be asked about: when it makes critical what was not, and
    whenever it takes its own day past the day's critical limit, also in a unit that is critical already (the fish of one more
    bad day are a new figure to check). None otherwise. `entry`: the count about to be written (Entry), dated `day`; `book`: the
    batch's fish there on that day."""
    from ..feeding.read import with_estimates
    unit, target = entry.unit, FeedTarget.CLEANER_FISH if entry.batch.species.is_cleaner_fish else FeedTarget.PRODUCTION
    stock = with_estimates(read.stock_of([unit]))
    dead = read.deaths_lately([unit], stock, until={unit.pk: day}).get(unit.pk)
    dead = dead.cleaner if dead is not None and target == FeedTarget.CLEANER_FISH else dead
    if dead is None or not dead.there[-1]:
        dead = read.Dead((None,), book, book, there=(book,))
    limit = _limit_for(limits().get(target, []), _weight(stock.get(unit.pk), target))
    if limit is None:
        return None
    after = replace(dead, days=(*dead.days[:-1], (dead.days[-1] or 0) - entry.count_delta))
    was, of_day = _judged(unit, dead, limit, day, target), _on_day(unit, dead, limit, day, target)
    becomes, day_after = _judged(unit, after, limit, day, target), _on_day(unit, after, limit, day, target)
    if day_after is not None and day_after.critical and not (of_day is not None and of_day.critical):
        return day_after
    return becomes if becomes is not None and becomes.critical and not (was is not None and was.critical) else None
