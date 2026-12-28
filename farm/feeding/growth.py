"""How feed becomes growth: the one rule of the estimated weight between weighings (farm/feeding/projection.py) and of
the plan ahead (farm/harvest/forecast.py). Pure: no database, no clock, no settings; every input is a plain value, so
the rule is tested on its own, exhaustively (farm/tests/test_growth.py). Nothing else in the code turns feed into
weight.

- `step(feed, fcr, uneaten_pct)`: of the feed given, the uneaten share is not eaten; the fish grow by the feed eaten
  ÷ the FCR. The FCR is the biological one (on feed eaten); the FCR on the feed given is
  `fcr_on_feed_given(fcr, uneaten_pct)` = FCR ÷ (1 − uneaten), computed and shown, never entered. The economic FCR
  as the industry says it (feed given ÷ the biomass gained, the fish that died taking their weight with them) is a
  curve's (`Curve.economic_fcr`).
- `between(points, at, step)`: a temperature profile's reading, smooth (`interpolate`) or a step at each point.
- `interpolate(anchors, at)` and `interpolate_at(weights, at, value_of)`: a value that changes over the fish's weight
  without a jump, the one interpolation of the code. Each band's value sits at the band's anchor weight (`anchor`:
  the middle of the band; a band without an upper weight has no middle, so its lower weight); between two
  neighbouring anchors the value is linear, before the first and after the last it is constant. A feeding table's
  FCR, uneaten share and SFR over the weight (owner decisions 2 and 13; the SFR is read over the temperature first,
  farm/feeding/ration.py) and a temperature profile's points read it. `interpolate_at` asks only the one or two
  anchors the weight lies between (a table of many bands is not read whole every day).
- `survival_a_day(mortality_pct_month)`: the share of the fish still alive after a day at an expected mortality in %
  a month (30 days, compounded: after 30 days exactly that share has died). Mortality lowers the count, never the
  average weight: the fish that die are taken to weigh the average.
- `curve(...)`: the plan ahead, a day at a time, from today's estimate: every day's ration counts as given.
- `curve_from_today(...)`: the same with today planned too, its first day: exactly what is left of today's ration, in
  kg (the owner, 2026-11-30; projection.ShareDay.left_kg). The one rule of today's part of a plan; the production plan
  and the feed plan read it.

The arithmetic uses only the inputs' own number type and whole numbers, so exact types (Decimal, Fraction) stay exact:
with no uneaten feed a step is feed ÷ FCR to the last digit."""
from bisect import bisect_left
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal
from functools import lru_cache

MONTH_DAYS = 30


@dataclass(frozen=True)
class Step:
    """Feed given and what became of it, all in the feed's own unit: eaten + uneaten = given, growth = eaten ÷ FCR."""
    given: object
    eaten: object
    uneaten: object
    growth: object


def step(feed, fcr, uneaten_pct=0):
    """The growth `feed` gives at the biological `fcr` when `uneaten_pct` % of it is not eaten."""
    eaten = feed * (100 - uneaten_pct) / 100
    return Step(feed, eaten, feed - eaten, eaten / fcr)


def fcr_on_feed_given(fcr, uneaten_pct=0):
    """Feed given per growth: the biological FCR ÷ the share eaten."""
    return fcr * 100 / (100 - uneaten_pct)


def anchor(lower, upper):
    """The weight a band's value sits at: its middle, or its lower weight when it has no upper one."""
    return lower if upper is None else (lower + upper) / 2


def interpolate_at(weights, at, value_of):
    """The value at `at` of anchors at `weights` (in rising order, at least one) whose values `value_of(index)` gives,
    asked only for the one or two anchors `at` lies between: linear between two neighbours, the first value before the
    first and the last after the last. None when a value asked is None (a band without a cell at that temperature)."""
    if at <= weights[0]:
        return value_of(0)
    index = bisect_left(weights, at)
    if index == len(weights):
        return value_of(index - 1)
    if weights[index] == at:
        return value_of(index)
    low, high = value_of(index - 1), value_of(index)
    if low is None or high is None:
        return None
    low_at, high_at = weights[index - 1], weights[index]
    return low + (high - low) * (at - low_at) / (high_at - low_at)


def interpolate(anchors, at):
    """The value at `at` of `anchors` ((weight, value) pairs in weight order, at least one): `interpolate_at`."""
    return interpolate_at([weight for weight, _value in anchors], at, lambda index: anchors[index][1])


def between(points, at, step=False):
    """A value given at points of weight ((weight, value) in weight order, at least one), at `at`: smooth
    (`interpolate`), or with a step at each point (`step`: the value of the last point at or below `at`, the first
    point's before it). A temperature profile's rule; a feeding table's bands read theirs by band (ration.Table)."""
    if not step:
        return interpolate(points, at)
    found = points[0][1]
    for weight, value in points:
        if weight > at:
            break
        found = value
    return found


@lru_cache(maxsize=256)
def survival_a_day(mortality_pct_month):
    """The share of the fish alive after one day; 1 without an expected mortality."""
    if not mortality_pct_month:
        return Decimal(1)
    return (1 - Decimal(mortality_pct_month) / 100) ** (Decimal(1) / MONTH_DAYS)


# ---- the plan ahead ---------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Terms:
    """What a day ahead rests on: the SFR (% of the body weight a day), the biological FCR and the uneaten share at the
    fish's weight, the expected mortality (None: none) and the temperature the SFR was read at. `fasting`: no feed
    that day, so no growth (the other terms but the mortality are not read)."""
    sfr_pct: object = 0
    fcr: object = None
    uneaten_pct: object = 0
    mortality_pct_month: object = None
    temperature_c: object = None
    fasting: bool = False
    temperature_from: object = None   # what the temperature was read from: a profile, or None (measured, held)
    feed: object = None               # the feed the day's band names (the feed plan sums the need by it)


@dataclass(frozen=True)
class Stop:
    """Why the plan cannot go past a day (no protocol, a weight outside the bands, no temperature)."""
    why: str


@dataclass(frozen=True)
class Point:
    """A day ahead: the average weight and the fish at its end, and the day's feed for the fish alive at its start."""
    day: date
    weight_g: object
    fish: object
    feed_kg: object
    eaten_kg: object
    uneaten_kg: object
    growth_kg: object
    feed_to_date_kg: object
    fcr: object = None
    uneaten_pct: object = 0
    temperature_c: object = None
    fasting: bool = False
    temperature_from: object = None
    feed: object = None               # the feed of the day's band; None on a fasting day (nothing is given)
    left_kg: object = 0               # the fish planned to leave at the day's end, as they weigh then

    @property
    def biomass_kg(self):
        return self.weight_g * self.fish / 1000


@dataclass(frozen=True)
class Curve:
    """The plan ahead of a batch in a unit from `start` (the estimate that day): a Point per day; `reached`, the day
    the target is reached (the start itself when the fish are there already), or `why` it is not."""
    start: date
    start_g: object
    start_fish: object
    target_g: object = None
    points: tuple = ()
    reached: date = None
    why: str = ''
    horizon: bool = False         # the plan ran its whole horizon (`why` says so when a target was not reached)
    emptied: date = None          # the day the last of the fish are planned to leave, where the plan ends

    def _sum(self, name):
        return sum((getattr(point, name) for point in self.points), 0)

    @property
    def feed_kg(self):
        """The feed given over the whole curve: to the target when it is reached."""
        return self._sum('feed_kg')

    @property
    def eaten_kg(self):
        return self._sum('eaten_kg')

    @property
    def uneaten_kg(self):
        return self._sum('uneaten_kg')

    @property
    def growth_kg(self):
        return self._sum('growth_kg')

    @property
    def fcr_on_feed_given(self):
        """Feed given ÷ the growth of the fish fed over the whole curve; None when nothing grew."""
        growth = self.growth_kg
        return self.feed_kg / growth if growth else None

    @property
    def economic_fcr(self):
        """The economic FCR as the industry says it: feed given ÷ the biomass gained (the biomass at the end and that of the
        fish planned to leave, less the biomass at the start), so the weight of the fish that died is not gained; above
        `fcr_on_feed_given` whenever fish die. None when no biomass was gained."""
        gained = self.end_g * self.end_fish / 1000 + self._sum('left_kg') - self.start_g * self.start_fish / 1000
        return self.feed_kg / gained if gained > 0 else None

    @property
    def end_g(self):
        return self.points[-1].weight_g if self.points else self.start_g

    @property
    def end_fish(self):
        return self.points[-1].fish if self.points else self.start_fish

    @property
    def temperature_c(self):
        """The temperature of the last day fed (the one the page names when it is held)."""
        return next((point.temperature_c for point in reversed(self.points) if not point.fasting), None)


def curve(start, weight_g, fish, target_g, horizon_days, terms_of, beyond_days=0, leaving=None):
    """The plan ahead from `start`, where the fish weigh `weight_g` on average and number `fish`: each day ahead the
    fish alive are given the day's ration (weight × SFR ÷ 100 each), grow by `step`, and the expected mortality takes
    its share of the count at the day's end. `terms_of(day, weight_g)` gives the day's Terms at the weight reached, or
    a Stop. It ends `beyond_days` days after the day the weight reaches `target_g` (None: no target; 0, the production
    plan's: on that day; the feed plan's safety margin: the fish are fed on until they are harvested), at a Stop
    (`why`), or after `horizon_days` days (`horizon`), whichever comes first; `reached` is that day in every case.
    `leaving(day, weight_g, fish)` gives how many of the `fish` alive at a day's end are planned to leave then (11-G6): they
    eat that day's ration and none after it; the plan ends the day less than one fish is left (`emptied`)."""
    start_g, start_fish = weight_g, fish
    day, points, to_date, reached = start, [], 0, None

    def ended(**how):
        return Curve(start, start_g, start_fish, target_g, tuple(points), reached=reached, **how)

    for ahead in range(horizon_days + 1):
        if reached is None and target_g is not None and weight_g >= target_g:
            reached = day
        if reached is not None and (day - reached).days >= beyond_days:
            return ended()
        if ahead == horizon_days:
            break
        day += timedelta(days=1)
        terms = terms_of(day, weight_g)
        if isinstance(terms, Stop):
            return ended(why=terms.why)
        if terms.fasting:
            fed, fcr, uneaten_pct = step(weight_g * 0, 1), None, 0             # nothing, in the weight's own number type
        else:
            fcr, uneaten_pct = terms.fcr, terms.uneaten_pct
            fed = step(weight_g * terms.sfr_pct / 100, fcr, uneaten_pct)       # grams a fish
        to_date += fed.given * fish / 1000                                     # kg of all the fish alive
        weight_g += fed.growth
        alive = fish * survival_a_day(terms.mortality_pct_month)
        gone = min(leaving(day, weight_g, alive), alive) if leaving is not None else 0
        alive -= gone
        points.append(Point(day, weight_g, alive, fed.given * fish / 1000, fed.eaten * fish / 1000,
                            fed.uneaten * fish / 1000, fed.growth * fish / 1000, to_date, fcr, uneaten_pct,
                            terms.temperature_c, terms.fasting, terms.temperature_from,
                            None if terms.fasting else terms.feed, weight_g * gone / 1000))
        if gone and alive < 1:
            return ended(emptied=day)
        fish = alive
    return ended(horizon=True)


def curve_from_today(start, weight_g, fish, target_g, horizon_days, terms_of, today_kg, beyond_days=0, leaving=None):
    """`curve` with `start` (today) planned too, its first day (the owner, 2026-11-30): `today_kg`, what is left of
    today's ration (projection.ShareDay.left_kg: the meal board's calculated ration less the feed recorded today, which
    grew `weight_g` already), is exactly today's feed; the days after it as
    `curve` plans them, `horizon_days` days in all, today the first, and `beyond_days` past the target (`curve`'s).
    Today's terms are read at `weight_g` (its FCR, uneaten share, feed, temperature); only its feed is what is left, so
    the plan is `curve`'s own walk begun a day earlier. Today's expected mortality is counted whole, on top of the
    deaths recorded today (at 1 % a month, 0.03 % of the fish). Fish at the target already are reached today and still
    fed today, what is left of its ration (the feed plan never loses today's need; REVIEW-3 P3-3), and, with a margin,
    the margin's days too."""

    def terms_today(day, weight):
        terms = terms_of(day, weight)
        if day != start or isinstance(terms, Stop) or terms.fasting:
            return terms
        # the SFR that gives the fish now exactly what is left of today's ration (none when there are no fish to feed)
        given = weight * fish
        return replace(terms, sfr_pct=today_kg * 100000 / given if given else weight * 0)

    yesterday = start - timedelta(days=1)
    if target_g is not None and weight_g >= target_g:
        fed_on = curve(yesterday, weight_g, fish, None, min(beyond_days + 1, horizon_days), terms_today,
                       leaving=leaving)
        return replace(fed_on, start=start, target_g=target_g, reached=start,
                       horizon=fed_on.horizon and beyond_days + 1 > horizon_days)
    return replace(curve(yesterday, weight_g, fish, target_g, horizon_days, terms_today, beyond_days, leaving),
                   start=start)
