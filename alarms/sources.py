"""What holds an alarm, read from the judges that already exist (never judged a second way here):

- the sensor alarm rules: sensors/alarms.py `evaluate` keeps an AlarmEvent per rule and channel; each event gets its
  Alarm when it opens and its clearance when it closes (`sensor_events`);
- the deaths in a unit: farm/stock/raised.py judges them from the stock ledger by the farm's own limits (`deaths`): raised is a
  warning and critical a critical alarm, each its own subject of the unit, and they end when the judge says so: the days have
  passed, or a record was corrected or voided;
- the water limits: farm/water/read.py `unit_water` judges every live unit's water (its middle point's, with its other
  own points and its system standing in, the worst fresh value deciding) by the species' limits (`water`). A unit's
  parameter has two levels, each its own alarm subject (ISA-18.2 L and LL): warning holds while the value is judged
  warning or critical, critical while it is judged critical. A level is raised once its condition has held for its
  severity's on-delay, counted from the first offending value's time (the pass's, for a value stamped ahead of the
  clock: `seen_at`); it clears once a fresh value is clear of it even
  moved by the parameter's deadband toward danger, for the severity's off-delay (alarms.rules: the user's rows). A value
  that only goes stale never clears it (an alarm does not end by going blind); a unit with no fish or no limit any more
  clears it at once (structural). The timers are the subjects' rows (AlarmSubjectState), so a restart loses none.
  WHICH VALUE CAN END A LEVEL (the verification of FIX3, F3-1 and F3-7; one rule, `clear_evidence` over the row's
  `own_held`). The unit's own value is one measured at the unit's own points; another value is one of the rest of its
  water: its system's loop standing in for it (read.latest), or another fresh value that judged it worse
  (read.worst_fresh, `worse`).
  A level remembers whether the unit's own value held it (`own_held`: set while its own value holds it, forgotten once
  its own value is judged clear of it, or when no alarm is open and nothing holds).
  - Raised by the unit's own value: only the unit's own evidence ends it. An own full sample clear of it (newer than
    the last bad value, and every other fresh value clear too) ends it "returned"; an own sample that gives no value (a
    TAN without its pH), another point's OK value, nothing new, or the bad sample voided (an older value newest again,
    defect 4) end nothing: the unit's own NH₃ is not known to be over.
  - Raised by another value (its own value clear or value-less): the values that judge it end it. Another point's newer
    OK value ends it "returned" when its own value is clear or value-less (F3-1); an own full OK sample ends it only
    when the other values are clear too (worst_fresh keeps a fresh bad one); an own value-less sample changes nothing;
    nothing new ends nothing; the bad sample voided ends it only where a value taken after it is clear (an older value
    newest again is no evidence, defect 4).
  - Either way: another bad value holds it (worst_fresh); a refused value is never evidence; a value that only goes
    stale never ends it; the limit removed or no fish end it with that cause (`_unjudged`).
  - The unit's own bad value gone stale while its system's value stands in (decision of 2026-11-19 on F3-9): the reading
    keeps that status (read.last_own), so the page, the card and the level agree, and all say "last own value …, no
    recent data: measure this unit"; only the unit's own fresh value ends it.
Where an alarm is (its site, its production department) is set when it opens, for the recipient rules.

WHAT AN ALARM SAYS is a sentence of parts (core.sentences), never words put together here in one language: every producer
below builds it with `say`, the place first, then what is wrong, then how bad (a message cut short keeps its tank). The
alarm keeps the parts (`Alarm.words`, and its `summary` in English at rest), and each page and each message says them in
its reader's language (`Alarm.said`). A value that is not to be said is not among the parts (`_kept_back`)."""
import logging
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from functools import partial

from django.db import transaction
from django.db.models import Q
from django.utils.translation import gettext_lazy as _, pgettext_lazy

from core import audit, elapsed, platform, sealing
from core.sentences import joined, say, small
from farm.models import SamplingPoint, Tank, WaterLimit
from farm.stock import raised, read as stock_read
from farm.templatetags.water import figure_of
from farm.models.water_point import site_of
from farm.water import judge as water_judge, messages as water_messages, parameters, read as water_read
from farm.water.read import LIMITED, OXYGEN
from farm.water.evaluate import ALERTS, RANK, Status, judge, judge_range, worst
from sensors import alarms as sensor_alarms, clock as sensor_clock, quantities
from sensors.models import AlarmEvent, AlarmKind, Binding, Channel, Device
from sensors.models.alarm import THRESHOLD_KINDS

from . import clock, services
from .place import UNIT, UNIT_PREFIXES, bound, names_unit, of_alarm, unit_of_key, unit_subject, water_key, water_key_parts
from .routing import NO_CHANNEL, NO_RULES, QUEUES_REPAIRED, TO_OVERSEERS, UNREACHED
from .models import OPEN, Alarm, AlarmSubjectState, ClearCause, Severity, Source

logger = logging.getLogger(__name__)
# A place, and what is wrong there; nothing of it is a word, so no language writes it otherwise.
PLACED = '%(place)s: %(what)s'


# ---- the sensor rules ------------------------------------------------------------------------------------------------
def _department_of(channel, at):
    """The production department of the place the channel was bound to at `at`, or None."""
    return _department_at(Binding.all_objects.filter(channel=channel, valid_from__lte=at)
                          .filter(Q(valid_to__isnull=True) | Q(valid_to__gt=at))
                          .select_related(*sensor_alarms.PLACE_RELATED).first())


def _department_at(binding):
    """The production department of the place a binding holds its channel at (None without one), from the binding with
    its place loaded (sensors.alarms.PLACE_RELATED): no query of its own."""
    if binding is None:
        return None
    place = binding.point.owner if binding.point_id else binding.system or binding.equipment
    return getattr(place, 'production_department', None)


def _rule_said(event):
    """What a sensor rule's event is about, in words a person at the tank can act on (its message is only these, where,
    and when it opened): the quantity with its unit, and for a threshold the value it opened with and the threshold. The
    rule's own name said "PROBE-1 › FLOW: Below"."""
    rule = event.rule
    quantity = quantities.get(rule.quantity_code).label
    if rule.kind not in THRESHOLD_KINDS or event.peak is None:
        return say('%(quantity)s: %(kind)s', quantity=quantity, kind=AlarmKind(rule.kind).label)
    said = {'quantity': quantity, 'value': Decimal(f'{event.peak:g}'), 'threshold': Decimal(f'{rule.threshold:g}')}
    if rule.kind == AlarmKind.RATE:
        return say(_('%(quantity)s: %(value)s, changed by more than %(threshold)s in %(seconds)d s'), seconds=rule.for_s,
                   **said)
    return say(_('%(quantity)s: %(value)s, above %(threshold)s') if rule.kind == AlarmKind.HIGH
               else _('%(quantity)s: %(value)s, below %(threshold)s'), **said)


def mirror(event):
    """The alarm of a sensor rule's event, opened at the event's moment where its channel's device is (and cleared at once
    when the event has closed already). It says the place its channel was bound to, what the rule found (`_rule_said`) and
    the channel ('S-01 › Middle · pH (NBS scale): No fresh value · PROBE-1 › PH'); of a system its site too: two sites may
    have a system of the same code, a unit's or an equipment's code is one. Of a channel bound nowhere, its device."""
    channel = Channel.all_objects.select_related('device__site').filter(channel_no=event.channel_no).first()
    with audit.source_language():
        found, binding = _rule_said(event), event.binding
        if binding is None:
            summary = say('%(device)s · %(what)s', what=found,
                          device=channel.device.code if channel is not None else f'#{event.channel_no}')
        else:
            place = f'{binding.target}, {binding.system.site.name}' if binding.system_id else _target_said(binding.target)
            summary = say('%(place)s · %(what)s · %(channel)s', place=place, what=found, channel=str(binding.channel))
    alarm = services.open_alarm(
        at=event.opened_at, severity=event.rule.severity, summary=summary,
        site=channel.device.site if channel is not None else None,
        production_department=_department_of(channel, event.opened_at) if channel is not None else None,
        source=Source.SENSOR_RULE, sensor_event=event, farm_wide=event.binding_id is None)
    if event.closed_at is not None:
        services.clear(alarm, event.closed_at, ClearCause.EVENT_CLOSED)
    return alarm


def sensor_events():
    """Mirrors the sensor rules' events: (alarms opened, alarms cleared). The events to mirror are read from their own
    queue (alarms.UnmirroredEvent, alarms 0026), the alarms to clear from the open ones (OPEN): never every event and
    every alarm ever recorded (review 3, M1). An event the queue still holds although its alarm is written (what
    alarms.W002 names) is passed over, never mirrored twice."""
    opened = cleared = 0
    for event in (AlarmEvent.objects.filter(unmirrored__isnull=False, alarm__isnull=True).select_related('rule')
                  .order_by('opened_at', 'pk')):
        mirror(event)
        opened += 1
        cleared += event.closed_at is not None
    for alarm in (Alarm.objects.filter(OPEN, source=Source.SENSOR_RULE, sensor_event__closed_at__isnull=False)
                  .select_related('sensor_event__rule')):
        services.clear_many([(alarm, alarm.sensor_event.closed_at, ClearCause.EVENT_CLOSED,
                              _rule_off(alarm.sensor_event.rule))])
        cleared += 1
    return opened, cleared


def _rule_off(rule):
    """{label: text} the clearance's log entry says of a rule switched off or deleted (its event closed because no pass
    visits it any more: sensors/alarms.py `close_switched_off`), in English at rest; None for an active rule."""
    if rule.is_active and not rule.is_deleted:
        return None
    with audit.source_language():
        said = {str(_('Alarm rule')): f'{rule} · {_("Deleted") if rule.is_deleted else _("Inactive")}'}
        if rule.off_reason:
            said[str(_('Why it is switched off'))] = rule.off_reason
        return said


# ---- an alarm still open when a trial begins or ends in its place ------------------------------------------------------
def hand_over(now, works):
    """An alarm is sealed by its place and the day it opened (alarms/sealing.py), so one still open when a trial's last day
    in the tank has passed would stay the trial's for ever: nobody of the farm told of it, no new one raised while it is
    open, the tank in everybody's care again. So an open alarm whose place is not the same work's today as on the day it
    opened ends here (`ClearCause.HANDED_OVER`) and is raised anew as of now, for the same subject with its timers, so it goes
    to whoever keeps the place now, from the first level on; and the same way round when a trial begins (the farm's ends,
    the trial's keepers are told). Whether the condition holds is not asked again: an alarm a value raised and nothing has
    ended since is open, whoever keeps the tank. What was measured during the trial is not said (`_kept_back`).
    `works`: the pass's core.sealing.PlaceWorks. Returns (raised anew, ended)."""
    if not works.any():
        return 0, 0
    alarms = Alarm.objects.filter(OPEN).filter(
        Q(sensor_event__isnull=True) | Q(sensor_event__closed_at__isnull=True)).select_related(
        'point__unit', 'point__system', 'unit', 'system', 'sensor_event__rule', 'sensor_event__binding')
    moved = [alarm for alarm in alarms if works.at(*of_alarm(alarm), alarm.opened_at) != works.at(*of_alarm(alarm), now)]
    if not moved:
        return 0, 0
    states = {state.open_alarm_id: state for state in AlarmSubjectState.objects.select_for_update(of=('self',))
              .filter(open_alarm__in=[alarm.pk for alarm in moved])}
    services.clear_many([(alarm, now, ClearCause.HANDED_OVER) for alarm in moved])
    for state in states.values():
        state.open_alarm = None
    services.save_states(list(states.values()), ['open_alarm', 'updated_at'])
    anew = []
    for alarm in moved:
        if alarm.sensor_event is not None:
            mirror(sensor_alarms.hand_over(alarm.sensor_event, now))
            continue
        spot = of_alarm(alarm)
        anew.append((states[alarm.pk].key if alarm.pk in states else '', {
            'at': now, 'severity': alarm.severity, 'source': alarm.source, 'point': alarm.point, 'device': alarm.device,
            'parameter': alarm.parameter, 'site': alarm.site, 'production_department': alarm.production_department,
            'place': spot, 'summary': (_still(alarm, states.get(alarm.pk)) if works.of_other(*spot, alarm.opened_at, now)
                                       else alarm.said)}))
    services.raise_many([(key, spec) for key, spec in anew if key])
    services.open_alarms([spec for key, spec in anew if not key])
    return len(moved), len(moved)


def _still(alarm, state):
    """What an alarm handed over from a trial says: its place, quantity and level without the value. An alarm of the alarm
    system that states a measured value's age or refusal says that one is missing; the others' texts hold no value."""
    if alarm.source == Source.SYSTEM and not (state is not None and any(
            part in (NO_FRESH_OXYGEN, VALUE_UNEVALUATED) for part in state.key.split(':'))):
        return alarm.said
    what = parameters.get(alarm.parameter).label
    if alarm.source == Source.SYSTEM:
        what = _without(alarm.parameter, state.key.endswith(NO_FRESH_OXYGEN))
    return _kept_back(_place_said(alarm.point, alarm.unit, alarm.system), what, alarm.severity)


# ---- the water limits ------------------------------------------------------------------------------------------------
# What each level holds on: the judgements that keep a unit's parameter at that level.
HOLDS = {Severity.WARNING: ALERTS, Severity.CRITICAL: (Status.CRITICAL,)}
UNJUDGED = (Status.NO_LIMIT, Status.NOT_MEASURED)


def measured(place, label, value, status):
    """'T-01 · Middle: pH (NBS scale) 5.50 (critical)': a measured value past a limit, where, and how bad."""
    return say('%(place)s: %(label)s %(value)s (%(status)s)', place=place, label=label, value=value, status=status)


def _summary(point, reading, unit=None):
    """'T-01 · Middle: pH (NBS scale) 5.50 (critical)' (`measured`): the value that decided the level and the point
    it was measured at (`Reading.worse`: another value of the unit's water judged worse than the one shown, audit UI-V2;
    a reading without a value of its own), never a healthy figure beside "critical". A refused one judged on its limits'
    basis says "at least" before it, as the page does; one whose status the unit's own stale value keeps says "last own
    value …, measure this unit" (read.last_own)."""
    shown = reading.worse or reading
    if reading.worse is not None:
        at = shown.point if isinstance(shown.point, SamplingPoint) else None
        point = at if at is None or not shown.sample.live or water_read.bound_at(shown) == at.pk else None
    with audit.source_language():
        status = small(Status(reading.judged).label)
        value = figure_of(shown)                         # a value judged past a bound says the decimals that prove it
        if shown.refused and shown.derived:                                     # its limits' basis alone (F3-5)
            value = say(_('at least %(value)s'), value=value)
        elif shown.bounds is not None and shown.bounds_why:
            # known only within bounds (an NH₃ whose salinity is not known): never its least as the value (R5-6)
            value = say('%(value)s (%(why)s)', value=say(_('at least %(value)s'), value=value),
                        why=water_messages.judged_within(shown.bounds, shown.parameter.decimals, 'mg/L'))
        through = shown.through
        if through is not None and (through.value is not None or through.bounds is not None):
            # judged in its other unit (read.Context.judge): its figure, or its range within bounds (reviews 3 and 4, nits)
            unit_said = 'mg/L' if through.code == parameters.OXYGEN_MG_L else '%'
            value = say('%(value)s (%(why)s)', value=value, why=(
                say('%(value)s %(unit)s', value=figure_of(through), unit=unit_said) if through.value is not None
                else water_messages.judged_within(through.bounds, through.parameter.decimals, unit_said)))
        if shown.may_be:
            status = water_messages.may_be_worse(shown.judged, shown.may_be, (shown.through or shown).bounds_for)
        if point is None:                       # its system's own probes, which hang at no point (M1)
            place = say(_('%(unit)s, from its system'), unit=unit.code)
        else:
            place = _place_said(point)
            if unit is not None and getattr(point, 'unit_id', None) != unit.pk:   # a unit without a point: its system's
                place = say(_('%(unit)s, from %(place)s'), unit=unit.code, place=place)
        said = measured(place, parameters.get(reading.code).label, value, status)
        if reading.last_own is not None:        # the unit's own stale value keeps the level (read.last_own, F3-9)
            said = joined('; ', [said, water_messages.last_own(reading.last_own)])
        return said


def _without(code, silent):
    """What the alarm system says of a value that is missing (`silent`) or refused, without its age or its figures."""
    with audit.source_language():
        return say(_('%(label)s: no recent data') if silent else _('%(label)s cannot be evaluated'),
                   label=parameters.get(code).label)


def _kept_back(where, what, severity):
    """An alarm's text where what was measured is confidential work's that is over there: its place, its quantity and its
    level, never the value: it is not among the parts the alarm keeps either."""
    with audit.source_language():
        return say(_('%(place)s: %(what)s, %(severity)s (what was measured during confidential work is not shown)'),
                   place=where, what=what, severity=small(Severity(severity).label))


def _place_said(point, unit=None, system=None):
    """'T-01 · Middle', or the unit's or the system's code without a point."""
    return point.named(' · ') if point is not None else (unit or system).code


def _target_said(target):
    """What a channel is bound to: a point ('T-01 › Middle'), a system or a piece of equipment."""
    return target.named() if isinstance(target, SamplingPoint) else str(target)


def _of_a_trial(reading, unit, now, works):
    """Whether a reading of the unit's water was measured in confidential work that is over there by `now`: an alarm
    opened now says neither it nor its moment."""
    return reading is not None and works.of_other(unit.pk, getattr(reading.point, 'system_id', None), reading.at, now)


def _level_said(point, reading, unit, severity, now, works):
    """`_summary`, or `_kept_back` where a value it would say was measured in confidential work that is over in the unit: the
    alarm of an open tank is everyone's who keeps it, the trial's values are not."""
    if any(_of_a_trial(each, unit, now, works) for each in (reading.worse or reading, reading.last_own)):
        return _kept_back(_place_said(point, unit), parameters.get(reading.code).label, severity)
    return _summary(point, reading, unit)


def _where(point):
    owner = point.owner
    return {'site': site_of(point), 'production_department': getattr(owner, 'production_department', None)}


def slot_of(code):
    """The quantity a code is: the dissolved oxygen is one, in mg/L or in % (read.OXYGEN); every other code its own."""
    return OXYGEN if code in parameters.SAME_QUANTITY else code


def levels_of(alarm):
    """What an alarm is a level of (a warning and a critical one), or None for one that has no levels: a unit's quantity
    (cross review F7: the unit, never the point that stood for it), or a device's clock. A water level's unit is its
    subject's (`water:unit:<unit>:...`), never its point's: a unit read at its system has its levels at the loop point or at
    none (review 5 of fresh-rule, M1). The alarm keeps that unit when it opens (alarms/place.py reads it from the subject's
    key: one reading of a key, review 3, S10)."""
    if alarm.source == Source.WATER_LIMIT:
        unit = alarm.unit_id or (alarm.point.unit_id if alarm.point_id else None)
        return ('water', str(unit) if unit else None, slot_of(alarm.parameter))
    if alarm.parameter == DEVICE_CLOCK:
        return 'clock', alarm.device_id
    if alarm.parameter == RAISED_MORTALITY:
        return RAISED_MORTALITY, alarm.unit_id
    return None


def decided(reading):
    """Whether a reading takes part in the limit levels: it has a value (a refused NH₃ judged on its limits' basis
    alone has one, farm/water/read.py `_ammonia_on_basis`), or another fresh value judged it (`Reading.worse`,
    read.worst_fresh): the judgement the water page shows is the one the alarm raises, never a lower one (the re-check
    of 2026-11-18, RC-2: a unit whose own NH₃ the core refused, judged critical by its loop's fresh sample on the page,
    had only the "cannot be evaluated" warning), or it has other fresh values of its water that take part in its status
    (`Reading.deciding`): its levels stay judged by them, so a level another value raised ends when that water
    recovers (the verification of FIX3, F3-1: T-02's own TAN without a pH, critical by its loop's sample, stayed
    critical after the loop's next sample was OK, while its page said "not measured")."""
    return reading.value is not None or reading.worse is not None or bool(known(reading))


def known(reading):
    """The values that take part in a value-less reading's status: its place's other fresh values that have one."""
    return [each for each in reading.deciding if each.value is not None]


def _slots(found):
    """{slot: the reading that decides it}: per quantity of a unit's water, its limited reading judged worst (`decided`
    ones only: a reading without a value and no other value of its water raises nothing here; a refused one is the
    alarm system's warning too, `_refused_subjects`)."""
    slots = {}
    for reading in found.readings.values():
        if reading.code in LIMITED and decided(reading):
            slot = slot_of(reading.code)
            if slot not in slots or RANK[reading.judged] < RANK[slots[slot].judged]:
                slots[slot] = reading
    if found.calculated is not None and found.calculated.value is not None:
        slots[found.calculated.code] = found.calculated
    return slots


def _moved(reading, rules):
    """The judgements of a reading's value moved by its parameter's deadband both ways, through its own rows: the value
    the limits judge (`Reading.judged_value`, unrounded where it was worked out; the audit of 2026-11-19, F3)."""
    band = rules.deadband(reading.code)
    if reading.bounds is not None and None not in reading.bounds:
        # Known only within bounds (an oxygen's other unit, read.Context._oxygen_within; an NH₃ whose salinity is not
        # known): the most severe judgement of every value it can be, the bounds moved outwards by the deadband
        # (evaluate.judge_range), so it clears only when every one of them is clear (review 3, R3-2). An NH₃ on its
        # basis alone (no high bound) is moved as the value it is at least, as it always was (review 4, R4-3).
        low, high = reading.bounds
        return [judge_range(None if low is None else low - band, None if high is None else high + band, row)[1]
                for row in reading.limits]
    value = reading.judged_value
    return [judge(moved, row) for row in reading.limits for moved in (value - band, value + band)]


def judged_clear(reading, rules):
    """The worst judgement of every value that takes part in `reading`'s status (the value A9 chose and the place's other
    fresh values, `Reading.deciding`, the worse one among them: alarm plan §2.1, cross review F2), each moved by its
    parameter's deadband both ways, through the same rows and the same judgement (evaluate.judge), and through its other
    oxygen unit where it was judged so: a level clears only when every one of them is clear even so. Never a second
    rule."""
    found = []
    for each in (each for each in (reading, *reading.deciding) if each.value is not None):
        found += _moved(each, rules) + (_moved(each.through, rules) if each.through is not None else [])
    return worst(found) if found else reading.judged


def seen_at(reading, now):
    """When a value counts as taken for an alarm's timers: its own time, or the pass's when it is stamped ahead of the
    server's clock (cross review F1). The read layer lets a value up to the ingest contract's hour ahead decide the status
    (farm/water/read.py worst_fresh), so its alarm runs from the moment the card shows it, never from a moment to come:
    a device whose clock is fast never delays or suppresses an alarm."""
    return min(reading.at, now)


def clear_evidence(reading, severity, rules, last_bad_at, now, own_held=False, unit_id=None):
    """Whether this pass's reading says the level is over: fresh, taken after the last value that held it (an older value
    that is the newest again, its bad successor voided or its probe taken out, says nothing new: alarm plan, defect 4),
    and clear of it by the deadband. Times are `seen_at`, the same clamp as the raise (a worked-out value's is its own
    time, through the judge's Record: read.record_of). A value the chemistry core refused
    to work out (`Reading.refused`: no value, or its limits' basis alone, a value the judged one is at least) says
    nothing of the level being over. A reading without a value of its own is judged by its water's other values
    (`known`), their newest the one taken after the last bad value. A level the unit's own value holds (`own_held`, the
    rule at the top: F3-7) takes the unit's own value as evidence and nothing else."""
    if own_held and not (reading.value is not None and own(reading, unit_id)):
        return False                    # raised by the unit's own value: only its own value says it is over
    decider = reading.worse or (reading if reading.value is not None else max(known(reading), key=lambda each: each.at,
                                                                              default=None))
    if decider is None:
        return False
    if reading.parameter.inputs:
        # A worked-out value: THE judge says whether its decider may end a level (farm/water/judge.py `clears`: evidence,
        # fresh now by ITS OWN freshness, measured strictly after the last bad value; a tie never clears), its Record
        # built by the one builder (read.record_of; review 6, M1, M2). A refused reading shown says nothing either.
        # The decider judged for the place's fish (a copy, `read.latest`): a value known within bounds is evidence
        # where that judgement is decided (review 4 of water-owner-keys, R4-1), as `_verdicts` builds it.
        return (not reading.refused and water_judge.clears(water_read.record_of(decider, now, decider.judged),
                                                           last_bad_at)
                and judged_clear(reading, rules) not in HOLDS[severity])
    return (reading.status != Status.STALE and not reading.refused and not reading.unevaluated
            and (last_bad_at is None or seen_at(decider, now) > last_bad_at)
            and judged_clear(reading, rules) not in HOLDS[severity])


@dataclass
class Step:
    """What a subject's row says after one pass: an alarm to raise (with what makes it), or one to clear (with why)."""
    raise_alarm: bool = False
    clear_cause: str = None


def advance(state, holds, clear_ok, bad_at, severity, rules, now, structural=False, on_delay=None):
    """One pass of a subject's lifecycle on its row (AlarmSubjectState), the one rule every subject follows: while its
    condition holds, the clear timer stops, the last bad value's time is kept and, without an open alarm, the on-delay runs
    from the first offending value's time (`bad_at`); once it is over, an open alarm clears after the off-delay while the
    evidence clears it (`clear_ok`), at once when the subject is no longer judged (`structural`). `on_delay`, when given,
    stands for the severity's (a device clock behind: its window). Returns the Step."""
    step = Step()
    if holds:
        state.clear_since = None
        state.last_bad_at = max(filter(None, (state.last_bad_at, bad_at)))
        if state.open_alarm_id is None:
            state.pending_since = state.pending_since or bad_at
            step.raise_alarm = elapsed.since(state.pending_since, now) >= (on_delay if on_delay is not None
                                                                           else rules.on_delay(severity))
        return step
    state.pending_since = None
    if state.open_alarm_id is None:
        return step
    if structural:
        step.clear_cause = ClearCause.STRUCTURAL
    elif clear_ok:
        # A clear time ahead of a clock set back since (ALM-4): the off-delay begins again, never skipped.
        state.clear_since = now if state.clear_since is None or elapsed.ahead(state.clear_since, now) else state.clear_since
        if now - state.clear_since >= rules.off_delay(severity):
            step.clear_cause = ClearCause.RETURNED
    else:
        state.clear_since = None
    return step


STATE_FIELDS = ['open_alarm', 'pending_since', 'clear_since', 'last_bad_at', 'own_held', 'updated_at']


def _states(keys):
    return {state.key: state for state in AlarmSubjectState.objects.select_for_update(of=('self',)).select_related(
        'open_alarm').filter(key__in=keys)}


def _snapshot(state):
    return state.open_alarm_id, state.pending_since, state.clear_since, state.last_bad_at, state.own_held


@dataclass
class Subject:
    """What one pass says of one alarm subject: whether its condition holds, whether the evidence clears it (a bool, or
    a function of the subject's row: its last bad value's time is in it), the time the on-delay runs from (`bad_at`), its severity, the alarm's spec when it is raised (`spec()`), and why it clears: `cause`
    when the evidence clears it, `structural` (a cause) when it is no longer judged at all."""
    key: str
    holds: bool
    clear_ok: bool
    bad_at: object
    severity: str
    spec: object
    cause: str = ClearCause.RETURNED
    structural: str = ''
    detail: object = None          # () -> {label: text} the clearance's log entry adds (what changed), or None
    on_delay: object = None        # a timedelta standing for the severity's on-delay (a device clock behind), or None
    note: object = None            # (row) -> None: what the subject remembers on its row this pass, before its evidence


def settle(subjects, now, rules):
    """Moves every subject one pass on its row (`advance`), set-based (alarm plan, defect 7): one read of the rows, and the
    alarms, clearances, log entries and rows written in one statement each. Returns (opened, cleared)."""
    states = _states([subject.key for subject in subjects])
    raises, clears, before = [], [], {}
    for subject in subjects:
        state = states.setdefault(subject.key, AlarmSubjectState(key=subject.key))
        before[subject.key] = _snapshot(state)
        if subject.note is not None:
            subject.note(state)
        clear_ok = subject.clear_ok(state) if callable(subject.clear_ok) else subject.clear_ok
        done = advance(state, subject.holds, clear_ok, subject.bad_at, subject.severity, rules, now,
                       structural=bool(subject.structural), on_delay=subject.on_delay)
        if done.raise_alarm:
            raises.append((subject.key, subject.spec()))
        elif done.clear_cause is not None:
            clears.append((state, subject.structural or subject.cause, subject.detail))
    services.clear_many([(state.open_alarm, now, cause, detail() if detail else None) for state, cause, detail in clears])
    for state, _cause, _detail in clears:
        state.open_alarm, state.clear_since, state.own_held = None, None, False
    for key, alarm in services.raise_many(raises).items():
        states[key].open_alarm, states[key].pending_since = alarm, None
    changed = [state for key, state in states.items() if key in before and _snapshot(state) != before[key]]
    services.save_states(changed, STATE_FIELDS)
    return len(raises), len(clears)


def _unreached(own=False):
    """The open critical alarms, not acknowledged, nobody was told of at their CURRENT level (the highest it has
    escalated to, 0 before any; review 3, S1), oldest first: an alarm on confidential work whose rules and keepers name
    nobody who may see it, an alarm no rule reaches, one told only to people since deactivated (audit of 2026-12-26,
    ALM-11). Once a channel is connected, only a notification on a connected channel counts (S3: one waiting on an
    unconnected channel reaches nobody); while none is, the alarm system says that alone (NO_CHANNEL) and this reads who
    was queued at all (review 4, R3), so it still shows a sealed alarm that reached nobody who may see it. The alarm
    saying so names none of them (they may be sealed). Read on a farm with no recipient rule too (S2): its Oversee
    holders are told. `own`: of the alarms that say so and their like (TO_OVERSEERS) instead, which nothing else says
    (`untold`): found by their subjects' rows, which hold the alarm open now, so a sending round (every few seconds) reads
    those few and never every open alarm."""
    from django.db.models import Exists, Max, OuterRef, Subquery
    from django.db.models.functions import Coalesce

    from .models import Acknowledgement, Escalation, Notification
    from .transports import connected_channels
    connected = connected_channels()
    with sealing.system('the alarm system supervises itself: the critical alarms told to nobody'):
        level = Coalesce(Subquery(Escalation.objects.filter(alarm=OuterRef('pk')).order_by().values('alarm')
                                  .annotate(top=Max('level')).values('top')[:1]), 0)
        told = Notification.objects.filter(alarm=OuterRef('pk'), level=OuterRef('current'), recipient__is_active=True)
        if connected:
            told = told.filter(channel__in=connected)
        about = Q(source=Source.SYSTEM, parameter__in=TO_OVERSEERS)
        if own:
            named = Q(*(Q(key__startswith=f'system:{name}') for name in TO_OVERSEERS), _connector=Q.OR)
            ids = list(AlarmSubjectState.objects.filter(named, open_alarm__isnull=False).values_list('open_alarm', flat=True))
            if not ids:
                return []
            about &= Q(pk__in=ids)
        return list(Alarm.objects.filter(OPEN, about if own else ~about, severity=Severity.CRITICAL)
                    .exclude(Exists(Acknowledgement.objects.filter(alarm=OuterRef('pk'))))
                    .annotate(current=level).exclude(Exists(told)).order_by('opened_at', 'id'))


def untold(rules, now):
    """The alarm system's own critical alarms about who it reached (TO_OVERSEERS) that told nobody themselves for longer
    than the escalation time: no rule names anyone and nobody holds Oversee, or their only people were deactivated. No
    alarm can say it, so the worker's row counts them with the undeliverable ones: the pages' notice, the health check
    and the dead man say it (audit of 2026-12-26, ALM-2). Only while a channel is connected: without one no alarm leaves
    the system, which its standing alarm (NO_CHANNEL) says."""
    from .transports import connected_channels
    if not connected_channels():
        return []
    since = now - rules.escalation_after(Severity.CRITICAL)
    return [alarm for alarm in _unreached(own=True) if alarm.opened_at < since or elapsed.ahead(alarm.opened_at, now)]


def _ended(prefix, subjects, now, severity, clear_ok=True):
    """A subject that no longer holds for each open alarm of the kind whose key begins with `prefix` and that no subject
    of the pass names any more: it ends "Restored" (while `clear_ok`)."""
    named = {subject.key for subject in subjects}
    return [Subject(key, False, clear_ok, now, severity, None, cause=ClearCause.RESTORED)
            for key in AlarmSubjectState.objects.filter(key__startswith=f'system:{prefix}', open_alarm__isnull=False)
            .values_list('key', flat=True) if key not in named]


def _each(kind, alarms, now):
    """One critical subject of the alarm system per alarm it is about, `system:<kind>:<alarm id>` ({alarm id: the text}),
    and the end of the ones it no longer names (the one subject the kind had for the whole farm before too): a second
    critical nobody hears of is a new alarm with its own messages, whatever became of the first one's (audit of
    2026-12-26, ALM-2: one subject for all stayed silent about every later one). Many at once reach a person as a flood
    (alarms/floods.py)."""
    subjects = [system_subject(f'{kind}:{pk}', True, Severity.CRITICAL, text, now, parameter=kind, farm_wide=True)
                for pk, text in alarms.items()]
    return subjects + _ended(kind, subjects, now, Severity.CRITICAL)


def system_subject(name, holds, severity, summary, now, *, parameter=None, where=None, bad_at=None, clear_ok=None,
                   place=None, farm_wide=False):
    """A subject of the alarm system itself (source 'system', subject `system:<name>`, the alarm's `parameter` what it is
    about, the name by default): raised while `holds`, restored once it no longer does, for the severity's off-delay.
    `where` ({site, production_department}) is set where one applies, so a site's recipient rules reach it
    (alarms/routing.py); without it the alarm is the whole farm's. `bad_at`: the time the on-delay runs from (the pass's
    by default); `clear_ok`: whether this pass may say it is over (by default whenever it does not hold; False where
    the pass could not look, so nothing ends blind).

    Where it is (landing review 2, N2): a unit's subject (`unit:<unit>:...`) is its unit's; any other states its `place`
    ((unit id, system id): the unit or system it names) or says it is `farm_wide` (about no unit). One that says
    neither is refused here, when the pass builds it, so a new producer that names a unit cannot open an alarm the seal
    has no path to."""
    parameter = parameter or name
    if not (place and any(place)) and not farm_wide and not names_unit(name):
        raise ValueError(f'The system subject {name!r} names no place: give its place, or say it is farm-wide.')
    return Subject(f'system:{name}', holds, not holds if clear_ok is None else clear_ok, bad_at or now, severity, lambda: {
        'at': now, 'severity': severity, 'summary': summary, 'source': Source.SYSTEM, 'parameter': parameter,
        'place': place, 'farm_wide': farm_wide, **(where or {})}, cause=ClearCause.RESTORED)


def _text(message, **values):
    """What an alarm of the alarm system says."""
    with audit.source_language():
        return say(message, **values)


SENSORS_FAILED = 'sensors_failed'
ALARM_RULES = 'alarm_rules'
UNIT_UNEVALUATED = 'unit_unevaluated'
STEP_FAILED = 'step_failed'
ALARMS_UNCHECKED = 'alarms_unchecked'
UNDELIVERABLE = 'notifications_undeliverable'
NO_WATER_POINT = 'no_water_point'
VALUE_UNEVALUATED = 'value_unevaluated'
NO_FRESH_OXYGEN = 'no_fresh_oxygen'
OXYGEN_PROBE_SILENT = 'oxygen_probe_silent'
LOOKS_SALTED = 'looks_salted'
RAISED_MORTALITY = 'raised_mortality'
# Every value the limits judge: each may come without a number for a stated reason (read.Reading.refused): a worked-out
# one the chemistry core refused (the NH₃), a sensor pH that could not be put on the NBS scale (the water-chemistry
# audit of 2026-11-19, F1 and its review's M1: it was silent), and any value a later refusal comes to. A value that is
# never refused costs a subject that never holds (no row is written for it).
REFUSABLE = tuple(parameter.code for parameter in parameters.LIMITED)
# The same, by quantity (`slot_of`): the dissolved oxygen in mg/L and in % is one, so one cause is one warning of it,
# never one per unit (review 2 of water-owner-keys, R2-4).
REFUSABLE_SLOTS = {}
for _code in REFUSABLE:
    REFUSABLE_SLOTS.setdefault(slot_of(_code), []).append(_code)
DEVICE_CLOCK = 'device_clock'
# The steps an alarm pass and the worker beside it have (alarms/engine.py, alarms/worker.py), as an alarm names a failed one.
STEP_NAMES = {
    'sensor rules': pgettext_lazy('alarm step', 'sensor rules'), 'sensor events': pgettext_lazy('alarm step', 'sensor events'),
    'water': pgettext_lazy('alarm step', 'water'), 'deaths': pgettext_lazy('alarm step', 'deaths'),
    'device clocks': pgettext_lazy('alarm step', 'device clocks'),
    'handed over': pgettext_lazy('alarm step', 'handed over'), 'notify': pgettext_lazy('alarm step', 'notify'),
    'send': pgettext_lazy('alarm step', 'send'), 'queues': pgettext_lazy('alarm step', 'queues')}


def _read_nowhere(found):
    """Whether a unit's water is read from nowhere: no water at all, or no point of its own and no system to read it at
    (read.PointWater: `point` and `standing_place` both None). The one place it is decided: what the "no active sampling
    point" warning is about (`water`)."""
    return found is None or (found.point is None and found.standing_place is None)


def _unit_where(unit):
    return {'site': unit.production_department.site, 'production_department': unit.production_department}


def _read(units, now):
    """({unit id: PointWater}, [the units that could not be read]): one read for all of them; when it fails, each unit on
    its own (a savepoint each), so one unit that cannot be read never hides the others (cross review F3)."""
    try:
        with transaction.atomic():
            return water_read.unit_water(units, now), []
    except Exception:
        logger.exception('The water of the units could not be read at once; each unit is read on its own.')
    found, failed = {}, []
    for unit in units:
        try:
            with transaction.atomic():
                found.update(water_read.unit_water([unit], now))
        except Exception:
            logger.exception('The water of unit %s could not be read.', unit)
            failed.append(unit)
    return found, failed


def _removed(units, now):
    """The subjects with an alarm open whose unit is no longer there (deleted): no value will ever end them, so they end
    at once, with the cause "unit removed" (one query)."""
    there = {str(unit.pk) for unit in units}
    found = []
    query = Q()
    for prefix in UNIT_PREFIXES:
        query |= Q(key__startswith=prefix)
    for key, severity in AlarmSubjectState.objects.filter(query, open_alarm__isnull=False).values_list(
            'key', 'open_alarm__severity'):
        if unit_of_key(key) not in there:
            found.append(Subject(key, False, False, now, severity, None, structural=ClearCause.UNIT_REMOVED))
    return found


def _water_subjects(unit, found, failed, rules, now, works):
    """The water subjects of one unit's PointWater: per quantity, a warning and a critical level. A unit with no point of
    its own is read at its system (read.latest `units`): its levels are at the loop point, or, where the system has none,
    without a point (alarms 0022), always on the unit's own site and department and said for the unit: a card at a
    level has its alarm at that level (review 5 of the branch, M1)."""
    subjects, unit_id = [], unit.pk
    point = found.point or found.system_point
    where = _where(point) if found.point is not None else _unit_where(unit)
    for slot, reading in _slots(found).items():
        for severity in HOLDS:
            subjects.append(Subject(
                water_key(unit_id, slot, severity), reading.judged in HOLDS[severity],
                lambda state, severity=severity, reading=reading: not failed and clear_evidence(
                    reading, severity, rules, state.last_bad_at, now, own_held=state.own_held, unit_id=unit_id),
                seen_at(reading.worse or reading, now), severity,
                lambda severity=severity, reading=reading: {
                    'at': now, 'severity': severity, 'summary': _level_said(point, reading, unit, severity, now, works),
                    'source': Source.WATER_LIMIT, 'point': point, 'parameter': reading.code, **where},
                **_unjudged(reading), note=partial(_note_own, reading, severity, rules, unit_id)))
    measured_co2 = found.get(parameters.CO2)
    if found.calculated is None and measured_co2 is not None and measured_co2.value is not None and measured_co2.fresh(now):
        # A measured CO₂ that no newer pH or alkalinity contradicts stands before the calculated one (farm/water/worked_co2.py): it
        # alone says whether the level the calculated one raised is over, by the same evidence; its own levels are its own.
        subjects += [Subject(
            water_key(unit_id, parameters.CO2_CALC.code, severity), False,
            lambda state, severity=severity: not failed and clear_evidence(measured_co2, severity, rules, state.last_bad_at, now),
            now, severity, None, **_unjudged(measured_co2)) for severity in HOLDS]
    return subjects


def own(reading, unit_id):
    """Whether a value was measured at the unit's own points (the rule at the top). A worked-out value of a sensor bound
    to the unit's SYSTEM (a system without a loop point: observed at the unit's point) is the system's, never the unit's
    own (read.bound_at: where a value belongs; review 7 of derived-fresh, H1): it never ends a level the unit's own
    value holds. For a measured parameter that conflation is main's and stays here (the one-freshness, one-judge
    branch takes it)."""
    if reading.point is None or getattr(reading.point, 'unit_id', None) != unit_id:
        return False
    return not reading.parameter.inputs or water_read.bound_at(reading) == reading.point.pk


def _note_own(reading, severity, rules, unit_id, state):
    """What a level remembers of who holds it (the rule at the top: `own_held`): the unit's own value holding it sets it;
    the unit's own value judged clear of it (by the deadband, as `judged_clear`) forgets it, and so does a level with no
    alarm open that nothing holds. An own sample that gives no value, or a refused one inside the limits, says nothing."""
    holds = reading.judged in HOLDS[severity]
    decider = reading.worse or reading
    if holds and decider.value is not None and own(decider, unit_id):
        state.own_held = True
    elif not holds and state.open_alarm_id is None:
        state.own_held = False
    elif own(reading, unit_id) and reading.value is not None and not reading.refused and not reading.unevaluated \
            and worst(
            _moved(reading, rules) + (_moved(reading.through, rules) if reading.through is not None else [])
    ) not in HOLDS[severity]:
        state.own_held = False


def _unjudged(reading):
    """Why a reading's levels are no longer judged, when they are not: the fish have no limit row for it any more (a limit
    removed: the clearance names the row and who removed it, cross review F12), or there are no fish. A reading without a
    value of its own is judged through its water's other values (`known`): no longer judged only when none of them is
    (its own "not measured" is no cause: F3-1). A refused one without a value says it itself: no limit row judged it."""
    if reading.value is None and not reading.refused:
        judged_by = known(reading)
        if not judged_by or any(each.judged not in UNJUDGED for each in judged_by):
            return {}
        reading = judged_by[0]
    if reading.judged not in UNJUDGED:
        return {}
    if reading.uncovered:
        return {'structural': ClearCause.LIMIT_REMOVED, 'detail': lambda: _removed_limit(reading)}
    return {'structural': ClearCause.STRUCTURAL}


def _removed_limit(reading):
    """{label: the water limit row of the reading's parameter last removed for the fish it no longer judges, who removed
    it and when}, in English at rest; where none was removed and one is set for another life stage, that the fish have left that stage
    (the independent check of 2027-01-02, 8: the first feeding of fish with a limit for eggs alone)."""
    codes = [parameters.limit_code(reading.code), *([parameters.SAME_QUANTITY[reading.code]] if reading.code in parameters.SAME_QUANTITY
                             else [])]                    # the oxygen judged through its other unit's row too
    row = (WaterLimit.all_objects.filter(parameter__in=codes, species_id__in=reading.uncovered, is_deleted=True)
           .select_related('species', 'deleted_by').order_by('-deleted_at').first())
    with audit.source_language():
        label = str(_('Limit removed'))
        if row is None:
            if stages := ', '.join(water_read.stages_with_a_limit(codes, reading.uncovered)):
                return {str(_('Life stage')): str(_('No limit was removed. The limit is for %(stages)s, the fish are not of that stage any more, and '
                                                    'no limit is set for the stage they are in.') % {'stages': stages})}
            return {label: str(_('No removed limit row found: the fish have no limit row for it.'))}
        who = row.deleted_by.get_username() if row.deleted_by else '-'
        which = ', '.join(str(each) for each in (row.species, row.get_parameter_display(), row.get_water_type_display(), row.stage_said) if each)
        return {label: f'#{row.pk} ({which}) '
                       f'by {who} {row.deleted_at.isoformat() if row.deleted_at else ""}'.strip()}


def _unevaluated_since(reading, now):
    """When a value that cannot be evaluated starts its warning's on-delay: its own time (`seen_at`). A sensor pH measured
    before its channel's pH scale was changed (read.SensorPh.since; an NH₃ worked out with it too) was not refused
    before the change, and the probe's next value, due while that one would still be fresh, is read on the new scale:
    so it starts once that value would have gone stale, never before the change, and None (it does not hold) until
    then. A change of scale does not raise and end a warning in the minute the next value takes (the review of the
    water-chemistry audit, M1); a probe that sends nothing after it is warned of as soon as its value would be stale."""
    ph = reading.sample.ph
    if ph is None or ph.since is None or reading.at >= ph.since:
        return seen_at(reading, now)
    if reading.fresh(now):
        return None
    stale_at = reading.fresh_until
    return min(max(ph.since, stale_at), now)


def _refused_subjects(units, found_water, unevaluated, failed, now, works):
    """A value the limits would judge that comes without a number for a stated reason (read.Reading.unevaluated: a
    conductivity past the Davies range makes the NH₃ of a TAN sample one; a sensor pH on the total scale without a
    temperature of its moment makes the pH one) is never silent (the verification of 2026-11-18, V-A; the review of the
    water-chemistry audit, M1): per unit and value the limits judge (`REFUSABLE`), a warning of the alarm system on the
    unit's site, "<unit>: <value> cannot be evaluated: <the reason>", its on-delay counted from the value's time as a
    limit's is (for a sensor pH from before its channel's scale changed, once it would have gone stale:
    `_unevaluated_since`). It ends on
    evidence only, with the cause that is true: "restored" once the value is worked out again (the limit's own levels
    then judge it), "the water limit was removed" or "no fish in the unit any more" once nothing judges it (`_unjudged`,
    the limit levels' own rule). A later sample that gives no value (a TAN without its pH) or the refused sample leaving
    the window (`read.WINDOW`) says nothing of the water, so it stays open, as a limit alarm does (the re-check of
    2026-11-18, RC-4: both ended it "restored"); a pass that could not read the unit or the live values ends nothing.
    Beside it the value's own limit levels judge what is known:
    its limits' basis, which needs no conductivity and which the judged value is never below (a critical past the
    critical limit, the re-check of 2026-11-18, RC-3), or another fresh value of the place (`decided`); an open one is
    never cleared by a refused value (`clear_evidence`)."""
    subjects = []

    def refused_reading(found, code):
        reading = found.get(code)
        if (reading is None or not reading.unevaluated) and code in found.refused_newer:
            # An own point's newer sample the core refused, behind the value shown (read.PointWater.refused_newer): it
            # cannot be evaluated, and says so until a worked-out value there is newer.
            reading = found.refused_newer[code]
        return reading

    for unit in units:
        found = found_water.get(unit.pk)
        looked = found is not None and found.for_unit and unit.pk not in unevaluated
        for slot, codes in REFUSABLE_SLOTS.items():
            # One subject per quantity: the first of its readings that cannot be evaluated, else the first there is.
            readings = [refused_reading(found, code) for code in codes] if looked else []
            reading = next((each for each in readings if each is not None and each.unevaluated),
                           next((each for each in readings if each is not None), None))
            code = reading.code if reading is not None else codes[0]
            since = _unevaluated_since(reading, now) if reading is not None and reading.unevaluated else None
            holds = since is not None
            summary = ''
            if holds:
                with audit.source_language():
                    summary = (_kept_back(unit.code, _without(code, silent=False), Severity.WARNING)
                               if _of_a_trial(reading, unit, now, works)
                               else say(PLACED, place=unit.code, what=water_messages.unevaluated(reading)))
            worked_out = (reading is not None and reading.value is not None and not reading.refused
                          and not reading.unevaluated)
            subject = system_subject(
                unit_subject(unit.pk, f'{VALUE_UNEVALUATED}:{slot}'), holds, Severity.WARNING, summary, now, parameter=code,
                where=_unit_where(unit), bad_at=since,
                clear_ok=looked and not failed and worked_out)
            if reading is not None and not holds and (reading.refused or (reading.value is not None
                                                          and reading.judged == Status.NO_LIMIT)):
                # Nothing judges it any more (no fish, or the limit row that made it unevaluable removed, its other
                # oxygen unit's too: R2-8): that is the cause, never "restored".
                unjudged = _unjudged(reading)
                subject.structural, subject.detail = unjudged.get('structural', ''), unjudged.get('detail')
            subjects.append(subject)
    return subjects


# The owner's decision of 2026-12-02 (review 10, R10-2), as the coordinator reads it (review 11, R11-1, R11-4; review 12,
# R12-2, R12-3): a unit marked fresh water looks continuously salted when its conductivity proves salt on proofs (typed
# at its own points, and the hours of the probe the read takes for it, from the 1 h rollup) within the calendar window
# (today and the 6 local days before it) whose first and last are more than 24 h apart, both the platform owner's to
# change (core.platform.salted_rules; one bath across midnight, a weekly bath, or a bath of less than a day never counts; a gap or a dip in a salted run
# changes nothing). Salt-free evidence ends a run and the proofs before it: a typed salt-free conductivity, or
# `SALTED_PROBE_HOURS` salt-free probe hours within `SALTED_PROBE_FOR` (a day of them: a dip hour or two never does).
SALTED_PROBE_FOR = timedelta(hours=24)
SALTED_PROBE_HOURS = 22
WATER_ORIGIN_LABELS = ('Water origin', 'Water type')     # the msgids a change of them is logged under (core.audit)


def _probe_history(units, start, end):
    """{unit id: {hour start: mean}} of the probe conductivity at 25 °C the read takes for each unit, hour by hour from
    the 1 h rollup: its own probe's, else a serving system's or loop's by owner rule A9 (`read.by_a9`, as
    `Context.moment_probe` takes it at a moment; review 11, R11-2: a system's probe is the unit's salinity sensor, the
    owner's R6-4). Read for all the units at once (review 12, R12-1): their tiers in one resolve, the conductivity
    channels bound to any of them in one query, each distinct channel's rollup once (a loop probe read once for every
    unit of the loop), and whether a system's salinity serves each unit from one Context. A system's hours are a unit's
    only while the unit was in it (`read.tiers_over`; FAC-1)."""
    from django.db.models import Q as Where

    from sensors.models import Binding
    from sensors.read import HOUR, SENSOR, SYSTEM_SENSOR, Bound, place_rows, stays_of, tier_of, zone_for
    units = list(units)
    if not units:
        return {}
    spans = {pk: timeline.between(start, end)
             for pk, timeline in water_read.tiers_over(units, start, nested=False, sites=False).items()}
    every = [tier for found in spans.values() for span in found for tier in span.tiers]
    points = {point.pk for tier in every for point in tier.points}
    systems = {tier.owner.pk for tier in every if tier.via != water_read.UNIT}
    bindings = list(Binding.objects.visible().filter(Where(point_id__in=points) | Where(system_id__in=systems),
                                                     channel__quantity=water_read.CONDUCTIVITY_25, valid_from__lt=end)
                    .filter(Where(valid_to__isnull=True) | Where(valid_to__gt=start)).select_related('channel__device'))
    rows = {}

    def tier_hours(found, zone):
        """{hour: mean} of a tier's bindings [(rank, Bound, binding)] by the charts' one rule (sensors.read.place_rows),
        the same bindings read once a pass."""
        stays = [stay for rank, bound, binding in found for stay in stays_of(binding, rank, bound, start, end)]
        key = (tuple(sorted(stays, key=lambda stay: (stay.order, stay.start, stay.channel_no))), str(zone))
        if key not in rows:
            rows[key] = {hour: total / n for hour, n, total, *_rest in place_rows(key[0], HOUR, tier_of(HOUR), zone)[0]}
        return rows[key]

    serves = water_read.system_salinity_rules(units, start)
    history = {}
    for unit in units:
        zone, own, system = zone_for(unit), [], []
        for span in spans[unit.pk]:
            for tier in span.tiers:
                here, during = {point.pk for point in tier.points}, ((span.since, span.until),)
                if tier.via == water_read.UNIT:
                    waters = Bound(Where(), SENSOR, tier.points, during)
                    own += [(0, waters, each) for each in bindings if each.point_id in here]
                else:
                    loop = Bound(Where(), SYSTEM_SENSOR, during=during)
                    system += [(0 if each.system_id else 1, loop, each) for each in bindings
                               if each.point_id in here or each.system_id == tier.owner.pk]
        own, system = tier_hours(own, zone), tier_hours(system, zone)
        rule = serves.get(unit.pk)
        history[unit.pk] = {
            hour: picked for hour in sorted({*own, *system})
            if (picked := water_read.by_a9(own.get(hour), system.get(hour), rule is not None and rule(hour)))
            is not None}
    return history


def _salted_run(measured):
    """(the proofs of the current salted run, whether salt-free evidence came after its last proof) of a unit's
    measurements [(moment, proves salt, a probe's hour)] in time order: a typed salt-free conductivity, or
    `SALTED_PROBE_HOURS` salt-free probe hours within `SALTED_PROBE_FOR`, ends the run and drops its proofs (review 12,
    R12-2, R12-3); a dip hour or two never does."""
    proofs, evidence, free_hours = [], False, []
    for at, proves, probe in measured:
        if proves:
            proofs.append(at)
            evidence = False
            continue
        if probe:
            free_hours = [hour for hour in free_hours if hour > at - SALTED_PROBE_FOR] + [at]
            if len(free_hours) < SALTED_PROBE_HOURS:
                continue
        proofs, evidence = [], True                      # a day of salt-free hours, or a typed salt-free value
    return proofs, evidence


def _switched_to_fresh(units):
    """{unit id: the last moment its water origin or water type was changed} (the activity log's entries of the unit:
    review 11, R11-10): a unit switched back to fresh water counts its proofs from then. One query."""
    from django.db.models import Max

    if not units:
        return {}
    rows = (audit.about(audit.english(audit.entity_type_of(Tank)))     # its index (R12-4)
            .filter(entity_id__in=[str(unit.pk) for unit in units], changes__has_any_keys=list(WATER_ORIGIN_LABELS))
            .values('entity_id').annotate(last=Max('created_at')).values_list('entity_id', 'last'))
    by_id = {str(unit.pk): unit.pk for unit in units}
    return {by_id[entity_id]: last for entity_id, last in rows if entity_id in by_id}


def _salted_subjects(units, found_water, unevaluated, failed, now):
    """The owner's decision of 2026-12-02 (review 10 of water-salinity-followups, R10-2; reviews 11 and 12): a unit marked
    fresh water (fresh water's 0 assumed for it: `read.assumed_salinity`), holding fish or active (R11-9), whose
    conductivity proves salt (`read.Context.proves_salt`) on the proofs of a salted run within the calendar window whose
    first and last are far enough apart (core.platform.salted_rules, `_salted_run`), is a WARNING of the alarm system, one
    per unit
    (subject `system:unit:<unit>:looks_salted`), on its site, notified the usual way: "<unit>: This unit looks
    continuously salted; if salt is added continuously, set its water origin (a bath is a treatment and is not
    counted); a salt-free conductivity measured here ends this warning."

    The proofs: the conductivities typed at its own points (`read.PointWater.typed_conductivities`, read with the
    water), and the hours of the probe the read takes for it, its own or a serving system's or loop's (`_probe_history`;
    R11-2, R11-3), counted from the last change of its water origin or type (R11-10). The probe history is read for the
    units with a probe now, or with the alarm open or pending, at once and in a savepoint of its own: a read that fails
    leaves them unlooked for this warning, never the water step (R12-1).

    It never changes a value: a bath is a treatment (the owner, 2026-12-01). It ends only on evidence (R11-1, R11-4,
    R12-2, R12-3): "the unit's water origin was set" once its water origin is set to salt added or its water type to sea
    or brackish (R11-5); "restored" once salt-free evidence (a typed salt-free conductivity, or a day of the probe's
    salt-free hours: `SALTED_PROBE_HOURS` within `SALTED_PROBE_FOR`) came after the run's last proof; never on a probe
    gone quiet, on proofs that only left the window, nor on a pass that could not read the unit or the live values."""
    from farm.stock.dates import day_of, start_of
    fresh_units = [unit for unit in units if found_water.get(unit.pk) is not None and unit.pk not in unevaluated
                   and found_water[unit.pk].taken_as_fresh]
    window, spread = platform.salted_rules() if fresh_units else (None, None)
    switched = _switched_to_fresh(fresh_units)
    states = {state.key: state for state in AlarmSubjectState.objects.filter(
        key__in=[f'system:{unit_subject(unit.pk, LOOKS_SALTED)}' for unit in fresh_units])}

    def watched(unit):
        state = states.get(f'system:{unit_subject(unit.pk, LOOKS_SALTED)}')
        return state is not None and (state.open_alarm_id is not None or state.pending_since is not None)

    def window_of(unit):
        """The calendar window's start on the unit's clock, the pass's day (R12-6), no earlier than its last switch."""
        return max([start_of(day_of(now, unit) - (window - timedelta(days=1)), unit),
                    *([switched[unit.pk]] if unit.pk in switched else [])])

    # The probe history of the units that have a probe now or an alarm open or pending, read at once and on its own: a
    # read that fails is logged and leaves those units unlooked for this warning only, never the water step (R12-1).
    probed = [unit for unit in fresh_units if watched(unit) or (
        found_water[unit.pk].probe_conductivity is not None
        and (found_water[unit.pk].holds_fish or unit.status == Tank.Status.ACTIVE))]      # as the subjects (R13-3)
    history, unread = {}, set()
    if probed:
        try:
            with transaction.atomic():
                history = _probe_history(probed, min(window_of(unit) for unit in probed), now)
        except Exception:
            # A lasting failure turns this warning off for those units (a log line a pass, no alarm of its own): a
            # WARNING only, and nothing ends blind (review 13, R13-5).
            logger.exception('The probe history of the units marked fresh water could not be read.')
            unread = {unit.pk for unit in probed}
    subjects = []
    for unit in units:
        found = found_water.get(unit.pk)
        looked = found is not None and unit.pk not in unevaluated and unit.pk not in unread
        fresh = looked and found.taken_as_fresh           # read with the water: no query of its own
        holds, evidence, bad_at = False, False, None
        if fresh and (found.holds_fish or unit.status == Tank.Status.ACTIVE or watched(unit)):
            since = window_of(unit)
            hours = {hour: water_read.Context.proves_salt(mean)
                     for hour, mean in history.get(unit.pk, {}).items() if since <= hour <= now}
            # A typed salt-free value in an hour the probe the read takes proves salt is no evidence: the moment's probe
            # wins over a typed value, as it does for the values (review 13, R13-1).
            measured = sorted([(at, proves, False) for at, proves in found.typed_conductivities if at >= since
                               and (proves or not hours.get(at.replace(minute=0, second=0, microsecond=0)))]
                              + [(hour, proves, True) for hour, proves in hours.items()])
            proofs, evidence = _salted_run(measured)
            holds = ((found.holds_fish or unit.status == Tank.Status.ACTIVE)
                     and bool(proofs) and proofs[-1] - proofs[0] > spread)
            bad_at = proofs[0] if holds else None
        summary = ''
        if holds:
            summary = _text(PLACED, place=unit.code, what=water_messages.LOOKS_SALTED)
        subject = system_subject(
            unit_subject(unit.pk, LOOKS_SALTED), holds, Severity.WARNING, summary, now,
            parameter=parameters.SALINITY, where=_unit_where(unit), bad_at=bad_at,
            clear_ok=looked and not failed and not holds and (evidence or not fresh))
        if looked and not found.taken_as_fresh:
            subject.structural = ClearCause.WATER_ORIGIN_SET     # its water origin or type is set (R11-5)
        elif fresh and not (found.holds_fish or unit.status == Tank.Status.ACTIVE):
            subject.structural = ClearCause.STRUCTURAL           # no fish and not active any more (R11-9)
            subject.clear_ok = looked and not failed
        subjects.append(subject)
    return subjects


def _silent_subjects(units, found_water, unevaluated, failed, now, works, oxygen_levels=frozenset(), oxygen_pass=None):
    """Owner decision of 2026-11-23: a unit that holds fish now whose oxygen has no fresh value (read.PointWater.silent_oxygen:
    a typed sample grown old, a unit without sensors, a unit with no point to read its water at; mg/L and % being one
    quantity) is a CRITICAL alarm of the alarm system, one per unit (subject `system:unit:<unit>:no_fresh_oxygen`), on
    the unit's site: "<unit>: Dissolved oxygen (mg/L O₂): no recent data, 3 hours old". Its on-delay runs from when the
    oxygen stopped being fresh (read.Silence.since). It stands aside, so one problem is one alarm:
    - while a sensor rule's critical "No fresh value" alarm about an oxygen probe of the unit's water (its own points or
      its system's) IS open (`_silence_said`): that alarm says it. A rule that only could raise one says nothing yet: a
      warning or delayed rule, a rule raised to critical while its warning is open, a probe bound a moment ago that never
      sent (audit ALM-1, ALM-V1). The pass mirrors the sensor rules first, so there is no moment without either;
    - while the CRITICAL level of the water limits holds or is open on the unit's oxygen (`oxygen_levels`: an old
      oxygen value past its critical limit keeps that level, an alarm of its own; review 2 of the branch, R4 p5). An old
      value only past its warning limit is a warning level, so the critical stays here (review 3, N1).
    It stands aside when it would be raised, never once it is open: an alarm of the unit's oxygen ends when the oxygen is
    known again, not because another alarm opened beside it (its people would read "Restored" of a silent tank).
    It ends "restored" once the oxygen is fresh again, "no fish in the unit any more" once
    the unit holds none, and never on a pass that could not read the unit or the live values."""
    oxygen = (parameters.OXYGEN_MG_L, parameters.OXYGEN_PCT)
    said = _silence_said(oxygen)
    already = set(AlarmSubjectState.objects.filter(key__in=[f'system:{unit_subject(unit.pk, NO_FRESH_OXYGEN)}'
                                                           for unit in units], open_alarm__isnull=False)
                  .values_list('key', flat=True))
    subjects = []
    for unit in units:
        found = found_water.get(unit.pk)
        looked = found is not None and unit.pk not in unevaluated
        silence = found.silent_oxygen if looked else None
        holds = silence is not None and (
            f'system:{unit_subject(unit.pk, NO_FRESH_OXYGEN)}' in already
            or not (found.targets & said) and str(unit.pk) not in oxygen_levels)
        summary = ''
        if holds:
            with audit.source_language():
                summary = (_kept_back(unit.code, _without(parameters.OXYGEN_MG_L, silent=True), Severity.CRITICAL)
                           if _of_a_trial(silence.reading, unit, now, works)
                           else say(PLACED, place=unit.code, what=found.why_silent[0]))
        subject = system_subject(
            unit_subject(unit.pk, NO_FRESH_OXYGEN), holds, Severity.CRITICAL, summary, now,
            parameter=parameters.OXYGEN_MG_L, where=_unit_where(unit), bad_at=silence.since if holds else None,
            clear_ok=looked and not failed and not holds)
        if looked and not found.holds_fish:
            subject.structural = ClearCause.STRUCTURAL
        subjects.append(subject)
    return subjects + _probe_subjects(oxygen_pass or sensor_alarms.OxygenPass(now), failed, now)


def _silence_said(codes):
    """The places (sensors.alarms.place_of) a sensor rule's CRITICAL "No fresh value" alarm about a probe of a quantity of
    `codes` is open for now. One query."""
    return {sensor_alarms.place_of(alarm.sensor_event.binding) for alarm in Alarm.objects.filter(
                OPEN, source=Source.SENSOR_RULE, severity=Severity.CRITICAL, sensor_event__closed_at__isnull=True,
                sensor_event__rule__kind=AlarmKind.NO_DATA, sensor_event__binding__isnull=False,
                sensor_event__binding__channel__quantity__in=list(codes)).select_related('sensor_event__binding')}


PROBE_PREFIX = f'{OXYGEN_PROBE_SILENT}:'


def _probe_subjects(oxygen_pass, failed, now):
    """A WARNING per silent oxygen probe (subject `system:oxygen_probe_silent:<channel>`, on its device's site and the
    department of its place): a default rule's probe that sent no fresh value at its place while the oxygen of the units
    holding fish there is fresh all the same (a typed sample, another probe: sensors.alarms.silent_probes,
    read.oxygen_known), which its default rule then leaves to this warning (review 2 of the branch, R3 p3: the card
    follows the fresh value): "T-02 › Middle: the oxygen probe PROBE-T › O2 is silent; the oxygen is measured otherwise
    (by hand or by another probe)". Every such probe, wherever it is bound: a unit's own point, its loop, an inlet or a
    piece of equipment no unit's water reads (review 3, N2). Once nothing else is fresh the rule's critical says it and
    this one ends "restored", as it does once the probe sends again, is moved or taken out (its open row is visited
    though the probe is no longer listed); never on a pass that could not read the live values."""
    probes, known = oxygen_pass.probes(), oxygen_pass.known()          # read once in the pass (`OxygenPass`)
    subjects = []
    for place, bindings in probes.items():
        for binding in bindings:
            channel = binding.channel
            holds = place in known
            summary = ''
            if holds:
                summary = _text(_('%(place)s: the oxygen probe %(probe)s is silent; the oxygen is measured otherwise (by '
                                  'hand or by another probe).'), place=_target_said(binding.target), probe=str(channel))
            # where it is: read with the probes (sensors.alarms.silent_probes: the device's site, the place's
            # department), and only for a warning that holds (review 4 of the branch, L2)
            subjects.append(system_subject(
                f'{PROBE_PREFIX}{channel.channel_no}', holds, Severity.WARNING, summary, now,
                parameter=OXYGEN_PROBE_SILENT, clear_ok=not failed and not holds, place=bound(binding),
                farm_wide=not any(bound(binding)),          # a probe bound to equipment: plant, no unit or system
                where={'site': channel.device.site, 'production_department': _department_at(binding)} if holds else None))
    return subjects + _ended(PROBE_PREFIX, subjects, now, Severity.WARNING, clear_ok=not failed)


def _oxygen_levels(subjects):
    """The ids of the units whose oxygen has the CRITICAL level of the water limits holding this pass or open
    (`water_key`): the alarm system's oxygen critical stands aside for it (`_silent_subjects`), never for a warning level
    (review 3 of the branch, N1)."""
    def unit_of(key):
        parts = water_key_parts(key)
        if parts is None:
            return None
        unit_id, slot, severity = parts
        return unit_id if slot == OXYGEN and severity == Severity.CRITICAL else None
    levels = {subject.key: subject for subject in subjects if unit_of(subject.key) is not None}
    held = {unit_of(key) for key, subject in levels.items() if subject.holds}
    return held | {unit_of(key) for key in AlarmSubjectState.objects.filter(key__in=list(levels), open_alarm__isnull=False)
                   .values_list('key', flat=True)}


def water(now, rules, oxygen_pass=None, works=None):
    """Raises and clears the water limits' levels at `now` (alarms.rules `rules`), and the system alarms of live sources
    that cannot be read and of units that cannot be evaluated: (opened, cleared). While the live sources cannot be read
    nothing clears: a sample alone must never end an alarm a sensor raised (alarm plan, defect 3). A unit that cannot be
    read or evaluated is its own critical system alarm, on its site, and every other unit goes on (cross review F3); its
    water alarms stay as they are (nothing clears them blind). Set-based: one read of the water, one of the subjects'
    rows, and the alarms, clearances, log entries and rows written in one statement each, however many units alarm at
    once (defect 7)."""
    works = works or sealing.PlaceWorks()
    # The subjects are the live units, each through the point that stands for it (its middle point: A9.1, never an inlet);
    # a depth point's or the loop's value reaches it as the unit's own worst fresh value, judged for its fish. One read.
    units = list(Tank.objects.select_related('production_department__site'))
    found_water, unreadable = _read(units, now)
    failed = any(found.sensors_failed for found in found_water.values())
    subjects, unevaluated = [], {unit.pk for unit in unreadable}
    # A unit read nowhere: no point of its own and no system (read.latest `units`: its water stands at its system).
    unwatched = [unit.pk for unit in units if unit.pk not in unevaluated and _read_nowhere(found_water.get(unit.pk))]
    stocked = {pk for pk, fish in stock_read.unit_counts(unwatched).items() if fish > 0} if unwatched else set()
    for unit in units:
        found = found_water.get(unit.pk)
        if found is None or not found.for_unit or unit.pk in unevaluated:
            continue
        try:
            subjects += _water_subjects(unit, found, failed, rules, now, works)
        except Exception:
            logger.exception('The water of unit %s could not be evaluated.', unit)
            unevaluated.add(unit.pk)
    subjects.append(system_subject(SENSORS_FAILED, failed, Severity.CRITICAL, _text(_(
        'The live water values (the sensors) cannot be read: alarms are not cleared until they can.')), now,
        farm_wide=True))
    subjects += [system_subject(unit_subject(unit.pk, UNIT_UNEVALUATED), unit.pk in unevaluated, Severity.CRITICAL, _text(_(
        '%(unit)s: the water could not be evaluated; its alarms are neither raised nor cleared until it can.'),
        unit=unit.code), now, parameter=UNIT_UNEVALUATED, where=_unit_where(unit)) for unit in units]
    # A unit with fish read nowhere (no point of its own, no system) has no water alarm at all: a configuration warning
    # of its own (cross review F16), but its oxygen then has no fresh value, the critical of `_silent_subjects` (review 2
    # of the branch, R2), so it holds only for a unit counted with fish that the water does not find holding any now. A
    # unit read at its system has its levels (review 5, M1): its note is the "From its system" its values say.
    stocked = {pk for pk in stocked if found_water.get(pk) is None or found_water[pk].silent_oxygen is None}
    subjects += [system_subject(unit_subject(unit.pk, NO_WATER_POINT), unit.pk in stocked, Severity.WARNING, _text(_(
        '%(unit)s holds fish and has no active sampling point for its own water: its water raises no alarm until it '
        'has one.'), unit=unit.code), now, parameter=NO_WATER_POINT, where=_unit_where(unit)) for unit in units]
    subjects += _refused_subjects(units, found_water, unevaluated, failed, now, works)
    subjects += _salted_subjects(units, found_water, unevaluated, failed, now)
    subjects += _silent_subjects(units, found_water, unevaluated, failed, now, works, _oxygen_levels(subjects),
                                 oxygen_pass)
    # A unit whose water is read no more (no point to read it at, the parameter gone) keeps its alarm open: nothing says it
    # is over. A unit removed has nothing left to judge: its alarms end (cause "unit removed").
    return settle(subjects + _removed(units, now), now, rules)


def deaths(now, rules):
    """The units whose deaths are raised (farm.stock.raised.now: the pages' own judge, read as the system): a warning while they
    are raised or worse, and a critical one while they are critical. Each ends "Restored" once the judge no longer says so. A
    unit that is gone ends its own at once (`_removed`, with the water's)."""
    found = raised.now()
    subjects = [system_subject(unit_subject(unit_id, f'{RAISED_MORTALITY}:{severity}'), True, severity,
                               _text(PLACED, place=rise.unit.code, what=rise.said), now, parameter=RAISED_MORTALITY,
                               where=_unit_where(rise.unit))
                for unit_id, rise in found.items() for severity in
                ((Severity.WARNING, Severity.CRITICAL) if rise.critical else (Severity.WARNING,))]
    named = {subject.key for subject in subjects}
    for key, severity in AlarmSubjectState.objects.filter(
            Q(open_alarm__isnull=False) | Q(pending_since__isnull=False), key__startswith=f'system:{UNIT}',
            key__contains=f':{RAISED_MORTALITY}:').values_list('key', 'open_alarm__severity'):
        if key not in named:
            subjects.append(Subject(key, False, True, now, severity or key.rpartition(':')[2], None, cause=ClearCause.RESTORED))
    return settle(subjects, now, rules)


def device_clocks(now, rules):
    """Raises and clears each active device's clock levels at `now` (alarms/clock.py: a warning and a critical level per
    device, subject `clock:<device>:<severity>`, on the device's site): (opened, cleared). A device removed or deactivated
    ends its alarms (cause "device removed"). Set-based: one read of the devices, three of their skews, one of the rows."""
    devices = list(Device.objects.filter(is_active=True).select_related('site'))
    measured = sensor_clock.skews(now, [device.pk for device in devices])
    subjects = []
    for device in devices:
        skew = measured.get(device.pk)
        for severity in HOLDS:
            subjects.append(Subject(
                f'clock:{device.pk}:{severity}', skew is not None and clock.holds(skew, severity, rules),
                skew is not None and clock.clear(skew, severity, rules), now, severity,
                lambda device=device, skew=skew, severity=severity: {
                    'at': now, 'severity': severity, 'source': Source.SYSTEM, 'parameter': DEVICE_CLOCK,
                    'device': device, 'site': device.site, 'farm_wide': True,         # a device is plant, no unit
                    'summary': _clock_said(device, skew)},
                on_delay=clock.on_delay(skew, severity, rules)))
    there = {str(device.pk) for device in devices}
    for key, severity in AlarmSubjectState.objects.filter(key__startswith='clock:', open_alarm__isnull=False).values_list(
            'key', 'open_alarm__severity'):
        if key.split(':')[1] not in there:
            subjects.append(Subject(key, False, False, now, severity, None, structural=ClearCause.DEVICE_REMOVED))
    return settle(subjects, now, rules)


def _clock_said(device, skew):
    """What a device's clock alarm says: how far off it is and that its values count all the same; of a device whose
    messages are refused as too old, that alone (they count for nothing until the clock or the backlog is right)."""
    if skew.at_least and skew.seconds < 0:
        return _text('%(place)s: %(what)s.', place=device.code, what=clock.describe(skew))
    return _text(_('%(device)s: %(skew)s of the platform’s (its values still count; their alarms are never delayed).'),
                 device=device.code, skew=clock.describe(skew))


def _clock(moment):
    """A moment on the company's clock, as a summary at rest says it."""
    from core.templatetags.dates import on, zone_for
    return on(moment, zone_for(None)).strftime('%d.%m.%Y %H:%M')


def supervise(now, rules, steps, failed_steps, unchecked=None, unlooked=()):
    """The alarm system's own subjects at the end of a pass (EEMUA 191: the alarm system supervises itself):
    - a step of the pass that failed (`steps`, their names; `failed_steps`, those that failed) is a critical system alarm
      from the pass it fails in until it passes again (cross review F3);
    - each critical alarm nobody was told of (`_unreached`), and each whose notifications cannot be delivered
      (outbox.stuck), is a critical alarm of its own (`_each`), until somebody was;
    - a severity whose rule row is missing (alarms.rules: the safest values stand in, cross review F6) is a critical
      configuration alarm until the row is back;
    - `unchecked` (from, to): the alarm worker's first pass after a stretch with no pass (it was stopped, killed or could
      not reach the database: alarms/worker.py) is a critical alarm of the alarm system, so the people are told what
      nobody checked; it clears after its off-delay on the passes that follow.
    - a repair of the alarms' queues no pass has said yet (alarms.AlarmQueueRepair, written by the worker's own check,
      services.repair_queues; the rows newer than the last this subject held for, so a repair is said whatever became
      of the worker after it: a stop, a crash, a lead lost) is a critical alarm of the alarm system, to the holders of
      Oversee too (routing.TO_OVERSEERS): what passed the database's triggers by may have kept an alarm from being
      told; it clears after its off-delay;
    - `unlooked`: steps outside the pass not looked at yet (the queues before their first check under a lead): their
      alarm is neither raised nor cleared (the pass could not look).
    (opened, cleared)"""
    missing = [small(Severity(severity).label) for severity in sorted(rules.missing)]
    subjects = [system_subject(ALARM_RULES, bool(rules.missing), Severity.CRITICAL, _text(_(
        'The alarm rules are incomplete (no rule row for: %(severities)s): the safest values are used until the rows '
        'are restored.'), severities=joined(', ', missing) if missing else '-'), now, farm_wide=True)]
    # Nothing of the alarm in the text (review 4, R3; review 3, S8): everyone the rules reach sees this one.
    unreached = _text(_(
        'A critical alarm reached nobody at its level: no recipient rule names a person who may see it, or its '
        'notifications cannot leave. A person who holds Oversee sees it on Alarms: tell the people who keep those '
        'fish.'))
    subjects += _each(UNREACHED, {alarm.pk: unreached for alarm in _unreached()}, now)
    from .transports import connected_channels
    subjects.append(system_subject(NO_CHANNEL, not connected_channels(), Severity.CRITICAL, _text(_(
        'No notification channel is connected: no alarm leaves this system. Every alarm is shown on the pages only, '
        'until a transport is connected.')), now, farm_wide=True))
    from .models import RecipientRule
    subjects.append(system_subject(NO_RULES, not RecipientRule.objects.filter(is_active=True).exists(),
                                   Severity.CRITICAL,
                                   _text(_('No alarm recipient rule is active: nobody is told of any alarm. Make the '
                                           'recipient rules (Company › Alarms › Alarm recipients).')), now,
                                   farm_wide=True))
    from . import outbox
    stuck = {}
    for row in outbox.stuck(rules, now):
        # Never one about itself: its own notifications fail the same way, and each would raise the next one.
        if not (row.alarm.source == Source.SYSTEM and row.alarm.parameter == UNDELIVERABLE):
            stuck.setdefault(row.alarm_id, []).append(row.queued_at)
    subjects += _each(UNDELIVERABLE, {pk: _text(_(
        'The notifications of a critical alarm cannot be delivered (%(count)d, the oldest queued %(since)s): its people '
        'are not reached, nor would the next level be. Look at the alarms and tell them another way.'),
        count=len(queued), since=_clock(min(queued))) for pk, queued in stuck.items()}, now)
    start, end = unchecked or (now, now)
    subjects.append(system_subject(ALARMS_UNCHECKED, unchecked is not None, Severity.CRITICAL, _text(_(
        'The alarms were not checked from %(start)s to %(end)s (the alarm worker was not running): no alarm was raised '
        'and nobody was told in that time. Look at the farm\'s values of that time.'), start=_clock(start),
        end=_clock(end)), now, farm_wide=True))
    repaired, last = _unsaid_repairs()
    said = system_subject(QUEUES_REPAIRED, repaired > 0, Severity.CRITICAL, _text(_(
        'The alarm queues were out of step: %(count)d row(s) repaired. An open alarm or a sensor event may have gone '
        'untold since the last check: look at the alarms of that time, and find what wrote past the database\'s '
        'triggers (the activity log has the repair).'), count=repaired), now, bad_at=last, farm_wide=True)
    # Told on the pass it is found, whatever the on-delay and whatever the order of the two clocks: its moment is the
    # database's (the repair's, review 6, N2), the pass's is the server's.
    said.on_delay = timedelta.min
    subjects.append(said)
    subjects += [system_subject(f'step:{name.replace(" ", "_")}', name in failed_steps, Severity.CRITICAL, _text(_(
        'The alarm step "%(step)s" failed: what it does (raising, clearing, notifying or sending alarms) is not done '
        'until it passes again.'), step=STEP_NAMES.get(name, name)), now, parameter=STEP_FAILED, farm_wide=True,
        clear_ok=False if name in unlooked else None) for name in steps]
    return settle(subjects, now, rules)


def _unsaid_repairs():
    """(rows, the last repair's moment) of the repairs of the alarms' queues newer than the last one the alarm of
    QUEUES_REPAIRED held for (its subject's `last_bad_at`, which `advance` keeps): read from the repairs' own rows, so
    none is lost with a worker that stopped before its next pass (review 5, L1). (0, None) when every one is said."""
    from django.db.models import Max, Sum

    from .models import AlarmQueueRepair
    said = (AlarmSubjectState.objects.filter(key=f'system:{QUEUES_REPAIRED}').values_list('last_bad_at', flat=True)
            .first())
    found = (AlarmQueueRepair.objects.filter(**({'repaired_at__gt': said} if said else {}))
             .aggregate(rows=Sum('rows_repaired'), last=Max('repaired_at')))
    return found['rows'] or 0, found['last']
