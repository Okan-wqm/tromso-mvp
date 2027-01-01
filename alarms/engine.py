"""One alarm pass at a moment (the alarm worker's, alarms/worker.py; manage.py run_alarms once), in order:

1. the sensor rules are checked (sensors/alarms.py `evaluate`) and their events mirrored (alarms/sources.py);
2. the water limits open and clear their alarms (alarms/sources.py);
3. each device's clock is judged against the platform's (alarms/clock.py);
   then an alarm still open when a trial began or ended in its place is raised anew for who keeps it now (alarms/sources.py
   hand_over);
4. every open alarm nobody has acknowledged or snoozed gets the notifications of its level (rules added since reach it
   too), and goes on to the next level with a rule that reaches it when its level was notified at least the platform
   owner's escalation time ago (or since its snooze ended), or at once when nobody could be notified at its level;
5. the alarm system supervises itself (alarms/sources.py supervise): a step that failed and its own configuration (a
   missing rule row) are critical alarms of their own.
Each step runs in its own transaction under a transaction-level advisory lock, so two passes never queue or escalate
twice, and a step that fails rolls back alone, is logged and counted, and the others still run (alarm plan, defect 5).
A pass only queues: handing the notifications to a transport is the outbox's (alarms/outbox.py), outside any pass,
transaction or lock, so a transport never delays an alarm."""
import logging
from collections import defaultdict
from dataclasses import dataclass, field

from django.db import connection, transaction
from django.db.models import Exists, Max, OuterRef, Subquery
from django.db.models.functions import Coalesce
from django.utils import timezone

from core import elapsed, sealing
from farm.water import freshness
from sensors import alarms as sensor_alarms

from . import outbox, read, routing, rules as alarm_rules, services, sources
from .models import (OPEN, Acknowledgement, Alarm, DeliveryAttempt, Escalation, Notification, NotificationKind, Outcome,
                     OutboxEntry, Severity, Source)

logger = logging.getLogger(__name__)
LOCK = 4_261_607_201          # the alarm loop's advisory lock key (any constant no other code takes)


@dataclass
class Summary:
    opened: int = 0
    cleared: int = 0
    queued: int = 0
    escalated: int = 0
    failed_steps: list = field(default_factory=list)

    def __str__(self):
        text = f'{self.opened} opened, {self.cleared} cleared, {self.queued} queued, {self.escalated} escalated'
        if self.failed_steps:
            text += f'; {len(self.failed_steps)} step failed: {", ".join(self.failed_steps)}'
        return text


def _lock():
    with connection.cursor() as cursor:
        cursor.execute('SELECT pg_advisory_xact_lock(%s)', [LOCK])


def _route(alarms, now, summary, rules, resumed=None):
    """Step 3 for every open, unacknowledged, unsuppressed alarm, set-based (alarm plan, defect 7): its level and what its
    levels were sent are read in two queries, the rules once (routing.Router), and the new notifications and escalations
    are written in one statement each. An alarm gets the notifications of its level (rules added since reach it too),
    and goes on to the next level with a rule that reaches it once its level was first notified the severity's escalation
    time ago, or at once when nobody could be notified at its level. `resumed` ({alarm id: when its snooze ended}): the
    escalation time is counted from then when that is later."""
    if not alarms:
        return
    resumed = resumed or {}
    router = routing.Router(now, alarms)
    ids = [alarm.pk for alarm in alarms]
    levels = dict(Escalation.objects.filter(alarm__in=ids).values('alarm').annotate(top=Max('level'))
                  .values_list('alarm', 'top'))
    sent, first = defaultdict(set), {}
    for alarm_id, level, recipient_id, channel, queued_at in Notification.objects.filter(
            alarm__in=ids, kind=NotificationKind.ALARM).values_list('alarm', 'level', 'recipient', 'channel', 'queued_at'):
        sent[(alarm_id, level)].add((recipient_id, channel))
        first[(alarm_id, level)] = min(queued_at, first.get((alarm_id, level), queued_at))
    queued, escalated = [], []
    for alarm in alarms:
        level = levels.get(alarm.pk, 0)
        while True:
            key = (alarm.pk, level)
            for user, channel, rule in router.deliveries(alarm, level):
                if (user.pk, channel) not in sent[key]:
                    sent[key].add((user.pk, channel))
                    first.setdefault(key, now)
                    queued.append(Notification(alarm=alarm, recipient=user, channel=channel, level=level, rule=rule,
                                               queued_at=now))
            if key in first and min(elapsed.since(first[key], now), elapsed.since(resumed.get(alarm.pk, first[key]), now)
                                    ) < rules.escalation_after(alarm.severity):
                break
            following = router.next_level(alarm, level)
            if following is None:
                break
            escalated.append(Escalation(alarm=alarm, level=following, escalated_at=now))
            level = following
    summary.queued += len(services.queue_many(queued))
    summary.escalated += len(services.escalate_many(escalated))


def _remind(alarms, now, summary, ended):
    """A snooze ended with its alarm still open and unacknowledged (`alarms`, not snoozed now; `ended`: {alarm id: its
    last ended snooze}): the people of the alarm's level now who had heard of it are told again, once per snooze (the
    coordinator's call of 2026-11-23 on the review, F9)."""
    alarms = [alarm for alarm in alarms if alarm.pk in ended]
    if not alarms:
        return
    # Again: a person first told of the alarm once the snooze was over (`_route`, a moment ago) heard it is open
    # (audit of 2026-12-26, ALM-14: they got "Critical: ..." and "Still open after its snooze: ..." together).
    first = {}
    for alarm_id, recipient_id, at in Notification.objects.filter(
            alarm__in=alarms, kind=NotificationKind.ALARM).values_list('alarm', 'recipient', 'queued_at'):
        first[(alarm_id, recipient_id)] = min(at, first.get((alarm_id, recipient_id), at))
    told = set(Notification.objects.filter(shelve__in=[ended[alarm.pk] for alarm in alarms],
                                           kind=NotificationKind.RESUMED).values_list('shelve', 'recipient', 'channel'))
    router = routing.Router(now, alarms)
    levels = dict(Escalation.objects.filter(alarm__in=[alarm.pk for alarm in alarms]).values('alarm')
                  .annotate(top=Max('level')).values_list('alarm', 'top'))
    queued = []
    for alarm in alarms:
        shelve, level = ended[alarm.pk], levels.get(alarm.pk, 0)
        for user, channel, rule in router.deliveries(alarm, level):
            before = first.get((alarm.pk, user.pk))
            if (shelve.pk, user.pk, channel) not in told and (before is None or before < shelve.ends_at()):
                told.add((shelve.pk, user.pk, channel))
                queued.append(Notification(alarm=alarm, recipient=user, channel=channel, level=level, rule=rule,
                                           queued_at=now, kind=NotificationKind.RESUMED, shelve=shelve))
    summary.queued += len(services.queue_many(queued))


def _repeat(alarms, now, summary, rules):
    """An alarm open and unacknowledged (`alarms`, not snoozed now) though its last level was told: that level's people
    now are told again, each time its severity's "Tell again after" has passed since the level was last told, until
    somebody acknowledges it or it clears (audit of 2026-12-26, section D: after the last level a critical was never
    told again). A person whose word about it still waits in the outbox gets no second one, so nothing piles up while no
    transport is connected."""
    alarms = [alarm for alarm in alarms if rules.repeat_after(alarm.severity)]
    if not alarms:
        return
    told = Notification.objects.filter(alarm__in=alarms).exclude(kind=NotificationKind.SNOOZED)
    found = {row['alarm']: row for row in told.values('alarm').annotate(last=Max('pk'), rounds=Max('round')).order_by()}
    # The last one written, never the latest time: a clock set back leaves one ahead of the clock (ALM-4).
    # Counted from when it went, if it has: a word that waited for its transport is not told again a minute later.
    went = DeliveryAttempt.objects.filter(notification=OuterRef('pk'), outcome__in=[Outcome.SENT, Outcome.GROUPED])
    last = dict(Notification.objects.filter(pk__in=[row['last'] for row in found.values()]).values_list(
        'alarm', Coalesce(Subquery(went.values('attempted_at')[:1]), 'queued_at')))
    alarms = [alarm for alarm in alarms if alarm.pk in last
              and elapsed.since(last[alarm.pk], now) >= rules.repeat_after(alarm.severity)]
    if not alarms:
        return
    levels = dict(Escalation.objects.filter(alarm__in=alarms).values('alarm').annotate(top=Max('level'))
                  .values_list('alarm', 'top'))
    waiting = set(OutboxEntry.objects.filter(notification__alarm__in=alarms).values_list(
        'notification__alarm', 'notification__recipient', 'notification__channel'))
    router = routing.Router(now, alarms)
    queued = []
    for alarm in alarms:
        level = levels.get(alarm.pk, 0)
        if router.next_level(alarm, level) is not None:
            continue                                                        # it goes to the next level (`_route`)
        for user, channel, rule in router.deliveries(alarm, level):
            if (alarm.pk, user.pk, channel) not in waiting:
                waiting.add((alarm.pk, user.pk, channel))
                queued.append(Notification(alarm=alarm, recipient=user, channel=channel, level=level, rule=rule,
                                           queued_at=now, kind=NotificationKind.REPEATED,
                                           round=found[alarm.pk]['rounds'] + 1))
    summary.queued += len(services.queue_many(queued))


def _unsuppressed(alarms):
    """The alarms whose people are notified: all but a warning level while the same subject's critical level is open (a
    unit's quantity, a device's clock)
    (ISA-18.2: the low level under the low-low one); it is still raised and recorded, and notified once the critical
    clears with the warning still open."""
    # A water level's unit is its subject's (`water:unit:<unit>:...`), never its point's: a unit read at its system has
    # its levels at the loop point or at none (review 5 of fresh-rule, M1). The alarm keeps that unit when it opens
    # (alarms/place.py reads it from the subject's key: one reading of a key, review 3, S10).

    def subject(alarm):
        """The subject of a level, or None for an alarm that has no levels: a unit's quantity (cross review F7: the
        unit, never the point that stood for it), or a device's clock."""
        if alarm.source == Source.WATER_LIMIT:
            unit = str(alarm.unit_id) if alarm.unit_id else (str(alarm.point.unit_id) if alarm.point_id else None)
            return 'water', unit, sources.slot_of(alarm.parameter)
        if alarm.parameter == sources.DEVICE_CLOCK:
            return 'clock', alarm.device_id
        return None
    critical = {subject(alarm) for alarm in alarms if alarm.severity == Severity.CRITICAL} - {None}
    return [alarm for alarm in alarms if not (alarm.severity == Severity.WARNING and subject(alarm) in critical)]


def _step(name, summary, work):
    """Runs one step of a pass in its own transaction under the loop's lock; a failure rolls back that step alone, is
    logged with its traceback and counted, and the next step runs (alarm plan, defect 5)."""
    try:
        with transaction.atomic():
            _lock()
            work()
    except Exception:
        logger.exception('The alarm step %r failed; the pass went on with the others.', name)
        summary.failed_steps.append(name)


def _untold(now):
    """The criticals that came and went before a notification of them was written: the notify step was failing, or the
    worker died between recording and notifying (audit of 2026-12-26, ALM-V2: "never dropped" held only from the
    notification on). Those cleared within the time a critical is still told on its own (outbox.SUMMARY_AFTER), once:
    their notification says "Critical, now cleared". Not the alarm system's word that alarms reach nobody, over by
    then: the alarms it was about are told themselves."""
    return list(Alarm.objects.filter(severity=Severity.CRITICAL, clearance__cleared_at__gte=now - outbox.SUMMARY_AFTER)
                .exclude(source=Source.SYSTEM, parameter__in=(routing.UNREACHED, routing.NO_RULES, routing.NO_CHANNEL))
                .filter(~Exists(Notification.objects.filter(alarm=OuterRef('pk'))),
                        ~Exists(Acknowledgement.objects.filter(alarm=OuterRef('pk'))))
                .select_related('point').order_by('opened_at', 'id'))


def notify(now, summary, rules):
    """The pass's notify step: the open, unacknowledged alarms routed to their people, reminded and told again
    (`_route`, `_remind`, `_repeat`), the snoozed ones held, and the criticals that cleared untold (`_untold`). It reads
    the open alarms (alarms.models OPEN) and the acknowledgements of those, each by its key, never every alarm, clearance
    and acknowledgement ever recorded (review 1, F1)."""
    # A warning waits for its critical while that is open, acknowledged or not (audit of 2026-12-26, ALM-9: an answered
    # critical sent its own warning at once).
    waiting = [alarm for alarm in _unsuppressed(list(
        Alarm.objects.filter(OPEN).annotate(seen=Exists(Acknowledgement.objects.filter(alarm=OuterRef('pk'))))
        .select_related('point').order_by('opened_at', 'id'))) if not alarm.seen]
    ids = [alarm.pk for alarm in waiting]
    snoozed = read.snoozes(ids, now)               # raised and kept, never notified nor escalated while snoozed
    ended = read.ended(ids, now)
    told = [alarm for alarm in waiting if alarm.pk not in snoozed]
    _route(told + _untold(now), now, summary, rules, {alarm_id: row.ends_at() for alarm_id, row in ended.items()})
    _remind(told, now, summary, ended)
    _repeat(told, now, summary, rules)


def run_once(now=None, outside=None, unchecked=None):
    """One pass at `now`; returns its Summary. `outside`: {name: whether it failed} of the alarm system's steps that run
    outside the pass (the worker's sender, 'send'; its queues' check, 'queues'): supervised with the pass's own, a
    failed one is in the Summary's failed steps, and one not looked at yet (None: the queues before their first check
    under this lead) neither raises nor clears its alarm. `unchecked` (from, to): the worker's first pass after a
    stretch with none (sources.supervise raises it)."""
    now = now or timezone.now()
    summary = Summary()
    freshness.forget()          # the water's staleness rules as they are now (farm/water/freshness.py)
    rules = alarm_rules.current()

    def count(found):
        summary.opened += found[0]
        summary.cleared += found[1]

    # The silent oxygen probes and where the oxygen is known all the same: read once, for the sensor rules and the
    # alarm system's warnings of this pass (sensors.alarms.OxygenPass).
    oxygen = sensor_alarms.OxygenPass(now)
    # Whose confidential work a place is or was (no alarm of the farm says what a trial measured): read once, likewise.
    works = sealing.PlaceWorks()
    steps = [('sensor rules', lambda: sensor_alarms.evaluate(now, oxygen, rules.off_delay, works)),
             ('sensor events', lambda: count(sources.sensor_events())),
             ('water', lambda: count(sources.water(now, rules, oxygen, works))),
             ('device clocks', lambda: count(sources.device_clocks(now, rules))),
             ('handed over', lambda: count(sources.hand_over(now, works))),
             ('notify', lambda: notify(now, summary, rules))]
    for name, work in steps:
        _step(name, summary, work)
    # Last, after the steps whose failure it alarms: a failed step's alarm is on the page at once, and notified on the
    # next pass (this pass's notify step has run).
    outside = outside or {}
    summary.failed_steps += [name for name, failed in outside.items() if failed]
    unlooked = [name for name, failed in outside.items() if failed is None]
    _step('supervision', summary, lambda: count(sources.supervise(now, rules, [name for name, _work in steps]
                                                                  + list(outside), list(summary.failed_steps),
                                                                  unchecked, unlooked)))
    return summary
