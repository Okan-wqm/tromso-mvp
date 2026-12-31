"""Whether a unit is expected to hold, on a plan's day, the fish or the kilos a planned harvest or transport is for: asked
when it is not (a zero too many, or two plans for the same fish), never refused, since the book may be the wrong one. The
person's answer is the fingerprint of the words they were shown, and those words stay in the plan's log entry, which is
then critical (forms/harvest.py, resources/harvest_plan.py).

- The fish: the batch's in the unit by the book now, with those other open transports bring by that day, less those the
  unit's other open plans take, on whatever day (a plan for later is left without its fish by one before it). A plan that
  gives no number, is overdue or has no destination yet is not counted, and said, as in the plan ahead
  (forecast.not_counted). Deaths until then are not counted either: a plan for every fish there is asks nothing.
- The kilos: those fish at the average the plan ahead gives the day (forecast.plan), never today's. Where it gives none, or
  the fish were last measured longer ago than the farm says to weigh again (core.platform.weigh_days), the kilos are not
  judged: `unchecked` says so once the plan is saved.

Read as whoever is looking: a sealed trial's plan is not told by its fish."""
from dataclasses import dataclass
from decimal import Decimal

from django.db.models import Q
from django.utils.translation import gettext as _, gettext_noop

from core import audit, platform, sealing
from farm.feeding import read as feeding_read
from farm.models import HandlingPlanItem, StockMovement
from farm.models.harvest import OPEN_PLANS, PlanKind
from farm.stock import read as stock_read
from farm.stock.dates import local_today, shown_date
from farm.templatetags.stock import fish as fish_text, grams, kilos, weighed_said

from . import forecast

ZERO = Decimal(0)
# What anybody may read of an acknowledgement whose words count plans that are hidden from them.
NEUTRAL = gettext_noop('The plan is for more than its unit is expected to hold on the day.')


@dataclass(frozen=True)
class Expected:
    """What the unit is expected to hold for `plan` on its day."""
    plan: HandlingPlanItem
    book: int                       # the batch's fish in the unit now
    arriving: Decimal = ZERO        # those other open transports bring by the day
    leaving: Decimal = ZERO         # those the unit's other open plans take
    not_counted: tuple = ()         # why the others of its plans are left out, in words
    weight_g: Decimal = None        # their average on the day; None: not known (`unchecked`)
    measured: str = ''              # when their average was measured, in words
    unchecked: str = ''             # why the plan's kilos are not judged ('' when they are, or none are given)

    @property
    def fish(self):
        return max(self.book + self.arriving - self.leaving, ZERO)

    @property
    def kg(self):
        return None if self.weight_g is None else self.fish * self.weight_g / 1000

    @property
    def asked(self):
        """What to ask before the plan is saved, in words; '' when it is for no more than the unit is expected to hold. The
        kilos are asked about only when the number of fish is not: too many fish are too many kilos too."""
        plan, words = self.plan, {'unit': self.plan.unit.code, 'batch': self.plan.batch.code,
                                  'date': shown_date(self.plan.date)}
        if plan.planned_count and plan.planned_count > self.fish:
            said = _('The plan is for %(asked)s fish; %(unit)s is expected to have %(left)s fish of %(batch)s for it on '
                     '%(date)s.') % {**words, 'asked': fish_text(plan.planned_count), 'left': fish_text(self.fish)}
        elif plan.planned_kg and self.kg is not None and _shown_kg(plan.planned_kg) > _shown_kg(self.kg):
            said = _('The plan is for %(asked)s; %(unit)s is expected to have %(left)s of %(batch)s for it on %(date)s: '
                     '%(fish)s fish at an estimated %(weight)s (%(measured)s).') % {
                **words, 'asked': kilos(plan.planned_kg), 'left': kilos(self.kg), 'fish': fish_text(self.fish),
                'weight': grams(self.weight_g), 'measured': self.measured}
        else:
            return ''
        parts = [said]
        if self.arriving or self.leaving:
            parts.append(_('In the book now: %(book)s fish; planned to arrive: %(arriving)s; in the unit’s other open '
                           'plans: %(leaving)s.') % {'book': fish_text(self.book), 'arriving': fish_text(self.arriving),
                                                     'leaving': fish_text(self.leaving)})
        return ' '.join([*parts, *self.not_counted,
                         _('Deaths until then are not counted. Check the number and the unit’s other plans.')])


def _shown_kg(value):
    """Kilos as they are printed: a difference nobody could see is not asked about."""
    return round(Decimal(value), 2 if value < 10 else 0)


def _fish_of(plan, weight_g):
    """The fish `plan` is for: its number, else its kilos at the average of the day; None when neither can be known."""
    if plan.planned_count:
        return Decimal(plan.planned_count)
    return plan.planned_kg * 1000 / weight_g if plan.planned_kg and weight_g else None


def expected(plan):
    """The Expected of `plan` (saved or not: a HandlingPlanItem with its unit, batch and day). None when there is nothing to
    judge: it is done, cancelled or its day has passed, it gives neither fish nor kilos, or the unit's fish are not the
    reader's to see."""
    unit, batch, today = plan.unit, plan.batch, local_today(plan.unit)
    if not plan.is_open or plan.date < today or not (plan.planned_count or plan.planned_kg):
        return None
    if sealing.hidden_places(StockMovement, [(unit.pk, today)]):
        return None
    stock = stock_read.stock_of([unit]).get(unit.pk)
    share = next((each for each in (feeding_read.own_shares(stock) if stock is not None else ())
                  if each.batch.pk == batch.pk), None)
    others = list(HandlingPlanItem.objects.filter(OPEN_PLANS, Q(unit=unit) | Q(
        destination_unit=unit, kind=PlanKind.TRANSPORT, date__range=(today, plan.date)), batch=batch)
        .exclude(pk=plan.pk).order_by('date', 'created_at'))
    # the words count them, so they are read again by nobody for a reader of the log who may not see one (core.audit.sealed)
    sealing.name(HandlingPlanItem, [other.pk for other in others])
    weight_g, measured, unchecked = None, '', ''
    if share is not None and (plan.planned_kg or any(other.planned_count is None for other in others)):
        weight_g, unchecked = _weight_on(unit, share, plan.date, today)
        measured = weighed_said(share)
    arriving, leaving, left_out = ZERO, ZERO, []
    for other in others:
        count = _fish_of(other, weight_g)
        if other.unit_id != unit.pk:
            arriving += count or ZERO
            if count is None:
                left_out.append(_('The transport to %(unit)s planned for %(date)s gives no number of fish: those it brings are '
                                  'not counted.') % {'unit': unit.code, 'date': shown_date(other.date)})
        elif (why := forecast.not_counted(other, today, count is not None)):
            left_out.append(why)
        else:
            leaving += count
    return Expected(plan, share.count if share is not None else 0, arriving, leaving, tuple(left_out), weight_g, measured,
                    unchecked if plan.planned_kg else '')


def _weight_on(unit, share, day, today):
    """(the average the batch is expected to have on `day`, '') or (None, why it is not known)."""
    words = {'batch': share.batch.code, 'unit': unit.code, 'date': shown_date(day)}
    if share.last_weighed is None or feeding_read.drift(today, share.last_weighed) == 'now':
        return None, _('The plan’s kilos were not checked: the average of %(batch)s in %(unit)s was last measured too long '
                       'ago (%(measured)s). Weigh a sample to know what the unit holds.') % {
            **words, 'measured': weighed_said(share)}
    days, weight_g = (day - today).days, None
    if days < platform.plan_horizon_days():
        ahead = forecast.plan(unit, share, None, horizon_days=days + 1, staying=True)       # today is its first day
        if ahead is not None:
            weight_g = ahead.forecast.weight_on(day)
    if weight_g is None:
        return None, _('The plan’s kilos were not checked: the feeding protocols give no expected weight of %(batch)s in '
                       '%(unit)s on %(date)s.') % words
    return Decimal(weight_g), ''


def acknowledged(plan):
    """What the log keeps of a plan saved although it was asked about: the words as the person read them, and those anybody
    may read (core.audit.sealed)."""
    def say():
        found = expected(plan)
        return found.asked if found is not None and found.asked else _(NEUTRAL)
    return audit.sealed(say)
