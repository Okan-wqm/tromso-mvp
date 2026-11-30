"""Operations › Feed plan: the feed every batch in stock will eat, day by day, against the feed on hand at its site
(the owner's decisions of 30.11.2026, F:/dev/balik-notes/plan/feed-plan/SPEC.md). Computed on read, once per request;
nothing derived is stored.

- **The need** (`need`, THE reader of "the need per site, feed and day"; the page, its file, its charts and a later
  purchasing agent all read it): every batch in stock in every unit (the production fish of the unit, stock.read
  `counted`), walked ahead by the production plan's one projection (farm/harvest/forecast.py `forecasts`, the growth
  rule farm/feeding/growth.py: nothing of it is worked out again here). Each day's feed is the day's ration, named by
  the protocol band at the fish's projected weight that day (`growth.Point.feed`): a fasting day gives none, mortality
  lowers the fish and so the feed. Today counts the meals still to give today (projection.ShareDay.remaining_kg, the
  meal board's figure): what was fed today is already out of the store's book. A batch is counted until the day its
  target weight (ProductionPlan.target_weight_g) is reached and the safety margin after it; a batch without a target
  over the default horizon, and it is said; both are the platform owner's settings (core.platform.feed_plan_rules),
  the platform's plan horizon bounding them as it bounds every production plan. A plan that stops (no protocol, a
  weight outside its bands, no temperature) is counted up to its stop and said, never filled in.
- **The stock** of a feed at a site: the store's fold summed over the site's storage locations at the end of the
  site's today (inventory/read.py `site_stock`), and its reorder level, the levels of the site's locations together.
- **Day by day** per site and feed (`plan`): the projected stock at the end of each day = on hand − the need to that day.
  It runs out on the first day below 0 (none within the horizon: "beyond the horizon"); the order-by day is that day
  less the feed's delivery time (Feed.lead_time: its own, else its manufacturer's); below the reorder level on the first
  day below it. Orders not yet delivered are not counted (there is no record of them yet): the page says so.
- **Status**: critical when a needed feed has nothing on hand at the site, when it runs out today, or when its order-by
  day is today or past; warning when the order-by day is within the warning days (a setting) or the feed has no
  delivery time to order by; otherwise ok."""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from django.utils import formats
from django.utils.translation import gettext as _, ngettext

from core import platform
from farm.harvest import forecast
from farm.models import Feed, ProductionPlan, Site, Tank
from farm.stock import read as stock_read
from farm.stock.dates import local_today, site_today

from . import read

ZERO = Decimal(0)
DAY = timedelta(days=1)
CRITICAL, WARNING, OK = 'critical', 'warning', 'ok'
RANK = {CRITICAL: 0, WARNING: 1, OK: 2}


# ---- the need: THE reader of "the need per site, feed and day" --------------------------------------------------
@dataclass(frozen=True)
class Stay:
    """A batch in stock in a unit as the feed plan counts it: its site (None: its unit's department has no site), its
    fish and today's estimated average, its target (None: none), its plan ahead (forecast.Forecast; None: no estimate)
    and the meals still to give today, per feed id (kg)."""
    unit: Tank
    site: Site
    batch: object
    fish: Decimal
    today: date
    target_g: Decimal = None
    planned: object = None
    today_kg: dict = field(default_factory=dict)

    @property
    def weight_g(self):
        return self.planned.now_g if self.planned is not None else None

    @property
    def curve(self):
        return self.planned.curve if self.planned is not None else None

    @property
    def reached(self):
        """The day the target is reached (None: not within the horizon, or no target)."""
        return self.planned.day if self.planned is not None else None

    @property
    def end(self):
        """The last day counted: its plan's last day, else today."""
        points = self.curve.points if self.curve is not None else ()
        return points[-1].day if points else self.today

    @property
    def why(self):
        """Why its need is not counted to its horizon ('' when it is): its plan stopped (the projection's own reason),
        it has no estimate, or its unit has no site to draw feed from."""
        if self.site is None:
            return _('Its unit belongs to no site, so its feed is drawn from no store.')
        if self.planned is None:
            return _('No estimate of these fish today.')
        if self.curve is not None and self.curve.why:
            return _('Counted to %(date)s only: %(why)s') % {'date': _shown(self.end), 'why': self.curve.why}
        return ''

    @property
    def short_of_target(self):
        """The target is not reached within the platform's plan horizon: counted to its end, and said."""
        return self.target_g is not None and self.reached is None and not (self.curve is not None and self.curve.why)

    def days(self):
        """(day, feed id, kg) of every day it is fed: today's meals still to give, then each planned day's ration."""
        for feed_id, kg in self.today_kg.items():
            yield self.today, feed_id, kg
        for point in (self.curve.points if self.curve is not None else ()):
            if point.feed is not None and point.feed_kg:
                yield point.day, point.feed.pk, point.feed_kg


def _shown(day):
    return formats.date_format(day, 'DATE_FORMAT')


@dataclass(frozen=True)
class Need:
    """What the reader read: every Stay, the feeds and the sites named, and the rules in force."""
    stays: tuple
    feeds: dict                   # feed id -> Feed (with its manufacturer)
    sites: dict                   # site id -> Site
    margin_days: int
    default_days: int
    warning_days: int

    def by_site_feed_day(self):
        """{(site id, feed id): {day: kg}}: the need summed over every batch in every unit of the site."""
        found = defaultdict(lambda: defaultdict(lambda: ZERO))
        for stay in self.stays:
            if stay.site is None:
                continue
            for day, feed_id, kg in stay.days():
                found[(stay.site.pk, feed_id)][day] += kg
        return {key: dict(days) for key, days in found.items()}

    def plain(self):
        """The need as a service hands it on (a later purchasing agent, which interprets and proposes but never orders):
        plain values only, ids as text, kilos as Decimal, ordered by site, feed and day.
          rows: [{site_id, site, feed_id, feed, day, kg}]
          stays: [{unit_id, unit, batch_id, batch, site_id, fish, weight_g, target_g, target_day, last_day, why}]
          rules: {margin_days, default_days, warning_days}"""
        rows = []
        for (site_id, feed_id), days in self.by_site_feed_day().items():
            for day, kg in days.items():
                rows.append({'site_id': str(site_id), 'site': self.sites[site_id].name, 'feed_id': str(feed_id),
                             'feed': self.feeds[feed_id].name, 'day': day, 'kg': kg})
        rows.sort(key=lambda row: (row['site'], row['feed'], row['day']))
        return {
            'rows': rows,
            'stays': [{'unit_id': str(stay.unit.pk), 'unit': stay.unit.code, 'batch_id': str(stay.batch.pk),
                       'batch': stay.batch.code, 'site_id': str(stay.site.pk) if stay.site else None,
                       'fish': stay.fish, 'weight_g': stay.weight_g, 'target_g': stay.target_g,
                       'target_day': stay.reached, 'last_day': stay.end, 'why': stay.why} for stay in self.stays],
            'rules': {'margin_days': self.margin_days, 'default_days': self.default_days,
                      'warning_days': self.warning_days},
        }


def need():
    """THE need per site, feed and day (the module's docstring): one read of the stock of every unit, one projection
    walk for every batch in it (forecast.forecasts), the rules read once. It reads and writes nothing else; a test holds
    the page's totals to it."""
    margin_days, default_days, warning_days = platform.feed_plan_rules()
    units = list(Tank.objects.select_related('production_department__site').order_by('code'))
    stock = stock_read.stock_of(units)
    shares = [(item.unit, share) for item in stock.values() for share in item.counted]
    targets = dict(ProductionPlan.objects.filter(batch__in={share.batch.pk for _unit, share in shares})
                   .values_list('batch_id', 'target_weight_g'))
    found = forecast.forecasts(shares, targets, beyond_days=margin_days, untargeted_days=default_days)
    stays, feed_ids = [], set()
    for unit, share in shares:
        planned = found.get((unit.pk, share.batch.pk))
        today_kg = {}
        if planned is not None and planned.estimate is not None:
            estimate = planned.estimate
            remaining = estimate.remaining_kg if estimate.end.has_ration else None
            if remaining:
                today_kg[estimate.end.band.feed.pk] = remaining
        stay = Stay(unit, unit.production_department.site, share.batch, Decimal(share.count), local_today(unit),
                    targets.get(share.batch.pk), planned, today_kg)
        stays.append(stay)
        feed_ids |= {feed_id for _day, feed_id, _kg in stay.days()}
    stays.sort(key=lambda stay: (stay.site.name if stay.site else '', stay.unit.code, stay.batch.code))
    feeds = Feed.all_objects.select_related('manufacturer').in_bulk(feed_ids)
    sites = {stay.site.pk: stay.site for stay in stays if stay.site is not None}
    return Need(tuple(stays), feeds, sites, margin_days, default_days, warning_days)


# ---- the plan: day by day per site and feed ----------------------------------------------------------------------
@dataclass(frozen=True)
class Day:
    day: date
    need_kg: Decimal
    stock_kg: Decimal              # projected, at the end of the day


@dataclass(frozen=True)
class Eater:
    """A batch in a unit that eats the feed: the kilos of it to its horizon, and the first and last day it eats it."""
    stay: Stay
    kg: Decimal
    first: date
    last: date


@dataclass(frozen=True)
class Line:
    """A feed at a site, day by day."""
    site: Site
    feed: Feed
    today: date
    on_hand: Decimal
    stocked: bool                  # the store keeps an item of this feed
    reorder_kg: Decimal = None     # the reorder levels of the site's locations together; None: none set
    days: tuple = ()               # Day, from today
    eaters: tuple = ()             # Eater
    incomplete: tuple = ()         # the stays of the site whose need is not counted to their horizon
    warning_days: int = 7

    @property
    def lead(self):
        return self.feed.lead_time()

    @property
    def need_today(self):
        return self.days[0].need_kg if self.days else ZERO

    @property
    def need_kg(self):
        return sum((each.need_kg for each in self.days), ZERO)

    @property
    def horizon(self):
        return self.days[-1].day if self.days else self.today

    @property
    def runs_out(self):
        """The first day its projected stock is below 0; None: not within the horizon."""
        return next((each.day for each in self.days if each.stock_kg < 0), None)

    @property
    def below_reorder(self):
        """The first day its projected stock is below the reorder level (None: never within the horizon, or none set)."""
        if self.reorder_kg is None:
            return None
        if self.on_hand < self.reorder_kg:
            return self.today
        return next((each.day for each in self.days if each.stock_kg < self.reorder_kg), None)

    @property
    def order_by(self):
        """The day to order by: the day it runs out less the delivery time (None: it does not run out within the
        horizon, or the feed has no delivery time)."""
        runs_out, lead = self.runs_out, self.lead
        if runs_out is None or lead.days is None:
            return None
        return runs_out - timedelta(days=lead.days)

    @property
    def days_left(self):
        """Days from today until it runs out (0: today); None beyond the horizon."""
        runs_out = self.runs_out
        return (runs_out - self.today).days if runs_out is not None else None

    @property
    def needed(self):
        return self.need_kg > 0

    @property
    def status(self):
        return self.judged[0]

    @property
    def why(self):
        """The status in words ('' when all is well)."""
        return self.judged[1]

    @property
    def judged(self):
        today, runs_out, order_by = self.today, self.runs_out, self.order_by
        if self.needed and self.on_hand <= 0:
            if not self.stocked:
                return CRITICAL, _('Needed, and never delivered to the store.')
            return CRITICAL, _('Needed, and none on hand at this site.')
        if runs_out is not None and runs_out <= today:
            return CRITICAL, _('Runs out today.')
        if order_by is not None and order_by <= today:
            return CRITICAL, _('Order now: the delivery time is longer than the stock lasts.')
        if runs_out is not None and self.lead.days is None:
            return WARNING, _('No delivery time: set one on the feed or its manufacturer.')
        if order_by is not None and order_by <= today + timedelta(days=self.warning_days):
            days = (order_by - today).days
            return WARNING, ngettext('Order within %(days)d day.', 'Order within %(days)d days.', days) % {'days': days}
        return OK, ''


@dataclass(frozen=True)
class FeedPlan:
    lines: tuple                   # Line, the most urgent first
    need: Need


def plan(found=None):
    """The FeedPlan of `found` (a Need; None: read now): a Line per site and feed that is needed there or on hand
    there, the most urgent first."""
    found = need() if found is None else found
    daily = found.by_site_feed_day()
    stock = read.site_stock()
    reorder = read.site_reorder_levels()
    stocked = read.stocked_feeds()
    keys = set(daily) | {key for key, quantity in stock.items() if quantity}
    # the feeds and sites on hand that nothing needs are read here, the others came with the need
    feeds = {**found.feeds, **Feed.all_objects.select_related('manufacturer').in_bulk(
        {feed_id for _site, feed_id in keys} - set(found.feeds))}
    sites = {**found.sites, **Site.all_objects.in_bulk({site_id for site_id, _feed in keys} - set(found.sites))}
    eaters = defaultdict(list)
    for stay in found.stays:
        if stay.site is None:
            continue
        by_feed = defaultdict(list)
        for day, feed_id, kg in stay.days():
            by_feed[feed_id].append((day, kg))
        for feed_id, days in by_feed.items():
            eaters[(stay.site.pk, feed_id)].append(Eater(stay, sum((kg for _day, kg in days), ZERO),
                                                        min(day for day, _kg in days), max(day for day, _kg in days)))
    incomplete = defaultdict(list)
    for stay in found.stays:
        if stay.site is not None and stay.why:
            incomplete[stay.site.pk].append(stay)
    lines = []
    for site_id, feed_id in keys:
        site, today = sites[site_id], site_today(sites[site_id])
        on_hand = stock.get((site_id, feed_id), ZERO)
        need_of = daily.get((site_id, feed_id), {})
        here = eaters.get((site_id, feed_id), [])
        horizon = max((eater.stay.end for eater in here), default=today)
        days, left, day = [], on_hand, today
        while day <= horizon:
            kg = need_of.get(day, ZERO)
            left -= kg
            days.append(Day(day, kg, left))
            day += DAY
        lines.append(Line(site, feeds[feed_id], today, on_hand, feed_id in stocked, reorder.get((site_id, feed_id)),
                          tuple(days), tuple(sorted(here, key=lambda eater: (eater.stay.unit.code,
                                                                             eater.stay.batch.code))),
                          tuple(incomplete.get(site_id, ())), found.warning_days))
    lines.sort(key=lambda line: (RANK[line.status], line.order_by or line.runs_out or date.max, line.site.name,
                                 line.feed.name))
    return FeedPlan(tuple(lines), found)
