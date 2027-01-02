"""Operations › Feed plan: the feed every batch in stock will eat, day by day, against the feed on hand at its site
(the owner's decisions of 30.11.2026, F:/dev/balik-notes/plan/feed-plan/SPEC.md, and his answers to its REVIEW-1).
Computed on read, once per request; nothing derived is stored.

- **The need** (`need`, THE reader of "the need per site, feed and day"; the page, its file, its charts and a later
  purchasing agent all read it): every batch in stock in every unit (the production fish of the unit, or its cleaner
  fish when they are alone in it: feeding.read `own_shares`; cleaner fish kept beside production fish are not counted yet,
  and the page says so), walked ahead by the production
  plan's one projection (farm/harvest/forecast.py `forecasts`, the growth rule farm/feeding/growth.py: nothing of it is
  worked out again here). Each day's feed is the day's ration, named by the protocol band at the fish's projected weight
  that day (`growth.Point.feed`): a fasting day gives none, mortality lowers the fish and so the feed. Today counts what
  is left of today's ration: the plan's first day (growth.curve_from_today, projection.ShareDay.left_kg: the calculated
  ration less the feed recorded today, which is already out of the store's book). A batch is counted until the day its
  target weight (ProductionPlan.target_weight_g) is reached and the safety margin after it; a batch without a target over
  the default days, today the first, and it is said; both are the platform owner's settings
  (core.platform.feed_plan_rules), the production plans' horizon (today + H − 1) bounding both. A plan that stops before
  its target (no protocol, a weight outside its bands, no temperature) is counted up to its stop and said; a stop inside
  the margin, after the target, is only noted. Fish an open plan takes away are counted to its day; a transport's are
  counted on from the next in the unit they go to, a stay of their own (`Stay.departure`), on that site's stock (11-G6).
- **Confidential work** (FP1-1, the owner 2026-12-03, review REVIEW-5): the totals are a stock figure, the need read
  as the system (`need`), so a tank booked to a sealed experiment counts for whoever looks, in every day, run-out and
  order-by day. What a person is shown by name is their own reading of the same reader (`need_as_read`), through the
  sealed managers as on every other page: the batches, their gaps, the notices and the stand-in warnings. What their
  reading does not account for of a site and feed's need, the system's kilos less theirs, is one signed line, never
  named ("Difference from confidential work").
  The need handed to a service (`plain`) is the reader read as an anonymous viewer, nothing granted, through the same
  managers: no confidential work is in it, and it says whether it is complete (the owner: no sealed data to an AI).
- **The stock** of a feed at a site: the store's fold summed over the site's storage locations at the end of the
  site's today (inventory/read.py `site_stock`), expired lots included and said, as are the lots that expire before they
  would be eaten (eaten first expiring first, `Line.expiring`); its reorder level, the site's locations' levels together.
- **Day by day** per site and feed (`plan`), from today to the last day the feed is eaten: the projected stock at the end
  of each day = on hand − the need to that day. It runs out on the first day below 0 (none: "beyond the horizon"); the
  order-by day is that day less the feed's delivery time (Feed.lead_time: its own, else its manufacturer's) and the order
  margin (a setting: the delivery arrives that many days before the stock is gone); below the reorder level on the first
  day below it. Orders not yet delivered are not counted (there is no record of them yet): the page says so.
- **How much to order** (`Line.to_order`), were it ordered today: it arrives after the delivery time and is to cover a
  number of days from that day on (a setting). The lots on hand are eaten first, first expiring first and none after its
  expiry (`Line.drawn`, the one walk `expiring` reads too); the order is what they cannot give on those days, and what is
  missing to the reorder level after them, in whole kilos, rounded up (a feed has no bag size to round up to). What the
  fish miss before it can arrive is said, never ordered: it would come too late. No amount but the reason where the plan
  cannot say: no delivery time; a batch here counted to a day before the last one to cover (its plan stops, or it has no
  target and its default days are over); part of the need confidential work the person may not read.
- **The days left without the lots that expire before they are eaten** (`Line.usable_runs_out`): a second figure beside
  the first. The stock, the day it runs out and the status go on counting them (the owner's decision).
- **Status** follows the order-by day: critical when it is today or past, or the feed runs out today; warning when it is
  within the warning days, the feed runs out with no delivery time, a batch eating it is not counted to its horizon, or
  some of it is expired or expires before it is eaten; otherwise OK. A feed first needed far ahead with nothing on hand
  is not red today."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_CEILING, Decimal

from django.contrib.auth.models import AnonymousUser
from django.utils import formats
from django.utils.translation import gettext as _, ngettext

from core import platform, sealing
from core.atomic import snapshot
from farm.feeding import read as feeding_read
from farm.harvest import forecast
from farm.models import Feed, ProductionPlan, Site, Tank
from farm.stock import read as stock_read
from farm.stock.dates import local_today, site_today

from . import read
from .templatetags.inventory import quantity

ZERO = Decimal(0)
GRAM = Decimal('0.001')
DAY = timedelta(days=1)
CRITICAL, WARNING, OK = 'critical', 'warning', 'ok'
RANK = {CRITICAL: 0, WARNING: 1, OK: 2}


def _shown(day):
    return formats.date_format(day, 'DATE_FORMAT')


# ---- the need: THE reader of "the need per site, feed and day" --------------------------------------------------
@dataclass(frozen=True)
class Stay:
    """A batch in stock in a unit as the feed plan counts it: its site (None: its unit's department has no site), its
    fish and today's estimated average, its target (None: none) and its plan from today (forecast.Forecast; None: no
    estimate), whose first day is today."""
    unit: Tank
    site: Site
    batch: object
    fish: Decimal
    today: date
    target_g: Decimal = None
    planned: object = None
    departure: object = None      # the planned transport that brings them (forecast.Departure): not in the unit yet

    @property
    def key(self):
        """The batch in the unit; for fish a planned transport brings, that plan too."""
        return (self.unit.pk, self.batch.pk) + ((self.departure.item.pk,) if self.departure is not None else ())

    @property
    def label(self):
        said = f'{self.unit.code} · {self.batch.code}'
        if self.departure is None:
            return said
        return _('%(stay)s, planned to come on %(date)s') % {'stay': said, 'date': _shown(self.departure.day)}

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
        """Why its need is not counted to its horizon ('' when it is): its plan stopped before the target (the
        projection's own reason), it has no estimate, or its unit has no site to draw feed from. A stop after the target,
        inside the safety margin, is no gap (`margin_why`)."""
        if self.site is None:
            return _('Its unit belongs to no site, so its feed is drawn from no store.')
        if self.planned is None:
            return _('No estimate of these fish today.')
        if self.curve is not None and self.curve.why and self.reached is None:
            return _('Counted to %(date)s only: %(why)s') % {'date': _shown(self.end), 'why': self.curve.why}
        return ''

    @property
    def margin_why(self):
        """Why the safety margin after a target reached is cut short ('' when it is not): said, never a gap."""
        if self.curve is not None and self.curve.why and self.reached is not None:
            return _('Fed on to %(date)s only: %(why)s') % {'date': _shown(self.end), 'why': self.curve.why}
        return ''

    @property
    def short_of_target(self):
        """The target is not reached within the platform's plan horizon: counted to its end, and said."""
        return self.target_g is not None and self.reached is None and not (
            self.curve is not None and (self.curve.why or self.curve.emptied))

    @property
    def eats_on(self):
        """Whether it goes on eating after the last day counted, how much nobody says: its plan stopped (`why`), it has no
        target, or its target is not reached. Not one that is harvested by then, or whose fish leave."""
        return bool(self.why) or self.short_of_target or (
            self.target_g is None and self.curve is not None and not self.curve.emptied)

    @property
    def last_feed(self):
        """The id of the feed of the last day it is fed, which it eats on after it (None: it is fed on none)."""
        return [None, *(feed_id for _day, feed_id, _kg in self.days())][-1]

    def days(self):
        """(day, feed id, kg) of every day it is fed: the plan's days, today the first (what is left of its ration)."""
        for point in (self.curve.points if self.curve is not None else ()):
            if point.feed is not None and point.feed_kg:
                yield point.day, point.feed.pk, point.feed_kg


@dataclass(frozen=True)
class Need:
    """What the reader read: every Stay, the feeds and the sites named, and the rules in force."""
    stays: tuple
    feeds: dict                   # feed id -> Feed (with its manufacturer)
    sites: dict                   # site id -> Site
    margin_days: int
    default_days: int
    warning_days: int
    order_margin_days: int = 0
    cover_days: int = 30

    def by_site_feed_day(self, stays=None):
        """{(site id, feed id): {day: kg}}: the need summed over every batch in every unit of the site (or over `stays`)."""
        found = defaultdict(lambda: defaultdict(lambda: ZERO))
        for stay in self.stays if stays is None else stays:
            if stay.site is None:
                continue
            for day, feed_id, kg in stay.days():
                found[(stay.site.pk, feed_id)][day] += kg
        return {key: dict(days) for key, days in found.items()}

    def values(self, complete):
        """This need as plain values (`plain`): ids as text, kilos as Decimal, ordered by site, feed and day.
          rows: [{site_id, site, feed_id, feed, day, kg}]
          stays: [{unit_id, unit, batch_id, batch, site_id, fish, weight_g, target_g, target_day, last_day, why,
                   planned_to_come}]
          rules: {margin_days, default_days, warning_days, order_margin_days}
          complete: bool"""
        stays = self.stays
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
                       'target_day': stay.reached, 'last_day': stay.end, 'why': stay.why,
                       'planned_to_come': stay.departure.day if stay.departure is not None else None} for stay in stays],
            'rules': {'margin_days': self.margin_days, 'default_days': self.default_days,
                      'warning_days': self.warning_days, 'order_margin_days': self.order_margin_days},
            'complete': complete,
        }


def _walk():
    """The need as whoever is reading reads it: one read of the stock of every unit, one projection walk for every batch
    in it (forecast.forecasts), the rules read once. Every part through its own model's managers, as every other page
    reads it: the tanks (Tank.objects), the fish in them (farm.stock.read `stock_of`: the units' live lines), their
    targets, protocols, rations, fasting days and temperatures (the production plan's projection). It reads and writes
    nothing else."""
    margin_days, default_days, warning_days, order_margin_days, cover_days = platform.feed_plan_rules()
    units = list(Tank.objects.select_related('production_department__site').order_by('code'))
    stock = stock_read.stock_of(units)
    shares = [(item.unit, share) for item in stock.values() for share in feeding_read.own_shares(item)]
    targets = dict(ProductionPlan.objects.filter(batch__in={share.batch.pk for _unit, share in shares})
                   .values_list('batch_id', 'target_weight_g'))
    found = forecast.forecasts(shares, targets, beyond_days=margin_days, untargeted_days=default_days)
    stays, feed_ids = [], set()
    for unit, share in shares:
        planned = found.get((unit.pk, share.batch.pk))
        stay = Stay(unit, unit.production_department.site, share.batch, Decimal(share.count), local_today(unit),
                    targets.get(share.batch.pk), planned)
        # the fish of its planned transports are fed where they go, on that site's store, from the day after (11-G6)
        for each in (stay, *(Stay(arrival.unit, arrival.unit.production_department.site, share.batch,
                                  arrival.forecast.fish, local_today(arrival.unit), stay.target_g, arrival.forecast,
                                  arrival.departure) for arrival in (planned.arrivals if planned is not None else ()))):
            stays.append(each)
            feed_ids |= {feed_id for _day, feed_id, _kg in each.days()}
    stays.sort(key=lambda stay: (stay.site.name if stay.site else '', stay.unit.code, stay.batch.code))
    feeds = Feed.all_objects.select_related('manufacturer').in_bulk(feed_ids)
    sites = {stay.site.pk: stay.site for stay in stays if stay.site is not None}
    return Need(tuple(stays), feeds, sites, margin_days, default_days, warning_days, order_margin_days, cover_days)


@sealing.reads_as_system('the feed plan: the need is a stock figure, every batch in stock counts (FP1-1)')
def need():
    """THE need per site, feed and day (the module's docstring), read as the system: every batch in stock counts, a
    tank booked to confidential work too (a stock figure, like the store's book: the owner chose a correct order day
    over hiding the amount, 2026-12-03). The page's totals, its file and its charts read it; what a person is shown of
    its batches is their own reading (`need_as_read`), and a service is handed an anonymous viewer's (`plain`). A test
    holds the page's totals to it."""
    return _walk()


def need_as_read(total=None):
    """The need as the person looking reads it: the same reader through the sealed managers, so the seal applies every
    part of it (the tanks: systems; the fish, their protocols and rations: data; their temperatures: water) exactly as
    on every other page, Production plans among them (review REVIEW-5: one way to hide). A batch they may not see is not
    in it; one they see is projected as they may see it, its stop's reason and its stand-in temperature their own.
    `total` (the system's need), when nothing confidential is hidden from them (the system, every person on a farm with
    no confidential work, every person in the team of all of it): the same reading."""
    if not sealing.reach_key():
        return need() if total is None else total
    return _walk()


def plain():
    """The need as a service hands it on, whoever asks (a later purchasing agent, which interprets and proposes but never
    orders), as plain values (`Need.values`). It is the reader read as an anonymous viewer: a person with no team place
    and no share (Django's AnonymousUser, as alarms/routing.py reads for a person with nothing granted), through the same
    sealed managers as every page. So no confidential work is in it, by the seal itself: no batch in a cell, no diet,
    temperature or reason of the work (the owner: no sealed data to an AI; the coordinator, review REVIEW-5: one way to
    hide). `complete`: whether the system's need (`need`) holds nothing more, no batch and no kilo it leaves out. Both
    readings see one snapshot (`snapshot`)."""
    with snapshot():
        total = need()
        with sealing.as_viewer(AnonymousUser()):
            found = _walk()
        complete = ({stay.key for stay in found.stays} == {stay.key for stay in total.stays}
                    and found.by_site_feed_day() == total.by_site_feed_day())
        return found.values(complete)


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


# Why there is no amount to order (`Order.why`): the file's words; the page's are feed_plan_page.order_cell's.
NOT_NEEDED, NO_DELIVERY_TIME, NOT_COUNTED, CONFIDENTIAL = (
    'not_needed', 'no_delivery_time', 'not_counted_that_far', 'confidential_work')


@dataclass(frozen=True)
class Order:
    """What to order of a feed for a site, were it ordered today."""
    kg: Decimal = None             # whole kilos (0: what is on hand is enough); None: no amount can be said (`why`)
    arrives: date = None
    until: date = None             # the last day it is to cover
    missing_kg: Decimal = ZERO     # what the lots cannot give before it arrives, and no order brings in time
    why: str = ''


@dataclass(frozen=True)
class Line:
    """A feed at a site, day by day, from today to the last day it is eaten."""
    site: Site
    feed: Feed
    today: date
    on_hand: Decimal
    stocked: bool                  # the store keeps an item of this feed
    reorder_kg: Decimal = None     # the reorder levels of the site's locations together; None: none set
    days: tuple = ()               # Day, from today
    eaters: tuple = ()             # Eater, as the person looking reads them (FeedPlan.seen)
    incomplete: tuple = ()         # their stays not counted to their horizon, eating it (or nothing) here
    warning_days: int = 7
    order_margin_days: int = 0
    hidden_kg: Decimal = ZERO      # signed: the need here less the eaters' kilos (the difference confidential work makes)
    lots: tuple = ()               # (expiry date or None, kg) of the lots on hand at the site
    cover_days: int = 30
    counted_to: date = None        # the first last day of a batch eating it on after that day (Stay.eats_on), as the person reads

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
        """The last day of the row: the last day the feed is eaten here, else today."""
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
        """The day to order by: the day it runs out less the delivery time and the order margin (None: it does not run
        out within the horizon, or the feed has no delivery time)."""
        runs_out, lead = self.runs_out, self.lead
        if runs_out is None or lead.days is None:
            return None
        return runs_out - timedelta(days=lead.days + self.order_margin_days)

    @property
    def days_left(self):
        """Days from today until it runs out (0: today); None beyond the horizon."""
        runs_out = self.runs_out
        return (runs_out - self.today).days if runs_out is not None else None

    @property
    def needed(self):
        return self.need_kg > 0

    @property
    def expired_kg(self):
        """What is on hand of lots already expired (counted in the stock: the owner's answer; said)."""
        return sum((kg for expiry, kg in self.lots if expiry is not None and expiry < self.today), ZERO)

    @property
    def expiring(self):
        """(kg, first expiry day) of the lots on hand that expire before they are eaten within the horizon, eaten as the
        store's book draws them (first expiring first; a lot past its expiry is never drawn here); None when every lot is
        eaten in time."""
        lost = [(expiry, kg) for expiry, kg in self.drawn(self.horizon)[1]
                if kg > 0 and expiry is not None and self.today <= expiry < self.horizon]
        if not lost:
            return None
        return sum((kg for _expiry, kg in lost), ZERO), min(expiry for expiry, _kg in lost)

    def drawn(self, until):
        """({day: kg}, [(expiry day or None, kg)]): the need to the end of `until` eaten out of the lots on hand, first
        expiring first and none after its expiry: what they cannot give, by day, and what is then left of each."""
        lots = sorted(([expiry, kg] for expiry, kg in self.lots), key=lambda lot: (lot[0] is None, lot[0] or date.max))
        missing = {}
        for each in self.days:
            if each.day > until:
                break
            wanted = each.need_kg
            for lot in lots:
                if wanted <= 0:
                    break
                if lot[0] is None or lot[0] >= each.day:
                    take = min(lot[1], wanted)
                    lot[1] -= take
                    wanted -= take
            if wanted > 0:
                missing[each.day] = wanted
        return missing, [(expiry, kg) for expiry, kg in lots]

    @property
    def expires_uneaten(self):
        """Whether some of what is on hand is expired or expires before it is eaten: what `usable_runs_out` leaves out."""
        return bool(self.expired_kg) or self.expiring is not None

    @property
    def usable_runs_out(self):
        """The first day the lots cannot give what is eaten, none of them eaten after its expiry (None: not within the
        horizon); the same day as `runs_out` where nothing expires uneaten."""
        return min(self.drawn(self.horizon)[0], default=None)

    @property
    def usable_days_left(self):
        runs_out = self.usable_runs_out
        return (runs_out - self.today).days if runs_out is not None else None

    @property
    def to_order(self):
        """The Order, were it placed today (the module's docstring). What the person's own reading leaves open is the reason
        before confidential work is, so that the work changes no word where there was no amount without it."""
        lead = self.lead.days
        if not (self.needed or self.hidden_kg or self.reorder_kg or self.counted_to):
            return Order(why=NOT_NEEDED)
        if lead is None:
            return Order(why=NO_DELIVERY_TIME)
        arrives = self.today + timedelta(days=lead)
        until = arrives + timedelta(days=self.cover_days - 1)
        if self.counted_to is not None and self.counted_to < until:
            return Order(None, arrives, until, why=NOT_COUNTED)
        if self.hidden_kg:
            return Order(why=CONFIDENTIAL)
        missing, lots = self.drawn(until)
        before = sum((kg for day, kg in missing.items() if day < arrives), ZERO)
        usable = sum((kg for expiry, kg in lots if expiry is None or expiry > until), ZERO)
        wanted = sum(missing.values(), ZERO) - before + max((self.reorder_kg or ZERO) - usable, ZERO)
        # to the gram first, as the store's book is kept: a sum's last digits are no kilo more
        return Order(wanted.quantize(GRAM).to_integral_value(ROUND_CEILING), arrives, until, before)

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
        if runs_out is not None and runs_out <= today:
            return CRITICAL, _('Runs out today.')
        if order_by is not None and order_by <= today:
            return CRITICAL, _('Order now: the delivery time is longer than the stock lasts.')
        if runs_out is not None and self.lead.days is None:
            return WARNING, _('No delivery time: set one on the feed or its manufacturer.')
        if order_by is not None and order_by <= today + timedelta(days=self.warning_days):
            days = (order_by - today).days
            return WARNING, ngettext('Order within %(days)d day.', 'Order within %(days)d days.', days) % {'days': days}
        if self.incomplete:
            return WARNING, _('Incomplete: the feed of a batch here is not fully counted.')
        said = []
        if self.expired_kg:
            said.append(_('%(kilos)s expired') % {'kilos': quantity(self.expired_kg)})
        if self.expiring is not None:
            kilos, day = self.expiring
            said.append(_('%(kilos)s expires before it is eaten (%(date)s)') % {'kilos': quantity(kilos),
                                                                               'date': _shown(day)})
        if said:
            return WARNING, '; '.join(said) + '.'
        return OK, ''


@dataclass(frozen=True)
class FeedPlan:
    lines: tuple                   # Line, the most urgent first
    need: Need                     # the system's: every kilo (`need`)
    seen: Need = None              # the person's own reading (`need_as_read`): the batches named, their gaps and notices


def _eaters(stays):
    """({(site id, feed id): [Eater]}, {stay key: {feed id}}) of these stays: who eats what where, and how much."""
    eaters, eaten_by = defaultdict(list), defaultdict(set)
    for stay in stays:
        if stay.site is None:
            continue
        by_feed = defaultdict(list)
        for day, feed_id, kg in stay.days():
            by_feed[feed_id].append((day, kg))
        for feed_id, days in by_feed.items():
            eaters[(stay.site.pk, feed_id)].append(Eater(stay, sum((kg for _day, kg in days), ZERO),
                                                        min(day for day, _kg in days), max(day for day, _kg in days)))
            eaten_by[stay.key].add(feed_id)
    return eaters, eaten_by


def plan(found=None, seen=None):
    """The FeedPlan for whoever is looking: a Line per site and feed that is needed there or on hand there, the most
    urgent first. Two readings (review REVIEW-5):
    - the totals are the system's (`found`, None: `need()`): every kilo of every batch counts in every day, every
      projected stock, run-out day, order-by day and status, a tank booked to confidential work too (the owner,
      2026-12-03: a correct order day over hiding the amount);
    - the batches named, their gaps (a row's Incomplete), the notices and the stand-in warnings are the person's own
      reading (`seen`, None: `need_as_read()`), through the sealed managers as on every other page, so nothing the seal
      hides from them is ever named, nor a reason that names it.
    A row's need less its eaters' kilos is its one signed line (`hidden_kg`; review REVIEW-6 F6-2): positive where
    confidential work eats more than the person's reading shows, negative where their reading counts more than the
    system does (a fast before a transport into a tank they may not see), so the eaters and the line always add up to
    the row's need. It has no row, reason or notice of its own. A feed the person's reading eats has its row even where
    the system's need of it is none (F6-8). The store's stock is the Storage page's (inventory/read.py `buckets`, the
    store's book as the system: every feeding draws on it, review F5). The readings and the store's see one snapshot
    (`snapshot`)."""
    with snapshot():
        return _plan(found, seen)


def _plan(found, seen):
    found = need() if found is None else found
    seen = need_as_read(found) if seen is None else seen
    daily = found.by_site_feed_day()
    rows = read.buckets()
    stock = read.site_stock(rows)
    lots = read.site_lots(rows)
    reorder = read.site_reorder_levels()
    stocked = read.stocked_feeds()
    eaters, eaten_by = _eaters(seen.stays)
    keys = set(daily) | set(eaters) | {key for key, quantity_held in stock.items() if quantity_held}
    # the feeds and sites on hand that nothing needs are read here, the others came with the need
    named = {**found.feeds, **seen.feeds}
    feeds = {**named, **Feed.all_objects.select_related('manufacturer').in_bulk(
        {feed_id for _site, feed_id in keys} - set(named))}
    places = {**found.sites, **seen.sites}
    sites = {**places, **Site.all_objects.in_bulk({site_id for site_id, _feed in keys} - set(places))}
    lines = []
    for site_id, feed_id in keys:
        site, today = sites[site_id], site_today(sites[site_id])
        on_hand = stock.get((site_id, feed_id), ZERO)
        need_of = daily.get((site_id, feed_id), {})
        last = max(need_of, default=today)
        days, left, day = [], on_hand, today
        while day <= last:
            kg = need_of.get(day, ZERO)
            left -= kg
            days.append(Day(day, kg, left))
            day += DAY
        # a stay not counted to its horizon, as the person reads it: on the rows of what it eats, or, eating nothing, on
        # every row of its site (review REVIEW-3 F3-1: confidential work reaches a row by its kilos alone)
        gaps = tuple(stay for stay in seen.stays if stay.site is not None and stay.site.pk == site_id and stay.why
                     and (feed_id in eaten_by[stay.key] or not eaten_by[stay.key]))
        # a batch that eats on after its last day counted: on the row of what it eats then, or, eating nothing, on every row
        counted_to = min((stay.end for stay in seen.stays if stay.site is not None and stay.site.pk == site_id
                          and stay.eats_on and stay.last_feed in (feed_id, None)), default=None)
        here = sorted(eaters.get((site_id, feed_id), []),
                      key=lambda eater: (eater.stay.unit.code, eater.stay.batch.code))
        difference = sum(need_of.values(), ZERO) - sum((eater.kg for eater in here), ZERO)
        if abs(difference) < GRAM:     # added by day and added by batch, the same kilos differ in their last digits: no work's
            difference = ZERO
        lines.append(Line(site, feeds[feed_id], today, on_hand, feed_id in stocked, reorder.get((site_id, feed_id)),
                          tuple(days), tuple(here), gaps, found.warning_days, found.order_margin_days, difference,
                          tuple(lots.get((site_id, feed_id), ())), found.cover_days, counted_to))
    lines.sort(key=lambda line: (RANK[line.status], line.order_by or line.runs_out or date.max, line.site.name,
                                 line.feed.name))
    return FeedPlan(tuple(lines), found, seen)
