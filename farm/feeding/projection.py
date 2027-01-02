"""The fish's estimated weight between weighings and the day's ration it gives (owner requirement 2; feeding-protocols
§6.6 with owner decisions Q4, Q7 and Q9). A track of its own beside the measured book, kept by the feeding walk
(farm/feeding/fold.py calls a Projector at every stock line, measured point and feeding day) and never written back:
bFCR and eFCR read the measured book only. A second estimate rides along (Track.capped): its growth never goes above
the day's ration at any temperature, a stand-in's included (REVIEW-06-08 M5), and outside the table never above the
ration of the table's nearest column (8-G1); the figures that are thresholds or limits read it, never the book, which
does not grow between weighings, and never the pages' estimate, which at a stand-in credits all feed: the 10 % feeding
acknowledgement (8-G2), the size check, density, capacity and the capacity question of fish arriving (M2:
farm.feeding.read.Estimate), each through its one factor (`ShareDay.capped_factor`). So the source's loop of rations and
thresholds sized on biomass that feed itself raised (FP-01) cannot happen: feed above the ration never raises a limit.

- The estimate restarts at the measured value at every measured point: a stocking, a weighing (a grading's remainder
  too) and fish graded into a unit where the batch had none.
- Fish that leave (mortality, cull, harvest, transfer out, a count adjusted down) take the estimate's own average, so
  the estimated average does not move when fish leave; fish moved by a plain transfer carry their estimated grams and
  the day of their last measured point into the unit they go to; graded fish carry their measured weight.
- After each feeding of the day (in their order: time, then entry), the batch gains what its part of the feed grows
  by the one growth rule (farm/feeding/growth.py, `step`): the part eaten (the feed less the protocol's uneaten
  share) ÷ the expected FCR, both read at its estimated weight then (Q7, Q9; ration.Basis), but only up to the day's
  calculated ration (Q4): feed above it is "over the ration" and not growth. Outside the table, at a measured or a
  profile's temperature, the cap is the ration of the table's nearest column (the owner's 8-G1, 2026-12-06), and the
  day is said "fed outside the table" (`ShareDay.outside_said`, `estimate_outside_said`). That cap holds where the ration is read
  at a measured temperature or a temperature profile's; read at a stand-in (the species' optimum, the default setting:
  nothing measured and no profile), the feed recorded all counts as growth (the owner, 2026-12-01). The next meal is read at the new
  estimate. A day without a recorded feeding adds nothing: only the plan ahead (farm/harvest/forecast.py) counts a
  ration as given.
- A feeding of fish without an expected FCR (no protocol, a weight outside its bands) adds nothing and is counted:
  the estimate is incomplete for that many feeding days, and the pages say so. Never a default FCR. Cleaner fish
  without a feeding table of their own beside production fish (ration.CLEANER_FISH) are not modelled at all: their
  estimate stays at the measured weight and their feedings are no gap; alone in a unit they are its production fish.

A person's walk credits what the system's does, so the same fish weigh the same whoever looks; what the board says of an
asked day's ration is read as the person may read it (`Projector.shown`, farm.feeding.read.project).

The day's calculated ration follows the same rule: with M meals a day in the band and R the ration at the estimate
(farm/feeding/ration.py), each recorded meal counts R ÷ M at the estimate just before it (a record's meals, or one
when it does not say, counted up to the whole day), and the share of the day still to come counts at the current R. What
is counted is the SHARE of the day given, 1 ÷ M a meal, never a number of meals (FED-13): fish that grow that day into a
band of another number of meals have had the same share of their day (two meals of four, then a band of two meals a day:
half the day is to come, not nothing).

What is left of today and the next meal are ONE rule (8-G4, REVIEW-06-08 M1), read by the meal board, Record meal,
the unit's drawer, the monitoring cards and the plan from today: left is the calculated ration less the feed recorded
that day, in kg, never below 0, and nothing once the day's feeding has stopped (`ShareDay.left_kg`, the owner's rule of
2026-11-30); the next meal is R ÷ M at the current estimate (the owner's rule: "as soon as it is fed, the next meal is
computed again"), never more than what is left, and none when nothing is (`ShareDay.next_meal_kg`). The meals recorded
count the records, the left counts the kilos: a day's total recorded as one record without its meals leaves what the
kilos leave, never three more meals; four small rounds without meals leave the rest of the ration, never "meals done".

A weighing is a correction point: just before it resets the estimate, the walk keeps the estimated and the measured
average, the days since the previous measured point, the realised bFCR between that point and this one (the window
rule of farm/feeding/read.py) and the expected FCR of the feed given meanwhile, on feed given as the realised one is
(Σ feed ÷ Σ expected growth: the economic FCR, equal to the entered one when nothing is left uneaten)."""
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction
from functools import partial
from math import ceil

from django.utils.translation import gettext as _, ngettext

from core import elapsed
from farm.models.feeding import MIN_AMOUNT_KG, FeedTarget
from farm.models.stock import MovementKind, OperationKind
from farm.stock.dates import shown_date
from farm.templatetags.feeding import celsius, feed_kg

from . import growth
from .fold import PointKind, Window
from .order import Left, Moves

ZERO = Decimal(0)
HUNDRED = Decimal(100)
# What can be recorded: less than this left of a ration, or fed above it, is nothing (REVIEW-1 of core-fixes-5, L1: the
# last of four meals filled in to the gram left 0.264 g "due", a next meal of "0 kg" and a 0.000 kg prefill).
RESOLUTION_KG = MIN_AMOUNT_KG


@dataclass
class Track:
    """A batch's estimated grams in a unit, the day of the measured point they run from, and the feed since then:
    the feed with an expected FCR and Σ feed ÷ FCR (their ratio is the interval's expected FCR), the feeding days
    without one and the feeding days fed outside the table (8-G1). `capped`: the same estimate with no growth above the
    day's ration at any temperature, a stand-in's included, which a threshold and the stock's figures read (REVIEW-06-08
    M5 and M2; None at the start: the measured grams). `feedings`: the ids of the feedings on the days it counts (blind,
    outside the table, capped), whether the person reading its counts may read every one of them (REVIEW-2 M1:
    farm.feeding.read.counts_shown). `eaten_kg`: every kilo its fish were given since their measured points, with an expected
    FCR or without and above the ration too, less the part of fish that left: what a weighing is asked against (farm/stock/
    unusual.py)."""
    grams: Decimal = ZERO
    measured_on: date = None
    feed_kg: Decimal = ZERO
    feed_per_fcr: Decimal = ZERO
    blind_days: set = field(default_factory=set)
    outside_days: set = field(default_factory=set)
    capped: Decimal = None
    capped_days: set = field(default_factory=set)     # the days `capped` credited less than the pages' estimate
    feedings: set = field(default_factory=set)        # the feedings on the days counted
    eaten_kg: Decimal = ZERO

    def __post_init__(self):
        if self.capped is None:
            self.capped = self.grams

    @property
    def expected_fcr(self):
        return self.feed_kg / self.feed_per_fcr if self.feed_per_fcr else None

    def part(self, grams, share, capped=None):
        """The track of some of its fish, `share` of them, weighing `grams` (`capped` in the threshold's estimate)."""
        return Track(grams, self.measured_on, self.feed_kg * share, self.feed_per_fcr * share, set(self.blind_days),
                     set(self.outside_days), grams if capped is None else capped, set(self.capped_days),
                     set(self.feedings), self.eaten_kg * share)

    def merge(self, other):
        """Fish of another track join this one; the older measured point is the estimate's age."""
        self.grams += other.grams
        self.capped += other.capped
        if other.measured_on is not None and (self.measured_on is None or other.measured_on < self.measured_on):
            self.measured_on = other.measured_on
        self.feed_kg += other.feed_kg
        self.feed_per_fcr += other.feed_per_fcr
        self.eaten_kg += other.eaten_kg
        self.blind_days |= other.blind_days
        self.outside_days |= other.outside_days
        self.capped_days |= other.capped_days
        self.feedings |= other.feedings

    def gain(self, theirs, grams, capped):
        """What some of its fish ate elsewhere that day, before they came: `theirs`, their track after it, that weighed `grams`
        (`capped` in the threshold's estimate) before it."""
        self.grams += theirs.grams - grams
        self.capped += theirs.capped - capped
        self.feed_kg += theirs.feed_kg
        self.feed_per_fcr += theirs.feed_per_fcr
        self.eaten_kg += theirs.eaten_kg
        self.blind_days |= theirs.blind_days
        self.outside_days |= theirs.outside_days
        self.capped_days |= theirs.capped_days
        self.feedings |= theirs.feedings


def _part(kilos, share):
    """`share` (a Fraction) of these kilos: thirds of a ration add up to it exactly."""
    return kilos * share.numerator / share.denominator


@dataclass
class _Credit:
    """One count of a day's feed against the day's ration: the share of the day its fish have had (`share`: each meal is one
    of the meals the band planned when it was given, so two meals of four are half the day whatever the next band plans,
    FED-13; it starts at what they had elsewhere that day: order.py), what the meals counted here made of the ration then
    (`portions`), and the feed credited as growth so far."""
    share: Fraction = Fraction(0)
    portions: Decimal = ZERO
    credited: Decimal = ZERO

    @property
    def to_come(self):
        """The share of the day still to come."""
        return max(Fraction(0), 1 - self.share)

    def count(self, given, meals, ration):
        """Counts a feeding of `given` meals against a day of `meals` meals and `ration` kilos."""
        taken = min(Fraction(given, meals), self.to_come)
        self.share += taken
        self.portions += _part(ration, taken)

    def take(self, part, given, sfr_pct, biomass_kg, meals):
        """The kilos of `part` credited as growth: all of it without a cap (`sfr_pct` None), else no more than the day's
        ration (`sfr_pct` % of `biomass_kg`) allows, counted meal by meal (Q4): a feeding of `given` meals takes their
        portions of the ration (the band's `meals` a day), and feed beyond the portions taken and the share of the day
        still to come is no growth."""
        if sfr_pct is None:
            credit = part
        else:
            ration = biomass_kg * sfr_pct / HUNDRED
            credit = min(part, max(ZERO, self.portions + _part(ration, self.to_come) - self.credited))
            self.count(given, meals, ration)
        self.credited += credit
        return credit


@dataclass(frozen=True)
class Correction:
    """A weighing compared with the estimate it replaces: what the fish were estimated at and what they weighed, the
    expected FCR of the feed since the previous measured point and the realised bFCR between the two points (None
    when the previous point is in another unit: fish moved in by a plain transfer)."""
    unit_id: object
    batch_id: object
    day: date
    fish: int
    estimated_g: Decimal
    measured_g: Decimal
    since: date
    expected_fcr: Decimal
    blind_days: int
    window: Window = None
    outside_days: int = 0       # the feeding days fed outside the table since the previous point (8-G1)

    @property
    def outside_said(self):
        """The estimate's days fed outside the table, in the words of every page that shows it ('' when none: REVIEW-1
        of core-fixes-4, L3): a person judging the model by a weighing sees the nearest column's part in it."""
        return outside_said(self.outside_days)

    @property
    def difference_g(self):
        """Measured − estimated: below 0 when the fish weighed less than estimated."""
        return self.measured_g - self.estimated_g

    @property
    def difference_kg(self):
        return self.difference_g * self.fish / 1000

    @property
    def difference_pct(self):
        return HUNDRED * self.difference_g / self.estimated_g if self.estimated_g else None

    @property
    def days(self):
        return (self.day - self.since).days if self.since else None

    @property
    def realised_fcr(self):
        return self.window.biological if self.window is not None else None


@dataclass
class ShareDay:
    """A batch in a unit on a day: its fish at the end of the day, its measured and estimated average, the basis of
    its ration at the start of the day's feeding and now (ration.Basis), and its feeding that day."""
    batch_id: object
    fish: int
    measured_g: Decimal
    last_weighed: date
    start_g: Decimal
    end_g: Decimal
    measured_on: date
    blind_days: int
    start: object
    end: object
    grams: Decimal = ZERO          # the estimated grams of its fish now
    fed_kg: Decimal = ZERO        # the feed its fish ate that day, that of units they have left since (`elsewhere`) too
    credited_kg: Decimal = ZERO
    blind_on: tuple = ()          # the days `blind_days` counts
    blind_kg: Decimal = ZERO      # the part of it given without an expected FCR to grow by (`blind_days`): never "over"
    given: Fraction = Fraction(0)     # the share of the day its fish have had, by the meals recorded (_Credit.share)
    portions_kg: Decimal = ZERO   # what the meals recorded in this unit count in the calculated ration
    # The feed its fish ate that day in units they have left since (farm/feeding/order.py), a part of `fed_kg`:
    # ((unit id, kg), ...). Every page that says what the fish were fed says it beside (`elsewhere_said`).
    elsewhere: tuple = ()
    names: dict = field(default_factory=dict, repr=False)          # unit id -> its name to the person (read.project)
    unsaid: frozenset = frozenset()       # the units of `elsewhere` whose kilos the person may not read: said without them
    counted: bool = True          # whether its sentences say their days to the person (farm.feeding.read.counts_shown)
    fed_since_kg: Decimal = ZERO  # the feed with an expected FCR since its measured point, its fish's part: 0 when the
    #                               estimate is still the measured weight
    now: object = None            # the moment the day is read at (the walk's now): whether its feeding has stopped
    capped_start_g: Decimal = None   # the threshold's estimate (Track.capped, REVIEW-06-08 M5) at the start of the
    capped_end_g: Decimal = None     # day's feeding and now
    capped_days: int = 0             # the feeding days the threshold's estimate credited less than the pages' (F2)
    start_fish: int = 0              # its fish the day's feed was given to (fold.Day.fish: the start of the day's)
    # The meals its fish were fed that day: every feeding split to it, a record that does not say counting as one, never
    # capped at the plan nor only those fed while it had a ration (`meals` is the count toward the plan): the count its
    # line says, on the meal board and the monitoring card (REVIEW-3 R3-H1: a batch's count is its own fish's).
    fed_meals: int = 0
    as_stocked: bool = False      # the measured average is the stocking's (7-G3: said "as stocked" with its day)
    sample: tuple = None          # (the fish that average was weighed on, the fish there then); None: not known (sampled.said)
    eaten_kg: Decimal = ZERO      # every kilo of feed its fish were given since their measured points (Track.eaten_kg)
    outside_kg: Decimal = ZERO    # the feed given that day outside the table, credited up to its nearest column (8-G1)
    outside_at: Decimal = None    # ... that column's temperature
    outside_days: int = 0         # the feeding days fed outside the table since the measured point (8-G1)
    outside_feedings: list = field(default_factory=list)   # the ids of its feedings fed outside the table (8-G1)
    # The ids of the feedings on the days its estimate counts since its measured point (`blind_days`, `outside_days`,
    # `capped_days`), on a day asked only: whose counts a person may read (REVIEW-2 M1, farm.feeding.read.counts_shown).
    counted_feedings: frozenset = frozenset()

    @property
    def biomass_kg(self):
        return self.grams / 1000

    @property
    def ration_kg(self):
        """The day's ration at the current estimate; None when the basis gives none."""
        return self.end.ration_kg(self.biomass_kg) if self.end.has_ration else None

    @property
    def planned_meals(self):
        return self.end.meals

    @property
    def meal_kg(self):
        ration = self.ration_kg
        return ration / self.planned_meals if ration is not None else None

    @property
    def stopped(self):
        """Whether feeding has stopped for the day: a fast starts inside it (ration.Basis.until) and that moment has
        passed (the owner's decision of 2026-12-06: fed until the fast's start, no ration after it). The meal board, Record
        meal and what is left of today's ration for the plan from today read it here."""
        until = self.end.until
        return until is not None and self.now is not None and elapsed.between(until, self.now) >= timedelta(0)

    @property
    def meals(self):
        """The band's meals the day's feedings count for: those not left (`_meals_left`)."""
        return self.planned_meals - self._meals_left if self.planned_meals else 0

    @property
    def _meals_left(self):
        """The share of the day still to come in meals of the band the fish are in now, a part of one counted whole."""
        return ceil(round(float(self.to_come) * self.planned_meals, 6))

    @property
    def to_come(self):
        """The share of the day still to come (`given`)."""
        return max(Fraction(0), 1 - self.given)

    @property
    def meals_left(self):
        """The band's meals still to come today, none once the day's feeding has stopped; never what the board offers: that
        is `next_meal_kg`, by the kilos left."""
        return self._meals_left if self.planned_meals and not self.stopped else 0

    @property
    def elsewhere_kg(self):
        return sum((kilos for _unit_id, kilos in self.elsewhere), ZERO)

    @property
    def to_come_kg(self):
        """The share of the day still to come at the current estimate: the calculated ration's part to come (None without a
        ration)."""
        ration = self.ration_kg
        return _part(ration, self.to_come) if ration is not None else None

    @property
    def calculated_kg(self):
        """The day's calculated ration of its fish in this unit: the portions of the meals recorded here and the share of
        the day to come at the current estimate (none to come for fish that had their whole day elsewhere before they came:
        `given`); None without a ration. A fast that has begun takes nothing off it: what was due before it stays the
        day's ration, so a meal not given is still seen in Records the day after (FED-5); nothing is left of it
        (`left_kg`)."""
        to_come = self.to_come_kg
        return self.portions_kg + to_come if to_come is not None else None

    @property
    def left_kg(self):
        """What is left of the day's ration (the owner, 2026-11-30): the calculated ration less the feed recorded that
        day in the unit, in kg, never below 0; 0 without a ration (no protocol, a fast, outside the table) and once the day's
        feeding has stopped (`stopped`: a fast began inside it). THE rule of what is left today (8-G4): the meal board's
        "left", the drawer's "to go", the cards' "Remaining", and today's part of a plan from today
        (growth.curve_from_today, read by forecast._ahead): with what was recorded it makes the day's ration, so feed
        above the ration is never planned nor offered, however the feed was recorded (a meal of another size, rounds that
        say no meals, a day's total in one record). The ration is the meal board's, read by the one temperature rule
        (ration.Policy.basis: measured, a profile's, the species' optimum, the default setting), so the board, the
        estimate and the plan read the same one; feed above it is never growth where the ration caps it
        (Basis.caps_growth: measured or a profile). Less than a gram left, what can be recorded, is nothing left
        (`RESOLUTION_KG`)."""
        calculated = self.calculated_kg
        if calculated is None or self.stopped:
            return ZERO
        left = calculated - (self.fed_kg - self.elsewhere_kg)
        return left if left >= RESOLUTION_KG else ZERO

    @property
    def next_meal_kg(self):
        """The next meal (8-G4): the band's meal at the estimate now, never more than what is left today (`left_kg`);
        None without a ration and when nothing is left. What the meal board shows and Record meal fills in."""
        left = self.left_kg
        if self.meal_kg is None or left <= 0:
            return None
        return min(self.meal_kg, left)

    @property
    def over_kg(self):
        """Feed above the ration, not credited as growth; less than a gram is none (`RESOLUTION_KG`)."""
        over = self.fed_kg - self.blind_kg - self.credited_kg if self.end.fcr is not None else ZERO
        return over if over >= RESOLUTION_KG else ZERO

    @property
    def capped_factor(self):
        """THE factor of the estimate a threshold reads now (Track.capped: growth never above the day's ration at any
        temperature, nor above the table's nearest column outside it; REVIEW-06-08 M5, REVIEW-1 of core-fixes-5 L5 and
        of core-fixes-4 F1): the batch's book grams times it are its grams at that estimate; None where no feed was
        credited since its measured point (the book is the figure). Every reader of it reads it here: density, capacity,
        a unit's room and its size chip (farm.feeding.read.Estimate), the capacity and size questions of step 5
        (farm.stock.services._held_estimates), the meal board's size chip and the monthly biomass report."""
        if self.capped_end_g is None or not self.measured_g or self.fed_since_kg <= 0:
            return None
        return self.capped_end_g / self.measured_g

    @property
    def capped_start_kg(self):
        """THE biomass (kg) the 10 % acknowledgement reads (8-G2; REVIEW-1 of core-fixes-4, M1 and F1): its fish the
        day's feed was given to, at the start of the day (`start_fish`), at the threshold's estimated average after the
        day's measured points (a weighing that day restarts it) and before its feed."""
        return self.start_fish * self.capped_start_g / 1000 if self.capped_start_g is not None else ZERO

    @property
    def capped_said(self):
        """The days the threshold's estimate credited less than the pages' (a stand-in above its ration, the nearest
        column at a stand-in outside the table), in words ('' when none): beside density (REVIEW-1 of core-fixes-4, F2;
        of core-fixes-5, L8)."""
        return capped_said(self.capped_days, self.counted)

    @property
    def outside_said(self):
        """The day's feed given outside the table, in words ('' when none was): what every page that shows the day's
        feeding and its growth says (8-G1)."""
        if not self.outside_kg:
            return ''
        said = _('Fed outside the table: %(kilos)s, counted as growth up to the ration at %(temperature)s, the table’s '
                 'nearest temperature') % {'kilos': feed_kg(self.outside_kg), 'temperature': celsius(self.outside_at)}
        if self.over_kg > 0:
            said = f"{said}; {_('%(kilos)s not counted') % {'kilos': feed_kg(self.over_kg)}}"
        return said

    @property
    def elsewhere_said(self):
        """What its fish ate that day before they were moved in, in words ('' when nothing): "10 kg eaten in T-01 before the
        move", beside a unit whose ration is given though nothing was recorded there. A unit hidden from the person is
        named as every feeding of it is (read.project), and a feeding hidden from them is said without its kilos."""
        return '; '.join((_('fed in %(unit)s before the move') if unit_id in self.unsaid
                          else _('%(kilos)s eaten in %(unit)s before the move')) % {
            'kilos': feed_kg(kilos), 'unit': self.names.get(unit_id) or _('another unit')}
            for unit_id, kilos in self.elsewhere if kilos >= RESOLUTION_KG)

    @property
    def blind_said(self):
        """The feeding days without an expected FCR since its measured point, in words ('' when none), without their count and
        dates where a feeding among them is hidden from the person looking (`counted`)."""
        return blind_said(self.blind_days, self.counted, self.blind_on)

    @property
    def estimate_outside_said(self):
        """The estimate's feeding days fed outside the table since its measured point, in words ('' when none): what every
        page that shows the estimate says beside it (8-G1)."""
        return outside_said(self.outside_days, self.counted)


def outside_said(days, counted=True):
    """Feeding days fed outside the table since a measured point, in words ('' when none): with their count, or, for a
    person who may not read the feed (`counted` False, H1 of REVIEW-1 of core-fixes-5), that the estimate is partly at
    the table's nearest temperature."""
    if not days:
        return ''
    if not counted:
        return _('Estimate partly at the feeding table’s nearest temperature')
    return ngettext('Fed outside the table on %(days)s feeding day: counted as growth at the table’s nearest '
                    'temperature, no more',
                    'Fed outside the table on %(days)s feeding days: counted as growth at the table’s nearest '
                    'temperature, no more', days) % {'days': days}


DATES_SAID = 3        # the days without an expected FCR a sentence names, the first ones; the others are counted


def blind_said(days, counted=True, on=()):
    """Feeding days without an expected FCR since a measured point, in words ('' when none): the estimate is incomplete,
    with their count and their dates (`on`, 8-G7: a day to look at, not a number), or without both for a person who may not
    read them (`counted` False)."""
    if not days:
        return ''
    if not counted:
        return _('Estimate incomplete: feeding days without an expected FCR')
    said = ngettext('Estimate incomplete: %(days)s feeding day without an expected FCR',
                    'Estimate incomplete: %(days)s feeding days without an expected FCR', days) % {'days': days}
    if not on:
        return said
    dates = ', '.join(shown_date(day) for day in sorted(on)[:DATES_SAID])
    if len(on) > DATES_SAID:
        dates = _('%(dates)s and %(count)s more') % {'dates': dates, 'count': len(on) - DATES_SAID}
    return f'{said} ({dates})'


def capped_said(days, counted=True):
    """The days the estimate density reads credited less than the pages' (at a stand-in temperature), in words ('' when
    none): with their count, or without it for a person who may not read the feed."""
    if not days:
        return ''
    if not counted:
        return _('Density at the ration-capped estimate: feed above the ration at a stand-in temperature not counted')
    return ngettext('Density at the ration-capped estimate: feed above the ration at a stand-in temperature not '
                    'counted on %(days)s feeding day',
                    'Density at the ration-capped estimate: feed above the ration at a stand-in temperature not '
                    'counted on %(days)s feeding days', days) % {'days': days}


@dataclass
class UnitDay:
    """A unit on a day: its batches (ShareDay) and the feedings recorded. Its totals (fed, meals, the ration) are
    those of its production fish and their feedings: cleaner fish beside them (`cleaner`, their batch ids) have their
    own lines and their own feedings (D-1), so a lumpfish batch without a feeding table leaves the salmon's ration
    alone. Cleaner fish ALONE in a unit are its production fish (D-1, README "cleaner fish alone in a unit are its
    production fish"): its totals are theirs and their feedings' (REVIEW-3 R3-H1: a tank of lumpfish alone said "No
    ration" and "Fed today 0 kg" while they were fed). `gone`: {batch id: kg} what the meals recorded here count in the
    calculated ration for fish that left the unit that day after them (order.py; None: they had no ration), so a unit fed
    its ration and emptied, or harvested, is not said to be overfed (FED-6)."""
    unit_id: object
    day: date
    shares: list
    feedings: list
    cleaner: frozenset = frozenset()
    gone: dict = field(default_factory=dict)

    @property
    def cleaner_alone(self):
        """Whether its fish are all cleaner fish (those it held that day, once it is empty): they are then its production
        fish."""
        fish = [share.batch_id for share in self.shares] or list(self.gone)
        return bool(fish) and all(batch_id in self.cleaner for batch_id in fish)

    @property
    def production(self):
        if self.cleaner_alone:
            return list(self.shares)
        return [share for share in self.shares if share.batch_id not in self.cleaner]

    @property
    def production_feedings(self):
        target = FeedTarget.CLEANER_FISH if self.cleaner_alone else FeedTarget.PRODUCTION
        return [feeding for feeding in self.feedings if feeding.target == target]

    @property
    def fed_kg(self):
        return sum((feeding.amount_kg for feeding in self.production_feedings), ZERO)

    @property
    def meals_done(self):
        """The meals recorded, a record that does not say counting as one."""
        return sum(feeding.meals or 1 for feeding in self.production_feedings)

    def _total(self, name, gone=()):
        values = [getattr(share, name) for share in self.production] + list(gone)
        if not values or any(value is None for value in values):
            return None
        return sum(values, ZERO)

    @property
    def calculated_kg(self):
        """Σ of the batches' calculated rations, with what the meals given here count for the fish that left after them
        (`gone`); None when one of them has none (the reason is on its line)."""
        return self._total('calculated_kg', [kilos for batch_id, kilos in self.gone.items()
                                             if self.cleaner_alone or batch_id not in self.cleaner])

    @property
    def ration_kg(self):
        return self._total('ration_kg')

    @property
    def left_kg(self):
        """What is left of today's ration in the unit (ShareDay.left_kg, Σ of its production batches); None when one of
        them has no ration (its line says why)."""
        return self._total('left_kg') if self.ration_kg is not None else None

    @property
    def next_meal_kg(self):
        values = [share.next_meal_kg for share in self.production if share.next_meal_kg is not None]
        return sum(values, ZERO) if values and self.ration_kg is not None else None

    @property
    def deviation_kg(self):
        calculated = self.calculated_kg
        return self.fed_kg - calculated if calculated is not None else None

    @property
    def deviation_pct(self):
        calculated = self.calculated_kg
        return HUNDRED * (self.fed_kg - calculated) / calculated if calculated else None


def feed(track, fish, measured_g, last_weighed, day, parts, basis_of, now=None, grown_of=None, had=Fraction(0)):
    """Credits a batch's feeding of one day to its track, in the day's order, and returns the ShareDay. `parts`:
    [(feeding, kg of it this batch got)]; `basis_of(weight)`: the ration.Basis at an estimated average, the day as
    asked (a fast's ration and meals: the board's); `grown_of(weight)`: the day without its fast, which the feed is
    credited by (None: the same day, no fast reaches it). A fast never changes what the fish grew from what they ate:
    whether a plan is open, done, cancelled, moved or entered late, the estimate is the same (the coordinator's decision
    after review 4 of core-fixes-2, M1). `now`: the moment the day is read at (ShareDay.stopped). `had`: the share of the
    day's ration its fish had before these feedings, in units they have left (order.py)."""
    start_g = track.grams / fish
    start = basis_of(start_g)
    result = ShareDay(None, fish, measured_g, last_weighed, start_g, start_g, track.measured_on, 0, start, start,
                      track.grams, now=now, capped_start_g=track.capped / fish)
    # the day without its fast, which the credit is capped by: the estimate's, and the threshold's (REVIEW-06-08 M5)
    credited, capped, board = _Credit(had), _Credit(had), _Credit(start.of_the_day(had))
    for feeding, part in parts:
        basis = basis_of(track.grams / fish)
        grown = grown_of(track.grams / fish) if grown_of is not None else basis
        result.fed_kg += part
        result.fed_meals += feeding.meals or 1
        track.eaten_kg += part
        if grown.fcr is None:
            result.blind_kg += part
            if not grown.cleaner_fish:      # cleaner fish without a table of their own are not modelled: no gap
                track.blind_days.add(day)
                track.feedings.add(feeding.id)
            continue
        given = feeding.meals or 1
        # Q4: never growth above the ration where it caps it (a measured or a profile's temperature), and outside the
        # table never above the nearest column's (8-G1): Basis.credit_sfr_pct
        credit = credited.take(part, given, grown.credit_sfr_pct, track.grams / 1000, grown.meals)
        if grown.fed_outside_table:
            result.outside_kg += part
            result.outside_at = grown.nearest.temperature_c
            result.outside_feedings.append(feeding.id)
            track.outside_days.add(day)
            track.feedings.add(feeding.id)
        # the threshold's estimate, read at its own weight, never above the day's ration at any temperature
        held = grown if track.capped == track.grams else (grown_of or basis_of)(track.capped / fish)
        if held.fcr is not None:
            held_credit = capped.take(part, given, held.threshold_sfr_pct, track.capped / 1000, held.meals)
            track.capped += growth.step(held_credit * 1000, held.fcr, held.uneaten_pct).growth
            if held_credit < credit and grown.at_stand_in:
                track.capped_days.add(day)      # feed above the ration at a stand-in: the pages count it, density not
                track.feedings.add(feeding.id)
        if basis.has_ration:              # the board's meals and portions: the day as asked, a fast's share included
            board.count(given, basis.meals, basis.ration_kg(track.grams / 1000))
        result.credited_kg += credit
        track.grams += growth.step(credit * 1000, grown.fcr, grown.uneaten_pct).growth
        track.feed_kg += part
        # what the feed given was expected to grow: Σ feed ÷ this is the interval's expected FCR on feed given (the
        # economic one), which is what a weighing's realised FCR, also on feed given, is compared with
        track.feed_per_fcr += growth.step(part, grown.fcr, grown.uneaten_pct).growth
    result.given, result.portions_kg = board.share, board.portions
    result.grams = track.grams
    result.fed_since_kg = track.feed_kg
    result.end_g = track.grams / fish
    result.capped_end_g = track.capped / fish
    result.capped_days = len(track.capped_days)
    result.end = basis_of(result.end_g)
    result.blind_days, result.blind_on = len(track.blind_days), tuple(sorted(track.blind_days))
    result.outside_days = len(track.outside_days)
    return result


def _within(weight_g, fish, parts, grown_of, had=Fraction(0)):
    """[kg] of each (feeding, kg) of `parts` that `fish` fish of `weight_g` take within their day's ration, meal by meal,
    at any temperature (Basis.threshold_sfr_pct), `had` of it eaten already; None without an expected FCR to grow by."""
    grams, credit, found = weight_g * fish, _Credit(had), []
    for feeding, kilos in parts:
        basis = grown_of(grams / fish)
        if basis.fcr is None:
            return None
        taken = credit.take(kilos, feeding.meals or 1, basis.threshold_sfr_pct, grams / 1000, basis.meals)
        grams += growth.step(taken * 1000, basis.fcr, basis.uneaten_pct).growth
        found.append(taken)
    return found


@dataclass
class _Line:
    """A batch's feed of a day in a unit, from the end of the unit's day to that of the whole day (Projector.end_day):
    `share`, its fold.Share there at the end of the day (None: it left that day); `parts`, [(feeding, kg)] of the unit's
    feedings split to it; how its ration reads, `basis_of(weight)` as the day is asked and `grown_of` without its fast
    (`feed`). Where fish changed unit that day (Projector._share_out): `left`, those that left it (order.Left); `own`, what
    of `parts` its fish there ate; `gone_kg`, what the rest counts in the unit's calculated ration; `had`, the share of the
    day its fish had elsewhere before their own meals, `had_elsewhere` in all."""
    unit_id: object
    batch_id: object
    share: object
    parts: list
    basis_of: object
    grown_of: object
    fed_fish: int = 0
    left: Left = None
    own: list = None
    taken: list = None
    gone_kg: Decimal = ZERO
    shown_of: object = None            # `grown_of` as the person looking may read it (Projector.shown), on a day asked
    had: Fraction = Fraction(0)
    had_elsewhere: Fraction = Fraction(0)
    start: tuple = None                # its average before any of the day's feed, at the two estimates
    elsewhere: list = field(default_factory=list)       # [(unit id, ShareDay of its fish that ate there, their number)]

    @property
    def key(self):
        return (self.unit_id, self.batch_id)

    def grown(self, weight_g):
        """The basis the feed is credited by: the day without its fast."""
        return (self.grown_of or self.basis_of)(weight_g)

    def day_kg(self, weight_g, fish):
        """The day's ration of `fish` of its fish weighing `weight_g`, without a fast; 0 without one."""
        basis = self.grown(weight_g)
        return weight_g * fish / 1000 * basis.threshold_sfr_pct / HUNDRED if basis.fcr is not None else ZERO

    def ate_elsewhere(self, unit_id, ate, fish, had):
        """`fish` of its fish had the share `had` of their day in `unit_id`, before they came (`ate`: their ShareDay)."""
        self.elsewhere.append((unit_id, ate, fish))
        self.had_elsewhere = min(Fraction(1), self.had_elsewhere + Fraction(fish * had) / self.share.count)

    def fed(self, track, day, now, names):
        """Its ShareDay, its feed credited to `track`."""
        share = self.share
        result = feed(track, share.count, share.avg_weight_g, share.last_weighed, day,
                      self.parts if self.own is None else self.own, self.basis_of, now, self.grown_of, self.had)
        result.batch_id, result.as_stocked, result.start_fish = self.batch_id, share.as_stocked, self.fed_fish
        result.sample, result.eaten_kg = share.sample, track.eaten_kg
        if self.elsewhere:
            result.start_g, result.capped_start_g = self.start
            result.start = self.basis_of(result.start_g)
            result.given = min(Fraction(1), result.given + result.end.of_the_day(self.had_elsewhere - self.had))
            meals = ZERO
            for _unit_id, ate, fish in self.elsewhere:
                result.fed_kg += ate.fed_kg
                result.credited_kg += ate.credited_kg
                result.blind_kg += ate.blind_kg
                result.outside_kg += ate.outside_kg
                result.outside_at = result.outside_at if ate.outside_at is None else ate.outside_at
                meals += ate.fed_meals * fish / share.count
            result.elsewhere = tuple((unit_id, ate.fed_kg) for unit_id, ate, _fish in self.elsewhere)
            result.names = names
            # the meals they had elsewhere, up to the plan: a count of meals, not of the records of two units
            result.fed_meals += min(round(meals), max(0, (result.planned_meals or round(meals)) - result.fed_meals))
        if self.shown_of is not None and not _reads_alike(self.shown_of(result.end_g), self.grown(result.end_g)):
            # the ration they read is another than the one the feed was credited by: what was over that one is not said
            result.credited_kg, result.outside_kg = result.fed_kg - result.blind_kg, ZERO
        return result


def _reads_alike(one, other):
    """Whether two ration.Basis of the same fish rest on the same assignment and give the same ration."""
    return ((one.assignment and one.assignment.pk) == (other.assignment and other.assignment.pk) and one.sfr == other.sfr
            and one.nearest == other.nearest)


class Projector:
    """The estimate of every batch in every unit, kept along the feeding walk (farm/feeding/fold.py, `projector`):
    the walk calls `line` after each stock line, `weighed` at each weighing point and, at the end of each day it reads, `day`
    for each unit and `end_day` once. `asked`: the (unit id, day) pairs whose UnitDay is kept (`days`); the corrections are kept per batch in a
    unit, oldest first."""

    def __init__(self, policy, asked=(), now=None, names=None, shown=None):
        self.policy = policy      # what the feed is credited by: every row, whoever looks (farm.feeding.read.project)
        self.shown = shown        # the policy of the rows the person looking may read, where some are hidden from them:
        #                           the ration an asked day says; None: the same one
        self.asked = set(asked)
        self.now = now            # the moment the days are read at (ShareDay.stopped)
        self.names = names or {}  # unit id -> its name to the person (ShareDay.elsewhere_said)
        self.tracks = {}          # (unit id, batch id) -> Track
        self.moved = {}           # (operation id, pair) -> Track of the fish a plain transfer moves
        self.moves = Moves()      # where the fish that left a unit on the day being folded are (order.py)
        self.ended = []           # (unit id, whether its day is asked, its feedings, its _Lines) of the day being ended
        self.estimates = {}       # (unit id, batch id) -> (estimated average, Track) before a weighing
        self.days = {}            # (unit id, day) -> UnitDay
        self.corrections = {}     # (unit id, batch id) -> [Correction]
        self.outside = set()      # the ids of the feedings credited at the table's nearest column (8-G1)
        self.cleaner = set()      # the batches of a cleaner-fish species seen

    # ---- the stock lines --------------------------------------------------------------------------
    def line(self, line, share, grams):
        key = (line.unit_id, line.batch_id)
        k = line.count_delta
        if line.uncounted:
            return
        track = self.tracks.get(key)
        if line.cleaner:
            self.cleaner.add(line.batch_id)
        if line.kind == MovementKind.WEIGHING:
            if track is not None:
                self.estimates[key] = (track.grams / share.count, line.avg_weight_g, share.count, track)
            self.tracks[key] = Track(share.grams, line.op.date)
        elif k < 0:
            before = share.count - k
            if line.avg_weight_g is not None:
                out = held = -k * line.avg_weight_g    # graded fish leave at their measured weight
            elif not share.count:
                out, held = track.grams, track.capped  # the last fish take the whole estimate
            else:
                out = track.grams * -k / before        # at the estimate's own average
                held = track.capped * -k / before
            if line.kind == MovementKind.TRANSFER_OUT:
                self.moved[(line.op.id, line.pair)] = track.part(out, Decimal(-k) / before, held)
            self.moves.line(line, share.count, out, held)
            track.grams = track.grams - out if share.count else ZERO
            track.capped = track.capped - held if share.count else ZERO
            track.eaten_kg = track.eaten_kg * share.count / before
        else:
            if line.kind == MovementKind.TRANSFER_IN:
                self.moves.line(line, share.count)
            if line.kind == MovementKind.TRANSFER_IN and line.op.kind != OperationKind.GRADING:
                incoming = self.moved[(line.op.id, line.pair)]
            elif line.kind in (MovementKind.INPUT, MovementKind.TRANSFER_IN):
                incoming = Track(grams, line.op.date)  # stocked or graded fish: as measured
            else:
                incoming = track.part(track.grams * k / (share.count - k), Decimal(0),
                                      track.capped * k / (share.count - k))
            if track is None or share.count == k:
                self.tracks[key] = incoming            # the batch had no fish here
            else:
                track.merge(incoming)

    def weighed(self, key, stay, point):
        """A weighing point of a stay was just added: keep the correction it makes, with the realised bFCR since the
        stay's previous measured point."""
        estimate = self.estimates.pop(key, None)
        if estimate is None or point.kind != PointKind.WEIGHING:
            return
        estimated, measured, fish, track = estimate
        previous = stay.points[-2] if len(stay.points) > 1 else None
        window = Window(previous, point, stay.fed_kg(previous.day, point.day)) if previous is not None else None
        self.corrections.setdefault(key, []).append(Correction(
            key[0], key[1], point.day, fish, estimated, measured, track.measured_on, track.expected_fcr,
            len(track.blind_days), window, outside_days=len(track.outside_days)))

    def end_op(self, op):
        self.moved.clear()
        self.moves.end_op(op)

    # ---- the days -----------------------------------------------------------------------------------
    def day(self, unit_id, day, shares, feedings, split, fed_fish=None):
        """The end of `day` in a unit with fish then, or fed that day: its batches' feed (`split`: feeding id -> {batch id:
        kg}) is kept until every unit of the day is known (`end_day`). `fed_fish`: {batch id: its fish the day's feed was
        given to} (fold.Day.fed_fish)."""
        asked = (unit_id, day) in self.asked
        ordered = sorted(feedings, key=lambda feeding: feeding.order)
        here = {batch_id: share for (unit, batch_id), share in shares.items() if unit == unit_id and share.count}
        fed = {batch_id: None for feeding in ordered for batch_id in split.get(feeding.id, ())}
        lines = []
        for batch_id in {**here, **fed}:
            parts = [(feeding, split[feeding.id][batch_id]) for feeding in ordered
                     if batch_id in split.get(feeding.id, ())]
            if parts or asked:
                lines.append(self._line(unit_id, batch_id, day, here.get(batch_id), here or fed, parts,
                                        (fed_fish or {}).get(batch_id, 0)))
        self.ended.append((unit_id, asked and bool(lines), ordered, lines))

    def _line(self, unit_id, batch_id, day, share, beside, parts=(), fed_fish=0):
        """The _Line of a batch in a unit on `day`, `beside` the batches there (its own too)."""
        # Cleaner fish are exempt from a missing table only beside production fish (ration.Policy.basis).
        basis = partial(self.policy.basis, unit_id, batch_id, day,
                        beside=any(batch not in self.cleaner for batch in beside))
        # a day a fast reaches credits its feed as without the fast (`feed`): that basis too, only then
        fasted = self.policy.fasting is not None and self.policy.fasting(unit_id, day) is not None
        line = _Line(unit_id, batch_id, share, list(parts), basis, partial(basis, fasts=False) if fasted else None, fed_fish)
        if self.shown is not None and (unit_id, day) in self.asked:
            line.grown_of = partial(basis, fasts=False)
            line.basis_of = partial(self.shown.basis, unit_id, batch_id, day, beside=basis.keywords['beside'])
            line.shown_of = partial(line.basis_of, fasts=False)
        return line

    def end_day(self, day, shares):
        """The end of `day` in every unit: whose the day's feed was where fish changed unit (farm/feeding/order.py, the
        rule and its limit), each batch's feed credited to its estimate, and the UnitDays asked for. `shares`: every
        share of the fold."""
        ended, self.ended = self.ended, []
        if self.moves.on == day and self.moves.weights:
            self._share_out(day, [line for _unit_id, _asked, _feedings, lines in ended for line in lines], shares)
        for unit_id, asked, feedings, lines in ended:
            found = []
            for line in lines:
                if line.share is None:
                    continue
                track = self.tracks[line.key]
                share_day = line.fed(track, day, self.now, self.names)
                if asked:
                    share_day.counted_feedings = frozenset(track.feedings)
                self.outside.update(share_day.outside_feedings)
                found.append(share_day)
            if asked:
                self.days[(unit_id, day)] = UnitDay(unit_id, day, found, feedings, frozenset(self.cleaner),
                                                    {line.batch_id: line.gone_kg for line in lines if line.left})

    def _share_out(self, day, lines, shares):
        """The rule of farm/feeding/order.py on the lines of a day fish left a unit on: gives each line what its own fish
        ate (`own`) and what they had elsewhere, and credits the fish that left where they are now. In one order of the units,
        whatever days are asked for."""
        lines = sorted(lines, key=lambda line: (str(line.unit_id), str(line.batch_id)))
        self.at = {line.key: line for line in lines}
        self.stands = lambda key: self._line(*key, day, shares[key], [batch_id for (unit_id, batch_id), share in shares.items()
                                                                       if unit_id == key[0] and share.count])
        self.unfed = {key: Decimal(share.count) for key, share in shares.items() if share.count}
        for line in lines:
            line.left = self.moves.left(line.unit_id, line.batch_id, day)
            if line.share is not None:
                track = self.tracks[line.key]
                line.start = track.grams / line.share.count, track.capped / line.share.count
        fed = [line for line in lines if line.parts]
        for line in fed:                                # 1. the units the batch left entirely: its feed went with it
            if line.share is None and line.left:
                self._carry(line, line.parts, self._eaters(line.left), day)
        staying = [line for line in fed if line.share is not None]
        for line in staying:                            # 2. of each unit's feed, its own fish's, up to their ration
            line.had, fish = line.had_elsewhere, line.share.count
            line.taken = _within(self.tracks[line.key].grams / fish, fish, line.parts, line.grown, line.had)
            full = line.day_kg(self.tracks[line.key].grams / fish, fish)
            if line.taken is not None and full:
                self.unfed[line.key] = max(ZERO, self.unfed[line.key] - fish * sum(line.taken, ZERO) / full)
        for line in staying:                            # 3. the rest: to the fish that left, up to theirs; then to all
            if not line.left:
                continue
            fish, by_number = line.share.count, line.taken is None
            ate = dict(line.left.now) if by_number else self._eaters(line.left, always=False)
            eaters = sum(ate.values(), ZERO) + line.left.gone
            if not eaters:
                continue
            if by_number:
                line.own = [(feeding, kilos * fish / (fish + eaters)) for feeding, kilos in line.parts]
            else:
                over = [(feeding, kilos - own) for (feeding, kilos), own in zip(line.parts, line.taken)]
                theirs = _within(line.left.weight_g, eaters, over, line.grown) or [ZERO] * len(over)
                line.own = [(feeding, own + (rest - their) * fish / (fish + eaters))
                            for (feeding, rest), own, their in zip(over, line.taken, theirs)]
            self._carry(line, [(feeding, kilos - own) for (feeding, kilos), (_feeding, own) in zip(line.parts, line.own)
                               if kilos > own], ate, day)

    def _eaters(self, left, always=True):
        """{(unit, batch): fish} of the fish that left (order.Left) who may still eat of the feed they left: those that have
        not had their ration where they are now; with `always`, all of them when none is left to eat (the feed was eaten)."""
        ate = {key: min(fish, self.unfed[key]) for key, fish in left.now.items()}
        return dict(left.now) if always and not left.gone and not any(ate.values()) else ate

    def _carry(self, line, parts, ate, day):
        """The feed `parts` of a line's unit eaten by fish that left it, `ate` where they are now and `line.left.gone` that
        left the farm, shared by number: credited to the estimate of the batch where they are, by the table and the
        temperature of the unit they ate in, as `feed` credits any."""
        left = line.left
        eaters, total = sum(ate.values(), ZERO) + left.gone, sum((kilos for _feeding, kilos in parts), ZERO)
        asked = line.basis_of(left.weight_g)
        line.gone_kg = min(total, asked.ration_kg(left.weight_g * eaters / 1000)) if asked.has_ration else None
        day_kg = line.day_kg(left.weight_g, eaters)
        for key, fish in ate.items():
            if not fish or not total:
                continue
            part, there = fish / eaters, self._there(key)
            theirs = Track(left.weight_g * fish, capped=left.capped_g * fish)
            ate_there = feed(theirs, fish, left.weight_g, None, day, [(feeding, kilos * part) for feeding, kilos in parts],
                             line.basis_of, grown_of=line.grown_of, had=Fraction(0 if self.unfed[key] else 1))
            self.tracks[key].gain(theirs, left.weight_g * fish, left.capped_g * fish)
            self.outside.update(ate_there.outside_feedings)
            # the share of their day: of the ration they ate by; without one, of the ration where they are now
            full = day_kg * part or there.day_kg(left.weight_g, fish)
            had = min(Decimal(1), total * part / full) if full else ZERO
            self.unfed[key] = max(ZERO, self.unfed[key] - fish * had)
            there.ate_elsewhere(line.unit_id, ate_there, fish, had)

    def _there(self, key):
        """The line of the batch and unit fish moved to; built when its day is neither asked nor fed, so that whose the feed
        was never depends on the days a page asks for."""
        if key not in self.at:
            self.at[key] = self.stands(key)
        return self.at[key]
