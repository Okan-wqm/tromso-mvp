"""Fasting before handling: which rule applies, how long the fish have been without feed, and when feeding must stop
for a planned harvest or transport.

The rule (HandlingRule, Setup › Reference data › Handling rules): for a kind of handling, the species' row, else the
row for every species, else none ("not checked", never a default). A grading moves the fish too, so it takes the longer
of its own rule and the transport rule (owner decision).

What a rule asks (`Requirement`): hours (the one hours column; the form enters days too, 5 days is 120 hours), and for a
harvest **purging** in degree-days: the fish are held without feed, in clean water, so that any off-flavour clears. A
rule has the one or the other or both, and each that is set must be reached: the later decides.

How long the fish have fasted (`fasted`), never overstated (owner rule):
- **hours** from the fish's last feeding (farm.feeding.read.last_fed_at: a record's time is its last meal's; one without
  a time counts from the end of its day) to the start of the handling's day on the site's clock, since an operation has a date and no time. A
  feeding on the day itself gives 0 hours. They are real hours (core.elapsed), never the wall clock's: on the night the
  clocks go forward a fast from 00:00 two days before is 47 hours, not 48;
- **degree-days** are the batch's daily mean water temperatures of the **full days after the day of the last feeding
  up to the day before the handling**: the days of the feeding and of the handling are not counted. The days and their
  sum are farm/water/degree_days.py's one walk (`BatchWater.walk`), the one the medicine withdrawal adds up (the
  lowest of a day's closed probe days and water samples; else for a past day the species' assumed temperature, capped;
  else 0 °C; a mean of 0 °C or below adds nothing; a probe day not closed yet is projected); the warning says how many
  days came from each source.

When feeding must stop for a handling on day D (`start_of_fast`, **the one function** the meal board, the plan rows and
the earliest harvest date ask): the fast starts at the later of the two starts the rule asks for, counted back from D.
By hours it is the start of D's day less the hours, real ones (core.elapsed: a spring fast of 48 hours starts at 23:00
three evenings before); by degree-days, the day s such that the full days s to
D − 1 add up to the rule's degree-days (the same walk, backward from D − 1: a day not over or still to come at the mean
of the batch's last 7 measured days, else the species' assumed temperature; with none, the degree-days are unknown and
the hours rule alone applies, and it is said). Every day after the one the fast starts on, to D, is a fasting day in
full, for the whole unit (two batches in a unit cannot be fed apart); the day it starts on, when it starts inside it, is
fed until then, its ration the share of the day before the start in real hours, and a feeding of it needs its time, the
last meal's (the owner's decision of 2026-12-06: `Fast.feeds_until`, `fed_share`, `feeding_stops`); a feeding after the
start is kept and said (`fast_broken`).

**The days looked at.** No horizon is a constant. A purge in degree-days is looked for back to the batch's first day
on the farm (its presence): a fast the water has not reached since the fish came starts on that day and says "not
reached since the fish came", never "complete". The last feeding is looked for as far back as the rule needs
(`fed_since`): for a rule that asks degree-days, without a bound (fish not fed for a month in cold water have not
purged); for a rule in hours alone, LOOKBACK_DAYS back, one day more than the longest rule allowed in hours
(farm.models.handling.MAX_FASTING_HOURS, 720 h), so fish not fed in that time have fasted long enough for it. The day
a fast is complete is asked of the same walk, forward from the day after the feeding (`complete_on`): the one search
for "which day is it reached", for the earliest harvest date too (farm/handling/check.py).

A planned harvest or transport (HandlingPlanItem, planned or overdue) asks the unit to fast so. The meal board asks
`fasting_on`.

**A plan's time** (REVIEW-06-08 L9): a plan may say when the fish are handled, on the site's clock
(`handling_moment`); its fast is then counted to that moment, not to 00:00 of its day, so the fast keeps its real length
and does not run on past the rule by the hours of the handling's day. The handling check of the operation recorded from
that plan on its day counts the fish's fast to the same moment (`at_of`). A rule's longest fast
(HandlingRule.max_fasting_hours) is said wherever a plan's fast is said when the fast runs longer (`Fast.too_long`).

**A feeding without a time on the fast's first day** (REVIEW-06-08 L7): it counts from the end of its day, as everywhere
(farm.feeding.read.fed_moment), so it is after the fast's start whichever was entered first, the feeding or the plan.
Entered after the plan, the feeding service asks its time (`time_needed`); entered before, the plan says what it does to
the fast and what to do, wherever its fast is said (`Fast.untimed_said`), and the check counts the same hours."""
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import ROUND_DOWN, Decimal
from functools import cached_property

from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils import formats
from django.utils.translation import gettext as _, ngettext

from core import elapsed, versions
from core.dates import on_clock, on_clock_or_sooner
from farm.models import HandlingPlanItem, HandlingRule
from farm.models.feeding import FeedTarget
from farm.models.handling import MAX_FASTING_HOURS, HandlingKind
from farm.models.site import zone_of
from farm.stock import read as stock_read
from farm.stock.dates import day_of, local_today, start_of
from farm.water.degree_days import BatchWater, accrual_text, degree_days_text, projected_sentence

# How far back the last feeding is looked for by a rule in hours alone: one day longer than the longest rule allowed
# (the module's docstring). A rule that asks degree-days looks back without a bound (`fed_since`).
LOOKBACK_DAYS = MAX_FASTING_HOURS // 24 + 1
DAY = timedelta(days=1)
HOUR = Decimal('0.1')

# The rules each kind of handling is checked against; the longest applies.
RULES_OF = {
    HandlingKind.HARVEST: (HandlingKind.HARVEST,),
    HandlingKind.TRANSPORT: (HandlingKind.TRANSPORT,),
    HandlingKind.GRADING: (HandlingKind.GRADING, HandlingKind.TRANSPORT),
    HandlingKind.TREATMENT: (HandlingKind.TREATMENT,),
}


def rule_for(kind, species, rules=None):
    """The rule of one kind for a species: the species' own row, else the row for every species, else None. `rules`:
    the rows to choose from (the handling rules as they were at a past moment, `fasts(..., as_of=)`); else the rows
    stored now."""
    species_id = species.pk if species is not None else None
    if rules is None:
        every = Q(species__isnull=True)
        rules = HandlingRule.objects.filter(Q(kind=kind) & (every | Q(species=species) if species is not None else every))
    found = {rule.species_id: rule for rule in rules if rule.kind == kind and rule.species_id in (species_id, None)}
    return found.get(species_id) or found.get(None)


def rule_of(kind, species, rules=None):
    """The rule a handling of `kind` is checked against for a species: the longest of RULES_OF[kind] (the first
    on a tie); None when no rule applies. Only a harvest's rule has degree-days, so the others compare hours."""
    found = [rule for rule in (rule_for(each, species, rules) for each in RULES_OF[kind]) if rule is not None]
    return max(found, key=lambda rule: rule.min_fasting_hours or 0, default=None)


def shown_moment(moment, unit):
    """A moment on the unit's site clock as the language writes it: 2 Nov 2026, 18:00; in the hour the clocks go back,
    with its offset (`offset_said`)."""
    return shown_clock(moment, unit, 'DATETIME_FORMAT')


def shown_clock(moment, unit, shape='TIME_FORMAT'):
    """A moment on the unit's site clock in `shape` (a time, 18:00, by default), with its offset when the clocks show
    that time twice (`offset_said`)."""
    zone = zone_of(unit.production_department.site)
    local = moment.astimezone(zone)
    return formats.date_format(local, shape) + offset_said(local, zone)


def offset_said(local, zone):
    """' (UTC+01:00)' for a moment of the hour the clocks go back on `zone` (core.dates.on_clock, the one check of a wall
    time on a clock: that wall time is there twice), so "02:00" says which of the two it is; '' for any other moment
    (round 4 of core-fixes-2, N4)."""
    try:
        on_clock(local.replace(tzinfo=None), zone)
    except ValidationError as error:
        if error.code == 'repeated':
            offset = local.strftime('%z')
            return f' (UTC{offset[:3]}:{offset[3:]})'
    return ''


# ---- what a rule asks, in words ----------------------------------------------------------------------
def hours_text(hours, days=False):
    """72 h; with `days`, a rule of whole days as "3 days (72 h)"."""
    if days and hours and hours % 24 == 0:
        return ngettext('%(count)d day (%(hours)d h)', '%(count)d days (%(hours)d h)', hours // 24) % {
            'count': hours // 24, 'hours': hours}
    return _('%(hours)s h') % {'hours': formats.number_format(hours, 1 if isinstance(hours, Decimal) else 0)}


def both_text(hours, degrees):
    """What is asked or reached, in the hours and the degree-days that are there: "72 h", "60 degree-days" or both."""
    parts = [text for text in (hours, degrees) if text is not None]
    if len(parts) < 2:
        return parts[0] if parts else ''
    return _('%(hours)s and %(degrees)s') % {'hours': parts[0], 'degrees': parts[1]}


def asks_text(hours, degree_days, days=False):
    """The rule's fast: "72 h", "3 days (72 h)" (with `days`), "60 degree-days" or "72 h and 60 degree-days"."""
    return both_text(None if hours is None else hours_text(hours, days),
                     None if degree_days is None else degree_days_text(degree_days))


@dataclass(frozen=True)
class Requirement:
    """What the rule that applies asks of the fast: hours, degree-days (a harvest's purging) or both; each that is
    set must be reached."""
    rule: HandlingRule
    hours: int | None
    degree_days: Decimal | None

    @classmethod
    def of(cls, rule):
        return None if rule is None else cls(rule, rule.min_fasting_hours, rule.min_fasting_degree_days)

    @property
    def asks(self):
        """Whether it asks anything: a rule of 0 hours and no degree-days asks nothing."""
        return bool(self.hours or self.degree_days)

    def text(self):
        return asks_text(self.hours, self.degree_days)


def requirement_of(kind, species, rules=None):
    """The Requirement a handling of `kind` is checked against for a species; None when no rule applies. `rules`: as
    `rule_for`'s."""
    return Requirement.of(rule_of(kind, species, rules))


# ---- how long the fish have fasted ---------------------------------------------------------------------
@dataclass(frozen=True)
class Fasted:
    """How long fish had gone without feed at the start of a handling day: the hours since the last feeding and, when
    the rule asks for degree-days, the degree-days of the full days between (`accrual`: how they were found), and
    whether what the rule asks for is reached."""
    hours: Decimal
    degree_days: Decimal | None
    accrual: object
    ok: bool

    def text(self, requirement=None):
        """6.0 h, 36 degree-days or both: only what the rule asks (the hours when there is no rule)."""
        asks_hours = requirement is None or requirement.hours is not None
        return both_text(hours_text(self.hours) if asks_hours else None,
                         None if self.degree_days is None else degree_days_text(self.degree_days))


def hours_since(unit, day, moment, at=None):
    """The real hours from `moment` to the start of `day` on the unit's site clock (`at`: to a planned handling's own
    moment instead, `at_of`), never rounded up (core.elapsed: on the night the clocks go forward the wall clock would say
    an hour more than the fish fasted)."""
    hours = max(Decimal(elapsed.between(moment, at or start_of(day, unit)).total_seconds()) / 3600, Decimal(0))
    return hours.quantize(HOUR, rounding=ROUND_DOWN)


def handling_moment(item):
    """The moment a planned handling is counted to (REVIEW-06-08 L9): its day and time on its unit's site clock, else the
    start of its day. A time the clocks show twice is its earlier pass, and one they skip is read at the offset after the
    change, the earlier instant too: the fast is never overstated."""
    if item.time is None:
        return start_of(item.date, item.unit)
    return on_clock_or_sooner(datetime.combine(item.date, item.time), zone_of(item.unit.production_department.site))


def at_of(item, day):
    """The moment the handling check counts a fast to for an operation recorded from `item` on `day`: the plan's time when
    it has one and the operation is of its day (the operation itself has a date only); None, the start of the day,
    otherwise."""
    if item is None or item.time is None or item.date != day:
        return None
    return handling_moment(item)


def fed_since(requirement, day):
    """The first day the last feeding before a handling on `day` is looked for: LOOKBACK_DAYS back for a rule in hours
    alone (or none); None, any day, for a rule that asks degree-days."""
    if requirement is not None and requirement.degree_days is not None:
        return None
    return day - LOOKBACK_DAYS * DAY


def fasted(unit, day, fed, requirement, water=None, batch_ids=(), at=None):
    """The Fasted of fish last fed as `fed` (farm.feeding.read.LastFed) for a handling on `day` (`at`: a plan's time,
    `at_of`), against the requirement (None: only the hours are told). `water` (farm.water.degree_days.BatchWater of the
    batches) and the `batch_ids` are needed when the requirement asks for degree-days; with several batches the fewest
    degree-days count (the fast is never overstated)."""
    hours = hours_since(unit, day, fed.moment, at)
    degrees, accrual = None, None
    if requirement is not None and requirement.degree_days is not None:
        accruals = [water.accrue(batch_id, fed.record.date + DAY, day - DAY) for batch_id in batch_ids]
        accrual = min(accruals, key=lambda each: each.total)
        degrees = accrual.total.quantize(HOUR, rounding=ROUND_DOWN)
    ok = (requirement is None
          or ((requirement.hours is None or hours >= requirement.hours)
              and (requirement.degree_days is None or degrees >= requirement.degree_days)))
    return Fasted(hours, degrees, accrual, ok)


def complete_on(unit, fed, requirement, water=None, batch_ids=()):
    """The first handling day the fast the requirement asks is complete on, for fish last fed as `fed`: the first day
    `fasted` says ok, found without trying the days one by one. By hours, the first day that starts the hours after
    the feeding; by degree-days, the day after the one the batch's walk forward from the day after the feeding reaches
    them on (`BatchWater.walk`, the one search; of several batches the latest); the later of the two. None when the
    degree-days are never reached (nothing to project at, or a projection of 0 °C or below)."""
    day = fed.record.date
    if requirement.hours:
        due = elapsed.shifted(fed.moment, timedelta(hours=requirement.hours))      # real hours after the feeding
        day = day_of(due, unit)
        if elapsed.between(start_of(day, unit), due) > timedelta(0):
            day += DAY
    if requirement.degree_days is not None:
        for batch_id in batch_ids:
            if requirement.degree_days <= 0:
                continue
            accrual = water.walk(batch_id, fed.record.date + DAY, needed=requirement.degree_days)
            if accrual.reached is None:
                return None
            day = max(day, accrual.reached + DAY)
    return day


# ---- when feeding must stop ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Start:
    """When the fast before a handling must start (see `start_of_fast`): the moment (None when it cannot be worked out:
    degrees asked, none known, no hours), and how it was found."""
    starts_at: datetime | None
    # How the degree-days were added up, backward from the day before the handling (farm.water.degree_days.Accrual);
    # None when the rule asks for none.
    accrual: object = field(default=None, compare=False)

    @property
    def unknown(self):
        """The degree-days could not be worked out: no temperature to project at."""
        return self.accrual is not None and self.accrual.unknown

    @property
    def unreached(self):
        """The degree-days are not reached since the fish came, at these temperatures."""
        return self.accrual is not None and not self.accrual.unknown and self.accrual.reached is None

    @property
    def projected(self):
        """Days ahead were counted at a projection."""
        return self.accrual is not None and bool(self.accrual.projected)

    @property
    def projected_at_assumed(self):
        return self.projected and self.accrual.projected_at_assumed

    @property
    def missing(self):
        """Past days counted without a measured temperature."""
        return self.accrual.missing if self.accrual is not None else 0

    @property
    def assumed(self):
        return self.accrual.assumed if self.accrual is not None else None


def start_of_fast(unit, day, requirement, water=None, batch_id=None, since=None, at=None):
    """The Start of the fast for a handling on `day`: the later of the hours' start and the degree-days' start (module
    docstring). `water` (BatchWater with `batch_id`) is needed when the requirement asks for degree-days. `since`: the
    earliest day the fast can start on when the caller knows it (the day after the last feeding: a fast does not start
    before the fish were last fed); else the batch's first day on the farm. `at`: the handling's own moment (a plan's
    time, `handling_moment`); None: the start of its day."""
    candidates, accrual = [], None
    if requirement.hours:
        # the hours are real ones before the handling (its time, else the start of its day; core.elapsed), on the site's
        # clock
        candidates.append(elapsed.shifted(at or start_of(day, unit), -timedelta(hours=requirement.hours)))
    if requirement.degree_days:
        # Back to `since` (the batch's first day on the farm), never further: reached, or the fast starts on that day.
        first = max(since or water.began(batch_id), water.began(batch_id))
        walked = (day - DAY - first).days + 1
        accrual = water.walk(batch_id, day - DAY, backward=True, needed=requirement.degree_days, days=max(walked, 0))
        if not accrual.unknown and (accrual.reached or accrual.last) is not None:
            candidates.append(start_of(accrual.reached or accrual.last, unit))
    # the earlier of the two by real time: a start of real hours may be in the hour the clocks go back
    return Start(min(candidates, key=lambda moment: moment.astimezone(UTC), default=None), accrual)


# ---- the fasts plans ask for --------------------------------------------------------------------------
@dataclass(frozen=True)
class Fast:
    """The fast a planned harvest or transport asks of its unit."""
    item: HandlingPlanItem
    requirement: Requirement
    start: Start

    @property
    def starts_at(self):
        return self.start.starts_at

    @property
    def hours(self):
        return self.requirement.hours

    @property
    def degree_days(self):
        return self.requirement.degree_days

    @property
    def on(self):
        return self.item.date

    @property
    def at(self):
        """The moment the handling is planned for: its time on the site's clock, else the start of its day."""
        return handling_moment(self.item)

    @property
    def planned_hours(self):
        """The real hours of the fast the plan asks for, from its start to the handling (REVIEW-06-08 L9); None when its
        start cannot be worked out."""
        if self.starts_at is None:
            return None
        return (Decimal(elapsed.between(self.starts_at, self.at).total_seconds()) / 3600).quantize(HOUR, ROUND_DOWN)

    @property
    def too_long(self):
        """Whether the fast runs longer than the rule's longest (HandlingRule.max_fasting_hours): by its degree-days, or by
        the rule's own hours."""
        rule = self.requirement.rule
        maximum = rule.max_fasting_hours if rule is not None else None      # a requirement without its rule: none
        return maximum is not None and self.planned_hours is not None and self.planned_hours > maximum

    @property
    def target(self):
        """The fish the fast is of (FeedTarget): the cleaner fish when the plan's batch is one of them, else the production
        fish: whose feedings break it (the rule of the handling check, farm.feeding.fold.Day.target_of)."""
        return FeedTarget.CLEANER_FISH if self.item.batch.species.is_cleaner_fish else FeedTarget.PRODUCTION

    @cached_property
    def untimed(self):
        """The feedings of the fast's fish (`target`) without a time on the fast's first day, when it starts inside it
        (REVIEW-06-08 L7): each counts from the end of that day (farm.feeding.read.fed_moment), after the start. A list of
        fasts reads them together first (`read_untimed`)."""
        key = self._untimed_key()
        if key is None:
            return ()                   # a fast of no stored plan (a what-if) reads no feedings
        from farm.feeding import read as feeding_read          # the feeding's own read (it imports this module)
        return feeding_read.untimed_on(*key)

    def _untimed_key(self):
        """(unit id, the fast's first day, its target) whose untimed feedings it says; None when it reads none."""
        first = self.first_day
        if not isinstance(self.item, HandlingPlanItem) or first is None or self.feeds_until(first) is None:
            return None
        return self.item.unit_id, first, self.target

    def untimed_said(self):
        """What the feedings without a time on the fast's first day do to it, and what to do ('' without one): The feeding
        of 02.12.2026 has no time: it counts from the end of its day, so the fish fast 24.0 h before 04.12.2026, and the
        rule asks for 36 h. Void it and enter it again with the time of its last meal."""
        if not self.untimed:
            return ''
        record = self.untimed[-1]
        params = {'day': formats.date_format(record.date, 'DATE_FORMAT'),
                  'date': formats.date_format(self.on, 'DATE_FORMAT'), 'asks': self.requirement.text()}
        if self.requirement.degree_days:
            return _('The feeding of %(day)s has no time: it counts from the end of its day, and the fast before '
                     '%(date)s counts from then; the rule asks for %(asks)s. Void it and enter it again with the time '
                     'of its last meal.') % params
        ends = start_of(record.date + DAY, self.item.unit)              # the end of its day
        return _('The feeding of %(day)s has no time: it counts from the end of its day, so the fish fast %(hours)s '
                 'before %(date)s, and the rule asks for %(asks)s. Void it and enter it again with the time of its '
                 'last meal.') % {**params, 'hours': hours_text(hours_since(self.item.unit, self.on, ends, self.at))}

    @property
    def first_day(self):
        """The first day the fast reaches, the day it starts on; None when the fast cannot be worked out (degrees asked,
        none known, no hours). A fast that starts inside it leaves it fed until then (`feeds_until`)."""
        return self.starts_at.date() if self.starts_at is not None else None

    def covers(self, day):
        """Whether the fast reaches `day`: from its first day, in part or whole, to the handling's."""
        return self.first_day is not None and self.first_day <= day <= self.on

    def feeds_until(self, day):
        """The moment feeding stops on `day`, when the fast starts inside it (the owner's decision of 2026-12-06,
        behaviour catalogue 6-G8): the fish may be fed that day until the fast's start, their feedings timed, so the fast
        keeps its real length; None on any other day (one the fast covers whole, or one it does not reach)."""
        starts = self.starts_at
        if starts is None or day != starts.date():
            return None
        return starts if elapsed.between(start_of(day, self.item.unit), starts) > timedelta(0) else None

    def fed_share(self, day):
        """The share of `day` the fish may still be fed: 1 on a day the fast does not reach, 0 on one it covers whole,
        and on its first day the real hours before its start over the day's real hours (23 of 24 for a fast from 23:00;
        11 of 23 from 12:00 on the night the clocks go forward). The day's ration is pro rata to it: the code keeps no
        meal times (FeedingProtocol), so the share of the ration is the share of the day."""
        if not self.covers(day):
            return Decimal(1)
        until = self.feeds_until(day)
        if until is None:
            return Decimal(0)
        begins = start_of(day, self.item.unit)
        return (Decimal(elapsed.between(begins, until).total_seconds())
                / Decimal(elapsed.between(begins, start_of(day + DAY, self.item.unit)).total_seconds()))

    def broken_text(self, last):
        """What a feeding after the fast began leaves of it, from the fish's LAST feeding (`last`, its moment:
        farm.feeding.read.last_fed_at, whichever was entered last; review 4 of core-fixes-2, L1): This feeding is after the
        fast began (02.12.2026 12:00): the fish fast 35.5 h before 04.12.2026, and the rule asks for 36 h. A rule that asks
        degree-days says the rule alone (they are not hours): … the fast before 04.12.2026 now counts from the last
        feeding, and the rule asks for 20 degree-days; and so do the words where the last one lies in confidential work the
        person may not read (`last` None: LastFed.hidden)."""
        params = {'start': shown_moment(self.starts_at, self.item.unit),
                  'date': formats.date_format(self.on, 'DATE_FORMAT'), 'asks': self.requirement.text()}
        if self.requirement.degree_days or last is None:
            return _('This feeding is after the fast began (%(start)s): the fast before %(date)s now counts from the '
                     'last feeding, and the rule asks for %(asks)s.') % params
        return _('This feeding is after the fast began (%(start)s): the fish fast %(hours)s before %(date)s, and the '
                 'rule asks for %(asks)s.') % {**params, 'hours': hours_text(hours_since(self.item.unit, self.on, last,
                                                                                     self.at))}

    def brief(self):
        """The same for a list's cell: from when, and what the rule asks."""
        if self.starts_at is None:
            return _('Fast: %(asks)s') % {'asks': self.requirement.text()}
        return _('Fast from %(start)s (%(asks)s)') % {'start': shown_moment(self.starts_at, self.item.unit), 'asks': self.requirement.text()}

    def first(self):
        """What `why` says first, before what it adds when there is more to know of this fast."""
        params = {'date': formats.date_format(self.on, 'DATE_FORMAT'), 'asks': self.requirement.text(),
                  'start': shown_moment(self.starts_at, self.item.unit) if self.starts_at is not None else '',
                  'time': shown_clock(self.at, self.item.unit)}
        harvest = self.item.kind == HandlingPlanItem.Kind.HARVEST
        if self.item.time is not None:          # the plan's time, which the fast is counted to (L9)
            if self.starts_at is None:
                text = (_('Fasting before the harvest of %(date)s at %(time)s: %(asks)s.') if harvest
                        else _('Fasting before the transport of %(date)s at %(time)s: %(asks)s.')) % params
            elif harvest:
                text = _('Fasting before the harvest of %(date)s at %(time)s: from %(start)s (%(asks)s).') % params
            else:
                text = _('Fasting before the transport of %(date)s at %(time)s: from %(start)s (%(asks)s).') % params
        elif self.starts_at is None:
            text = (_('Fasting before the harvest of %(date)s: %(asks)s.') if harvest
                    else _('Fasting before the transport of %(date)s: %(asks)s.')) % params
        elif harvest:
            text = _('Fasting before the harvest of %(date)s: from %(start)s (%(asks)s).') % params
        else:
            text = _('Fasting before the transport of %(date)s: from %(start)s (%(asks)s).') % params
        return text

    def why(self, day=None):
        """Fasting before the harvest of 15 Nov 2026: from 12 Nov 2026, 00:00 (72 h). Of `day`, the fast's first day when
        it starts inside it, the words say until when the fish may be fed: … (72 h). Feed until 23:00."""
        start, text = self.start, self.first()
        if start.unknown:
            text += ' ' + _('Degree-days unknown: no temperature.')
        if start.unreached:
            walked = sum(start.accrual.days.values())
            text += ' ' + ngettext(
                'The degree-days are not reached since the fish came (%(days)d day) at these temperatures.',
                'The degree-days are not reached since the fish came (%(days)d days) at these temperatures.',
                walked) % {'days': walked}
        if start.projected:
            text += ' ' + (projected_sentence(start.assumed) if start.projected_at_assumed else
                           _('Projected at the mean water temperature of the last days measured.'))
        counted = accrual_text(start.accrual)
        text = f'{text} {counted}' if counted else text
        if self.too_long:
            text += ' ' + _('The planned fast is %(hours)s, longer than the rule’s maximum of %(max)s.') % {
                'hours': hours_text(whole(self.planned_hours)), 'max': hours_text(self.requirement.rule.max_fasting_hours)}
        untimed = self.untimed_said()
        text = f'{text} {untimed}' if untimed else text
        until = self.feeds_until(day) if day is not None else None
        return f'{text} {feed_until_text(until, self.item.unit)}.' if until is not None else text


def whole(hours):
    """Hours as a whole number where they are one (72, not 72.0), for `hours_text`."""
    return int(hours) if hours == hours.to_integral_value() else hours


def read_untimed(fasts):
    """Gives each of `fasts` its untimed feedings (Fast.untimed) from one read, not one per fast (a NIT of REVIEW-1 of
    core-fixes-5: the plans list says every row's fast)."""
    keys = [(fast, fast._untimed_key()) for fast in fasts]
    from farm.feeding import read as feeding_read          # the feeding's own read (it imports this module)
    found = feeding_read.untimed_of(key for _fast, key in keys if key is not None)
    for fast, key in keys:
        fast.__dict__['untimed'] = () if key is None else found.get(key, ())


def feed_until_text(until, unit):
    """Feed until 23:00: the moment feeding stops on a fast's first day, on the unit's site clock (in the hour the clocks
    go back, with its offset: Feed until 02:00 (UTC+01:00))."""
    return _('Feed until %(time)s') % {'time': shown_clock(until, unit)}


def time_needed(unit, day, target=FeedTarget.PRODUCTION):
    """The refusal of a feeding of `unit` on `day` without a time, when `day` is the first day of a fast of its fish
    (`target`: the cleaner fish have their own, FED-3) that starts inside it: the fast is counted from the last meal's time
    (the owner's decision of 2026-12-06; the feeding service's rule, every way in); None otherwise."""
    stops = feeding_stops(unit, day, target)
    if stops is None:
        return None
    return _('Record the time of the last meal: feeding must stop at %(time)s.') % {'time': shown_clock(stops, unit)}


def fast_of(item, water=None, requirement=None, done_too=False):
    """The fast a plan item asks for; None when it is done or cancelled, or no rule (or one that asks nothing) applies.
    `water` (BatchWater with the item's batch) and `requirement` are given by a caller that has them for many items.
    `done_too`: the fast a done item asked for as well (the planned-slaughter deadline: the day the fish were to start
    fasting does not move once the harvest is recorded, audit F-101)."""
    if item.cancelled_reason or (item.done and not done_too):
        return None
    if requirement is None:
        requirement = requirement_of(item.kind, item.batch.species)
    if requirement is None or not requirement.asks:
        return None
    if requirement.degree_days and water is None:
        water = BatchWater({item.batch_id}, local_today(item.unit))
    return Fast(item, requirement, start_of_fast(item.unit, item.date, requirement, water, item.batch_id,
                                                 at=handling_moment(item)))


def fasts_of(items, today_of=local_today, rules=None):
    """{plan id: Fast or None} of these plans (HandlingPlanItem, their units with their sites, their batches with their
    species): `fast_of` each, the rules read once per kind and species, and the water of the plans whose rule asks for
    degree-days once per farm's today. `today_of`, `rules`: the plans as they were at a past moment (`fasts`)."""
    requirements = {}
    for item in items:
        key = (item.kind, item.batch.species_id)
        if key not in requirements:
            requirements[key] = requirement_of(item.kind, item.batch.species, rules)
    degrees = [item for item in items if item.is_open and requirements[(item.kind, item.batch.species_id)]
               and requirements[(item.kind, item.batch.species_id)].degree_days]
    waters = {}
    for today in {today_of(item.unit) for item in degrees}:
        members = [item for item in degrees if today_of(item.unit) == today]
        water = BatchWater({item.batch_id for item in members}, today)
        waters.update({item.pk: water for item in members})
    return {item.pk: fast_of(item, waters.get(item.pk), requirements[(item.kind, item.batch.species_id)])
            if requirements[(item.kind, item.batch.species_id)] is not None else None for item in items}


def planned_as_of(units, first, moment):
    """The plans (HandlingPlanItem) of these units (Tank, with their sites) for `first` or later, as they were recorded
    at `moment`, each found by its id (core.versions): one made since is not read, one changed or cancelled since is
    read as it was. Their units are the ones given, their batches read once with their species, and the operations
    that fulfilled them by then once, each voided as it was then (stock.read.operations_as_of): one done then and
    voided since was done then, and asks no fast of that plan. An operation not read (hidden from whoever is looking,
    whose plan its own seal hides already) counts as none: the plan reads as open, never a KeyError."""
    by_id = {unit.pk: unit for unit in units}
    items = [item for item in versions.as_of(HandlingPlanItem, moment, unit=list(by_id)) if item.date >= first]
    batches = stock_read.batches_of({item.batch_id for item in items})
    operations = stock_read.operations_as_of({item.operation_id for item in items if item.operation_id}, moment)
    for item in items:
        item.unit, item.batch = by_id[item.unit_id], batches[item.batch_id]
        if item.operation_id is not None:
            operation = operations.get(item.operation_id)
            if operation is None:
                item.operation_id = None
            else:
                item.operation = operation
    return items


def fasts(units, first, last, as_of=None, target=None):
    """{(unit id, day): Fast} for the fasting days from `first` to `last` of these units; where the fasts of two
    plans overlap, the one that starts first wins. Loaded once for a page or a walk: the rules and, for the plans
    whose rule asks for degree-days, the water of their batches (one reading for the farm's today of each unit).
    `target`: only the fasts of these fish (Fast.target; a feeding of the others breaks none of them). `as_of` (a moment):
    the fasts of the plans as they were recorded then (`planned_as_of`: the plan from a past start,
    owner decision 12), sized by the handling rules as they were then (review 2, M4), their water read as on that
    moment's day on each unit's clock."""
    # A plan of any later day can have started its fast by `last` (a purge has no longest: it is the water's).
    if as_of is None:
        items = list(HandlingPlanItem.objects.filter(unit__in=units, date__gte=first)
                     .select_related('unit__production_department__site', 'batch__species', 'operation'))
        today_of, rules = local_today, None
    else:
        items = planned_as_of(units, first, as_of)
        rules = versions.as_of(HandlingRule, as_of) if items else []

        def today_of(unit):
            return day_of(as_of, unit)
    asked, found = fasts_of(items, today_of, rules), {}
    for item in items:
        fast = asked[item.pk]
        if fast is None or fast.starts_at is None or target not in (None, fast.target):
            continue
        day = max(fast.first_day, first)
        while day <= min(fast.on, last):
            key = (item.unit_id, day)
            # the fast that starts first, in real time (core.elapsed): a start may be in the hour the clocks go back
            if key not in found or elapsed.between(found[key].starts_at, fast.starts_at) < timedelta(0):
                found[key] = fast
            day += DAY
    return found


def fasting_on(unit, day):
    """Why the fish of `unit` fast on `day` (the meal board shows no ration with it), or None; on the first day of a
    fast that starts inside it, until when they may be fed (`Fast.why`)."""
    fast = fasts([unit], day, day).get((unit.pk, day))
    return fast.why(day) if fast is not None else None


def fast_broken(unit, day, moment, target=FeedTarget.PRODUCTION):
    """The fast of the fish of `unit` (`target`) that a feeding of theirs at `moment` on `day` falls inside: one that reaches the day and had begun before
    it (a feeding at its very start leaves it whole); None otherwise. A feeding recorded so is kept, a late real entry
    must be, and the dialog says how short the fast now is (`Fast.broken_text`; review 3 of core-fixes-2, L4)."""
    fast = fasts([unit], day, day, target=target).get((unit.pk, day))
    if fast is None or fast.starts_at is None or elapsed.between(fast.starts_at, moment) <= timedelta(0):
        return None
    return fast


def feeding_stops(unit, day, target=None):
    """The moment feeding stops on `day` for the fish of `unit` (`target`; None: any of them): the start of a fast that
    starts inside that day (`Fast.feeds_until`), or None (no fast reaches the day, or one covers it whole)."""
    fast = fasts([unit], day, day, target=target).get((unit.pk, day))
    return fast.feeds_until(day) if fast is not None else None
