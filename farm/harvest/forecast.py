"""The production plan of a batch in a unit: the feeding protocols' estimate now walked forward a day at a time, the
measured weights beside it, and the plan as it was from any measured point. Computed on read, nothing stored
(harvest.md §3.6; the owner's requirement of 2026-11-26).

- The start is today's estimated average (farm/feeding/projection.py: the estimate from the last measured point,
  after today's feedings), or, for "where the plan said we would be", a measured point of the batch's stay in the
  unit (its stocking, a weighing): the weight and the fish measured then. A plan from a past start is the plan as it
  stood that day (owner decision 12 as decided after review 1): the assignments, their protocols' tables, the
  temperature profiles and the planned harvests and transports (their fasts) each as recorded by the end of that day,
  found by its id (read.as_recorded, core.versions: never by a name), and the temperature measured by then, held;
  nothing measured, assigned or planned since leaks into it, and no day's sensor values are read.
- Each day ahead reads the ration's basis of that day at the weight reached (farm/feeding/ration.py, Policy.basis):
  the protocol in force that day, the band at that weight, its SFR at the temperature, the expected FCR and the uneaten
  share there. The day's ration counts as given, and the fish grow by the one growth rule (farm/feeding/growth.py):
  the feed given less the uneaten share, ÷ the FCR. Feed above the ration is never growth (owner decision Q4), and
  past days are not planned: the estimate between weighings grows on recorded feedings only. A plan from today plans
  today too, its first day: what is left of its ration, the calculated ration less the feed recorded today
  (projection.ShareDay.left_kg; the owner, 2026-11-30).
- The temperature of a day ahead is the temperature profile's in force for the batch in the unit that day, at the
  fish's projected weight (decisions 15-17: resolved as a protocol is, so after a grading each part reads its own);
  without a profile, the unit's latest measured temperature, held (from a past start: the latest measured by then);
  without either, the species' optimum, else the platform's default temperature for rations (ration.StandIn; the
  owner, 2026-12-01). Today is the meal board's day (_ahead). Each day says which (its `temperature_from`: a profile,
  a StandIn, or None for measured), and a temperature held that is not fresh says how old it is.
- Where the site is fed by the open sea's temperature (Site.temperature_source, farm/feeding/sea.py), a day ahead reads
  Copernicus Marine's forecast of that day while there is one (about a week), before a temperature profile; past it the
  profile in force, else the last figure held. A plan from a past start holds the sea's figure of that day, and says so
  (`sea`): the figure and the site's choice as they are today, not as recorded then.
- The expected mortality a month of the band (else the protocol's, else none) lowers the fish, so the biomass and the
  feed, never the average weight.
- A fasting day ahead (a planned harvest or transport, farm/handling/fasting.py) gives no feed and no growth; the first
  day of a fast that starts inside it is fed the share of its ration before the start (ration.Basis.day_sfr_pct).
- No protocol, a weight outside its bands or a temperature outside its table stops the walk: the page shows the
  basis's reason, never a default FCR or SFR. The platform owner's horizon (core.platform.plan_horizon_days) stops it too."""
import uuid
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal

from django.utils.translation import gettext as _

from core import platform, versions
from farm.feeding import growth, ration, read as feeding_read
from farm.feeding.fold import PointKind
from farm.feeding.projection import outside_said as outside_words_of
from farm.stock.dates import day_of, end_of, local_today
from farm.templatetags.stock import number

HUNDRED = Decimal(100)
WEEK = 7


@dataclass(frozen=True)
class Forecast:
    """The plan of a batch in a unit from `start`: the average and the fish then, the curve ahead (None when no target
    asked for one), the temperature profiles its days read (`profiles`, in the order first read) and the measured
    temperature held on the days without one (`held`)."""
    now_g: Decimal
    fish: Decimal = None
    start: date = None
    curve: growth.Curve = None
    profiles: tuple = ()
    horizon_days: int = None
    held: object = None           # the temperature held (feeding.temperature.Temperature), with its age: never silent
    protocols: tuple = ()         # the feeding protocols its days read, in the order first read
    as_recorded: bool = False     # a plan from a past start: as it stood that day
    # a plan from a start before the rows were kept in every version (core.versions): the day their keeping began
    history_from: date = None
    # the stand-in temperature its days without a measured temperature or a profile read (ration.StandIn: the species'
    # optimum, else the default setting; the owner, 2026-12-01)
    stand_in: object = None
    # the temperature profiles in force without points its days read past (REVIEW-4 P4-6), in the order first met
    gaps: tuple = ()
    # the estimate a plan from today starts from counted feed given outside the table at its nearest column (8-G1): how
    # many feeding days, and the ids of the feedings on the days it counts (projection.ShareDay.counted_feedings), from
    # which a page says them to its reader (`outside_words`: the count only with the feeding right and none of those
    # feedings hidden from them; REVIEW-2 of core-fixes-4+5, pre-landing M1). Never the words: they are the reader's.
    outside_days: int = 0
    outside_feedings: frozenset = frozenset()
    # the sea's temperatures its days read (ration.SeaTemperature), a day each and the one held, in their order
    sea: tuple = ()
    # the days that were to read it and found none ((day, ration.NoSeaDay)): all of them with no figure from the start on,
    # else the holes before the last one (past it the profile or the figure held is the rule, not a gap)
    sea_gaps: tuple = ()

    @property
    def sea_said(self):
        """What the days read of the open sea's temperature where the site is fed by it, in words ('' where it is not): the
        source with the days that had a figure of their own, the one held after them, and the days without one."""
        own, held = [each for each in self.sea if not each.held], [each for each in self.sea if each.held]
        said = []
        if own:
            said.append(_('%(source)s, %(first)s–%(last)s') % {
                'source': own[0].label, 'first': f'{own[0].day:%d.%m.%Y}', 'last': f'{own[-1].day:%d.%m.%Y}'})
        said += [f'{number(each.value_c, 1)} °C, {each.label}' for each in held]
        if self.sea_gaps and not said:
            unread = next((gap for _day, gap in self.sea_gaps if gap.unread), None)
            said.append(unread.said if unread is not None else _('Copernicus Marine has no temperature for these days'))
        elif self.sea_gaps:
            days = {'days': ', '.join(f'{day:%d.%m.%Y}' for day, _gap in self.sea_gaps)}
            other = self.held or self.stand_in              # what those days read instead (else a profile, named by itself)
            said.append(_('Copernicus Marine has no temperature on %(days)s') % days if other is None else
                        _('Copernicus Marine has no temperature on %(days)s, read at %(temperature)s °C, %(source)s') % {
                            **days, 'temperature': number(other.value_c, 1),
                            'source': _('measured') if other is self.held else other.label})
        return '; '.join(said)

    @property
    def held_throughout(self):
        """The one measured temperature its days without a profile read, held; None also where the site's days read the open
        sea: it then stands only for the days the sea has no figure for (`sea_said`)."""
        return self.held if not self.sea else None

    @property
    def outside_said(self):
        """Its days fed outside the table, with their count ('' when none): the system's words, which no page prints
        (`outside_words`)."""
        return outside_words_of(self.outside_days)

    @property
    def stale(self):
        """What to say when the temperature held is not fresh ('' when it is, or when none is held)."""
        return self.held.warning if self.held is not None and self.planned else ''

    @property
    def day(self):
        """The day the target is reached; None when it is not, or when there is no target."""
        return self.curve.reached if self.curve is not None else None

    @property
    def reached(self):
        return self.day is not None

    @property
    def temperature_c(self):
        """The measured temperature held over the days ahead without a profile; None when every day had one."""
        return self.held.value_c if self.held is not None else None

    @property
    def why(self):
        """Why the target is not reached, as the page says it; '' when it is, or when there is no target."""
        if self.curve is None or self.curve.reached is not None:
            return ''
        if self.curve.why:
            return self.curve.why
        if self.curve.target_g is None:
            return ''
        return _('Not reached within %(days)d days at this rate.') % {'days': self.horizon_days}

    @property
    def planned(self):
        """Whether a day ahead was planned at all: there is feed and an economic FCR to say."""
        return self.curve is not None and bool(self.curve.points)

    @property
    def stand_in_note(self):
        """A plan whose days read a stand-in temperature, as the warning every page that shows its feed prints ('' when
        none does): no temperature measured: plan at 10.0 °C, the default setting — record a temperature (REVIEW-5)."""
        found = self.stand_in
        if found is None:
            return ''
        note = _('no temperature measured: plan at %(temperature)s °C, the %(source)s — record a temperature') % {
            'temperature': number(found.value_c, 1), 'source': found.label}
        gaps = '; '.join(_('the temperature profile %(profile)s has no points') % {'profile': profile.name}
                         for profile in self.gaps)              # named, as the board's warning names it (REVIEW-6 N-1)
        return f'{note}; {gaps}' if gaps else note

    @property
    def at_target_already(self):
        """The fish weigh the target at the start already (a plan from today still feeds them today: growth.
        curve_from_today)."""
        target = self.curve.target_g if self.curve is not None else None
        return target is not None and self.now_g >= target

    def weight_on(self, day):
        """The planned average on `day`: the start's own on the start, a planned day's, else None."""
        if self.curve is None:
            return None
        if day == self.start:
            return self.now_g
        return next((point.weight_g for point in self.curve.points if point.day == day), None)

    def weekly(self):
        """The curve's days a week apart from the start, and its last day."""
        points = self.curve.points if self.curve is not None else ()
        return [point for index, point in enumerate(points, start=1) if index % WEEK == 0 or index == len(points)]


def _ahead(policy, unit, batch, start, weight_g, fish, target_g, horizon_days, today, beyond_days=0, *, estimate):
    """The Forecast from `start`, where the fish weigh `weight_g` and number `fish` (`beyond_days`: growth.curve's, the
    feed plan's safety margin past the target). Each day's terms are the policy's
    basis of that day (ration.Policy.basis: the protocol in force, the band, the SFR, the fast a planned harvest or
    transport asks, read with the walk's own reads) at the day's temperature: the temperature profile in force at the
    weight reached (Policy.planned_temperature); without one, from today the unit's own as the ration reads it (its
    latest, held), and from a past start the latest measured by the end of that day, held; without either, the stand-in
    as it is today (the species' optimum, else the default temperature for rations: ration.StandIn, the owner,
    2026-12-01; the page says it is today's). A past start reads no temperature measured on a later day. A profile in
    force without points is no profile (REVIEW-4 P4-6), the same as on the meal board: the day reads past it, and the
    profile is named (`gaps`). From today
    today is planned too, what is left of its ration: `estimate`, today's projection.ShareDay, gives it (its left_kg,
    given the ration today's terms read, growth.curve_from_today; the owner, 2026-11-30); it is required and named, so
    no caller plans from tomorrow by forgetting it. A past start (`estimate` None) plans from the day after it. Where
    the estimate reads a ration of its own (the meal board's), today is read as it reads it (ration.Policy.basis, the one
    temperature rule: measured, a profile's, the stand-in), even where a temperature profile is in force (REVIEW-3
    P3-1): today's row then says the temperature and the ration the staff are given; the profile rules from tomorrow on
    (decision 17). Only where the board has no ration is today read like the days ahead."""
    if start == today and estimate is None:
        raise ValueError('A plan from today needs today\'s estimate: what is left of today\'s ration is planned.')
    past = start < today
    then = policy.temperature(unit.pk, start) if past else None
    if past:
        by_sea = policy.sea_temperature(unit.pk, start)
        if isinstance(by_sea, ration.SeaTemperature):
            then = replace(by_sea, held=True, measured=then)
    held, profiles, protocols, stand_ins, gaps, sea = [], [], [], [], [], []
    sea_gaps = {start: by_sea} if past and isinstance(by_sea, ration.NoSeaDay) else {}
    boards_today = start == today and estimate.calculated_kg is not None

    def terms_of(day, weight):
        board = boards_today and day == today
        # a day the sea has a figure of its own for reads it, before a profile (where the site is fed by the sea)
        by_sea = None if past else policy.sea_temperature(unit.pk, day)
        own = board or isinstance(by_sea, ration.SeaTemperature)
        planned = None if own else policy.planned_temperature(unit.pk, batch.pk, day, weight)
        if isinstance(planned, ration.ProfileGap):
            # no profile (REVIEW-4 P4-6): the measured temperature, else the stand-in, as the board reads it; named
            if planned.profile not in gaps:
                gaps.append(planned.profile)
            planned = None
        if planned is not None:
            basis = policy.basis(unit.pk, batch.pk, day, weight, temperature=planned)
        elif past:
            # the temperature measured by then, else the stand-in (no reading of a later day is ever asked instead)
            basis = policy.basis(unit.pk, batch.pk, day, weight, temperature=then)
        else:
            basis = policy.basis(unit.pk, batch.pk, day, weight)
        if isinstance(by_sea, ration.NoSeaDay) and not isinstance(basis.temperature, ration.SeaTemperature):
            sea_gaps[day] = by_sea
        if basis.protocol is not None and basis.protocol not in protocols:
            protocols.append(basis.protocol)
        if basis.missing == ration.FASTING:
            return growth.Terms(mortality_pct_month=basis.mortality_pct_month, fasting=True)
        if not basis.has_ration or basis.fcr is None:
            return growth.Stop(basis.why(batch))
        # what the day's temperature was read from: a profile's, a stand-in, or measured (held over the days ahead)
        read = basis.temperature
        if isinstance(read, ration.PlannedTemperature):
            source = read.profile
            if source not in profiles:
                profiles.append(source)
        elif isinstance(read, ration.SeaTemperature):
            source = read
            if read not in sea:
                sea.append(read)
        elif isinstance(read, ration.StandIn):
            source = read
            if not stand_ins:
                stand_ins.append(read)
        else:
            source = None
            if not held and not board:
                held.append(read)
        # the day's SFR, of the share of the day before a fast that starts inside it (ration.Basis.day_sfr_pct)
        return growth.Terms(basis.day_sfr_pct, basis.fcr, basis.uneaten_pct, basis.mortality_pct_month, read.value_c,
                            temperature_from=source, feed=basis.band.feed)

    if start == today:
        curve = growth.curve_from_today(start, weight_g, Decimal(fish), target_g, horizon_days, terms_of,
                                        estimate.left_kg, beyond_days)
    else:
        curve = growth.curve(start, weight_g, Decimal(fish), target_g, horizon_days, terms_of, beyond_days)
    last = max((each.day for each in sea), default=None)
    return Forecast(weight_g, Decimal(fish), start, curve, tuple(profiles), horizon_days, held[0] if held else None,
                    tuple(protocols), past, stand_in=stand_ins[0] if stand_ins else None, gaps=tuple(gaps), sea=tuple(sea),
                    sea_gaps=tuple((day, sea_gaps[day]) for day in sorted(sea_gaps) if last is None or day < last))


def outside_words(user, forecasts):
    """[the words of each of `forecasts`' days fed outside the table, as said to `user`] ('' for none, or for one with
    none): with their count only where `user` holds the feeding right and may read every feeding it counted
    (farm.feeding.read.counts_shown, one question for the page), else the sentence without its number (REVIEW-2 of
    core-fixes-4+5, pre-landing M1: the feed plan's notice, Production plans, the growth plan and the batch plan)."""
    forecasts = list(forecasts)
    counting = [each for each in forecasts if each is not None and each.outside_days]
    counted = dict(zip(map(id, counting), feeding_read.counts_shown(user, *(each.outside_feedings for each in counting))))
    return [outside_words_of(each.outside_days, counted[id(each)]) if each is not None and each.outside_days else ''
            for each in forecasts]


def forecasts(shares, targets, beyond_days=0, untargeted_days=None):
    """{(unit id, batch id): Forecast} of the shares ((unit, stock.read BatchShare) pairs): the estimate now, and, for a
    batch with a target (`targets`: batch id -> grams), the plan ahead to it and `beyond_days` days past it (the feed
    plan's safety margin), within the platform owner's horizon. A batch without a target has no plan ahead, or, with
    `untargeted_days` (a batch's plan: the whole horizon; the feed plan's default horizon), a plan of that many days,
    never past the platform owner's horizon. Every plan has today as its first day, what is left of today's ration
    (_ahead). The signature wip/feed-plan's `forecasts` has (F:/dev/balik-notes/plan/feed-plan/
    SWITCH-TO-SHARED-TODAY.md). One projection walk for all."""
    wanted = list(shares)
    if not wanted:
        return {}
    today = {unit.pk: local_today(unit) for unit, _share in wanted}
    horizon_days = platform.plan_horizon_days()
    if untargeted_days is not None:
        untargeted_days = min(untargeted_days, horizon_days)
    # one walk, its policy reading the fasts of the days ahead too (one read of the planned harvests and transports)
    projection = feeding_read.project(list(today), [(unit_id, day) for unit_id, day in today.items()],
                                      ahead_days=horizon_days)
    policy = projection.projector.policy
    found = {}
    for unit, share in wanted:
        estimate = _estimate(projection, unit, share.batch, today[unit.pk])
        if estimate is None:
            continue
        target = targets.get(share.batch.pk)
        if target is not None:
            planned = _ahead(policy, unit, share.batch, today[unit.pk], estimate.end_g, share.count, target,
                             horizon_days, today[unit.pk], beyond_days, estimate=estimate)
        elif untargeted_days is not None:
            planned = _ahead(policy, unit, share.batch, today[unit.pk], estimate.end_g, share.count, None,
                             untargeted_days, today[unit.pk], estimate=estimate)
        else:
            planned = Forecast(estimate.end_g, Decimal(share.count), today[unit.pk])
        found[(unit.pk, share.batch.pk)] = replace(planned, outside_days=estimate.outside_days,
                                                   outside_feedings=frozenset(estimate.counted_feedings))
    return found


def _estimate(projection, unit, batch, day):
    unit_day = projection.days.get((unit.pk, day))
    return next((item for item in (unit_day.shares if unit_day else []) if item.batch_id == batch.pk), None)


@dataclass(frozen=True)
class Against:
    """A measured point beside the plan: what the plan from the chosen start said for that day (None on or before the
    start, or past the plan's end), and the measured weight's difference from it."""
    point: object                 # feeding.read.Measured
    planned_g: Decimal = None

    @property
    def difference_g(self):
        return None if self.planned_g is None else self.point.avg_weight_g - self.planned_g

    @property
    def difference_pct(self):
        return HUNDRED * self.difference_g / self.planned_g if self.planned_g else None


@dataclass(frozen=True)
class Segment:
    """The plan re-anchored at a measured point (decision 10): from the weight and the fish measured on the day of `point`
    (a feeding.read.Measured), every day's ration given, up to the day of the next measured point (or today), by the
    protocols and the temperature profiles as they are assigned (the rows the estimate between weighings reads, read
    once for every point) and, without a profile, the temperature measured by the end of that day, held: how far the
    protocol would have grown the fish from each weighing to the next. The plan as it stood on a past day, with the rows
    recorded by then, is the page's `?from=` (decision 12): the same whenever nothing was assigned or changed since."""
    point: object
    forecast: Forecast
    until: date


@dataclass(frozen=True)
class Plan:
    """A batch in a unit as its plan page shows it: the plan from the chosen start (`chosen`: a measured point, None:
    today's estimate), the measured points of its stay each beside that plan, today, and, when asked, the plan
    re-anchored at each other measured point before today (`segments`: Segment, oldest first)."""
    forecast: Forecast
    measured: tuple               # Against, oldest first
    chosen: object = None
    today: date = None
    batch: object = None
    segments: tuple = ()


def plan(unit, share, target_g, start_day=None, horizon_days=None, segments=False):
    """The Plan of a batch in stock in a unit (`share`: its stock.read BatchShare there), from today's estimate or,
    with `start_day`, from the measured point of that day as the plan stood then (a day that is none is today's
    estimate: a stale link shows the plan there is). `horizon_days`: the platform owner's when not given. Without a
    target the curve runs the whole horizon. `segments`: the plan re-anchored at each measured point too (the growth
    plan's chart, Segment). None when the batch has no estimate (no fish in the unit today)."""
    batch, today = share.batch, local_today(unit)
    # a start is a measured point of the stay: a day outside it is never read (an address is typed by anyone)
    within = start_day is not None and share.since <= start_day < today
    asked = [(unit.pk, today)] + ([(unit.pk, start_day)] if within else [])
    horizon_days = platform.plan_horizon_days() if horizon_days is None else horizon_days
    projection = feeding_read.project([unit.pk], asked, ahead_days=horizon_days)
    estimate = _estimate(projection, unit, batch, today)
    if estimate is None:
        return None
    points = feeding_read.measured_points(projection, unit.pk, batch.pk)
    chosen = next((point for point in points if point.day == start_day and point.kind != PointKind.CLOSE), None)
    start = chosen.day if chosen is not None else today
    policy = projection.projector.policy
    if chosen is None:
        forecast = replace(_ahead(policy, unit, batch, today, estimate.end_g, share.count, target_g, horizon_days, today,
                                  estimate=estimate), outside_days=estimate.outside_days,
                           outside_feedings=frozenset(estimate.counted_feedings))
    else:
        recorded, history_from = _as_recorded(policy, unit, batch, chosen.day, horizon_days)
        forecast = replace(_ahead(recorded, unit, batch, chosen.day, chosen.avg_weight_g, chosen.fish, target_g,
                                  horizon_days, today, estimate=None), history_from=history_from)
    return Plan(forecast, tuple(Against(point, forecast.weight_on(point.day) if point.day > start else None)
                                for point in points), chosen, today, batch,
                tuple(_segments(policy, unit, batch, points, start, target_g, today)) if segments else ())


def _segments(policy, unit, batch, points, start, target_g, today):
    """The Segment of each measured point before today but the plan's own start (a stocking, a weighing; a harvest out
    closes the stay), up to the day of the next measured point, or today after the last; a point whose next one is on
    the same day has no day to plan. The walk's own policy, its temperatures at the starts read in one go
    (feeding.read.temperatures_at): the page costs the same whatever the number of points."""
    starts = [point for point in points
              if point.kind != PointKind.CLOSE and point.day < today and point.day != start]
    if not starts:
        return
    held = feeding_read.temperatures_at({unit.pk: unit}, [(unit.pk, point.day) for point in starts])
    walked = replace(policy, temperature=lambda unit_id, day: held[(unit_id, day)])
    for point in starts:
        until = next((later.day for later in points if later.day > point.day), today)
        days = (until - point.day).days
        if days > 0:
            yield Segment(point, _ahead(walked, unit, batch, point.day, point.avg_weight_g, point.fish, target_g, days,
                                        today, estimate=None), until)


def plan_of(unit, batch_id, start_day=None, horizon_days=None, segments=False):
    """The Plan of the batch `batch_id` in `unit` (a Tank with its site), with its production plan's target; None when
    the batch has no fish in the unit today. What the growth plan page and the service both read; the page asks for
    the `segments` too (`plan`)."""
    from farm.models import ProductionPlan
    from farm.stock import read as stock_read
    stock = stock_read.stock_of([unit]).get(unit.pk)
    share = next((each for each in (stock.counted if stock is not None else ()) if each.batch.pk == batch_id), None)
    if share is None:
        return None
    target = ProductionPlan.objects.filter(batch=share.batch).first()
    return plan(unit, share, target.target_weight_g if target is not None else None, start_day, horizon_days,
                segments)


def _as_recorded(policy, unit, batch, day, horizon_days):
    """(the policy of the plan from a past `day`, the day the rows' keeping began when that is after the day's end, else
    None): the protocols' and the profiles' rows of the unit and the batch, their tables and profiles, and the fasts
    the plans of the unit asked over the plan's days, every row as it was recorded by the end of that day
    (read.as_recorded: by its id, core.versions)."""
    moment = end_of(day, unit)
    kept = versions.kept_since(versions.VERSIONED)
    history_from = day_of(kept, unit) if kept is not None and kept > moment else None
    return policy.recorded(**feeding_read.as_recorded({unit.pk: unit}, [batch.pk], day,
                                                      day + timedelta(days=horizon_days), moment)), history_from


# ---- the projection as a service (owner decision 20) ------------------------------------------------------------
class ProjectionError(ValueError):
    """An id a service gave that names no unit or batch: said, never a silent None."""


def _uuid(value, what):
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError, AttributeError):
        raise ProjectionError(f'{what} must be a UUID: {value!r}') from None


def _plain(value):
    return value.name if hasattr(value, 'name') else value


def projection(unit_id, batch_id, start_day=None, horizon_days=None):
    """THE projection of a batch in a unit, as a service asks it (owner decision 20): the planning tools, and later the
    AI agents, which interpret and propose but never write a plan. It reads and writes nothing (a test holds that only
    SELECTs run). In: the unit's and the batch's ids (a UUID or its text: anything else is a ProjectionError), a start
    day (a measured point of the batch's stay there, the plan as it stood then; None: today's estimate) and a horizon
    in days (None: the platform owner's). The target is the batch's production plan's (none: the whole horizon).

    Out: None when the batch has no fish in the unit today; else a dict of plain values only (text, numbers as Decimal,
    dates, lists and dicts; no record of the database), its keys pinned by a test:
      unit_id, unit, batch_id, batch (ids as text, codes), start_day, start_weight_g, start_fish, horizon_days,
      as_recorded (the plan as it stood on a past start), target_g, target_day, why (why the target is not reached),
      feed_kg, eaten_kg, uneaten_kg, fcr_on_feed_given, economic_fcr, protocols, temperature_profiles (names),
      temperature_held_c, history_from (for a start before the rows were kept in every version, the day their
      keeping began, else None), days (a dict per day planned, today the first from today's estimate (the start and it
      share a date), the day after the start from a past one: day, weight_g, fish, biomass_kg, feed_kg, eaten_kg, uneaten_kg,
      growth_kg, feed_to_date_kg, fcr, uneaten_pct, temperature_c, temperature_source (a profile's name, the
      stand-in's or the sea's source, None: the measured temperature held), fasting), measured (a dict per measured point: day, kind, fish, weight_g, source,
      sample_count, sample_weight_kg, planned_g, difference_g).
    The numbers come from one pure function (growth.curve) fed the day's terms by the ration's policy."""
    unit_id, batch_id = _uuid(unit_id, 'unit_id'), _uuid(batch_id, 'batch_id')
    if horizon_days is not None and (not isinstance(horizon_days, int) or horizon_days < 0):
        raise ProjectionError(f'horizon_days must be a whole number of days, 0 or more: {horizon_days!r}')
    from farm.models import Tank
    unit = Tank.objects.select_related('production_department__site').filter(pk=unit_id).first()
    if unit is None:
        raise ProjectionError(f'No unit {unit_id}.')
    found = plan_of(unit, batch_id, start_day, horizon_days)
    if found is None:
        return None
    share_batch = found.batch
    forecast, curve = found.forecast, found.forecast.curve
    return {
        'unit_id': str(unit.pk), 'unit': unit.code, 'batch_id': str(share_batch.pk), 'batch': share_batch.code,
        'start_day': forecast.start, 'start_weight_g': forecast.now_g, 'start_fish': forecast.fish,
        'horizon_days': forecast.horizon_days, 'as_recorded': forecast.as_recorded, 'target_g': curve.target_g,
        'target_day': forecast.day, 'why': str(forecast.why), 'feed_kg': curve.feed_kg, 'eaten_kg': curve.eaten_kg,
        'uneaten_kg': curve.uneaten_kg, 'fcr_on_feed_given': curve.fcr_on_feed_given,
        'economic_fcr': curve.economic_fcr, 'protocols': [each.name for each in forecast.protocols],
        'temperature_profiles': [each.name for each in forecast.profiles],
        'temperature_held_c': forecast.temperature_c,
        'history_from': forecast.history_from,
        'days': [{'day': point.day, 'weight_g': point.weight_g, 'fish': point.fish, 'biomass_kg': point.biomass_kg,
                  'feed_kg': point.feed_kg, 'eaten_kg': point.eaten_kg, 'uneaten_kg': point.uneaten_kg,
                  'growth_kg': point.growth_kg, 'feed_to_date_kg': point.feed_to_date_kg, 'fcr': point.fcr,
                  'uneaten_pct': point.uneaten_pct, 'temperature_c': point.temperature_c,
                  'temperature_source': _plain(point.temperature_from), 'fasting': point.fasting}
                 for point in curve.points],
        'measured': [{'day': item.point.day, 'kind': item.point.kind, 'fish': item.point.fish,
                      'weight_g': item.point.avg_weight_g, 'source': _plain(item.point.source),
                      'sample_count': item.point.sample_count, 'sample_weight_kg': item.point.sample_weight_kg,
                      'planned_g': item.planned_g, 'difference_g': item.difference_g} for item in found.measured],
    }
