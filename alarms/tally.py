"""Which alarms open most and whom they call (Company › Alarms › Alarms, "What opens most"): the alarms opened on the days
asked, counted by what they are about, so a farm sees which rule or limit to tune.

- **What one line counts** (`Often`): a sensor rule on one channel; a quantity of one unit or system (the dissolved oxygen
  in mg/L and in % is one, alarms.sources `slot_of`); or what the alarm system says of one place. Each severity has its own
  line, as each has its own rules.
- **Each alarm once, in one of three**: a person acknowledged it (at any time, the cleared ones too), it is cleared and
  nobody has, or it is open and nobody has. The three make the times it opened. An alarm is always cleared by the system,
  so "cleared, not acknowledged" is what the system ended without anybody saying they saw it.
- **Notifications** are the ones written for people about these alarms, as the list counts them, whether sent or waiting.
  Whom they were for is the page's to show to who may read the alarm recipients alone.
- Read through the seal (alarms/sealing.py), the names of a rule and its channel too: what a person may not see is in no
  figure, and a line whose rule they may not see is named by its newest alarm, which they may.

The database counts (one statement of the alarms, one of the notifications, by the index of `opened_at`); the names are
read for the lines of the page alone."""
from dataclasses import dataclass, field

from django.contrib.auth import get_user_model
from django.contrib.postgres.aggregates import ArrayAgg
from django.db.models import Case, Count, Exists, F, OuterRef, Q, Value, When
from django.db.models.functions import Coalesce

from .models import OPEN, RANK, Acknowledgement, Alarm, Notification, Source

DAYS = 30              # the days the page opens with: long enough for what comes back every week or two to show
MOST_DAYS = 366        # the most days one page counts (a year), so a mistyped year reads no more


@dataclass(frozen=True)
class Told:
    person: object
    notifications: int
    alarms: int


@dataclass
class Often:
    """One line (the module says what it counts). `newest`: its newest alarm, an id until `named` has read it, and with it
    the `rule` and the `channel` of a sensor rule's line (None where there is none, or none the reader may see)."""
    source: str
    severity: str
    newest: object
    opened: int
    acknowledged: int
    waiting: int                                              # open, and nobody has acknowledged it
    rule: object = None
    channel: object = None
    told: list = field(default_factory=list)                  # [Told], who got most first

    @property
    def cleared(self):
        """Cleared, and nobody has acknowledged it."""
        return self.opened - self.acknowledged - self.waiting

    @property
    def notifications(self):
        return sum(each.notifications for each in self.told)

    @property
    def place(self):
        """The unit or the system it is about (alarms/place.py), or None."""
        alarm = self.newest
        point = alarm.point
        return alarm.unit or (point and point.unit) or alarm.system or (point and point.system)


@dataclass(frozen=True)
class Tally:
    rows: list             # [Often], what opened most first
    people: list           # [Told], who got most first
    alarms: int


def _about(alarm=''):
    """What a line counts together, as columns of an alarm (or of the `alarm__` of a notification)."""
    from farm.water.parameters import SAME_QUANTITY
    from farm.water.read import OXYGEN

    def of(name):
        return F(f'{alarm}{name}')
    ruled = Q(**{f'{alarm}source': Source.SENSOR_RULE})            # by its rule and channel, wherever the probe hung
    unit = Coalesce(of('unit'), of('point__unit'))
    return {
        'by_source': of('source'), 'by_severity': of('severity'),
        'by_parameter': Case(When(**{f'{alarm}parameter__in': list(SAME_QUANTITY)}, then=Value(OXYGEN)),
                             default=of('parameter')),
        'by_rule': of('sensor_event__rule'), 'by_channel': of('sensor_event__channel_no'),
        'by_unit': Case(When(ruled, then=None), default=unit),
        'by_system': Case(When(ruled | Q(by_unit__isnull=False), then=None),
                          default=Coalesce(of('system'), of('point__system'))),
        'by_device': of('device'),
    }


def counted(start, end):
    """The Tally of the alarms opened from `start` to before `end`."""
    about = _about()
    keys, rows = list(about), {}
    for found in (Alarm.objects.filter(opened_at__gte=start, opened_at__lt=end).annotate(
            **about, seen=Exists(Acknowledgement.objects.filter(alarm=OuterRef('pk')))).order_by().values(*keys).annotate(
            opened=Count('pk'), acknowledged=Count('pk', filter=Q(seen=True)),
            waiting=Count('pk', filter=Q(seen=False) & OPEN), newest=ArrayAgg('pk', order_by=['-opened_at', '-pk']))):
        rows[tuple(found[key] for key in keys)] = Often(
            found['by_source'], found['by_severity'], found['newest'][0], found['opened'], found['acknowledged'],
            found['waiting'], found['by_rule'], found['by_channel'])
    everybody = {}
    about = _about('alarm__')
    for found in (Notification.objects.filter(alarm__opened_at__gte=start, alarm__opened_at__lt=end).annotate(**about)
                  .order_by().values(*keys, 'recipient').annotate(written=Count('pk'), of=Count('alarm', distinct=True))):
        row = rows.get(tuple(found[key] for key in keys))
        if row is None:                # its alarm was written since the statement above
            continue
        row.told.append(Told(found['recipient'], found['written'], found['of']))
        written, alarms = everybody.get(found['recipient'], (0, 0))
        everybody[found['recipient']] = (written + found['written'], alarms + found['of'])
    people = get_user_model().objects.in_bulk(everybody)

    def most_first(told):
        return sorted(told, key=lambda each: (-each.notifications, each.person.get_username()))
    for row in rows.values():
        row.told = most_first(Told(people[each.person], each.notifications, each.alarms) for each in row.told)
    return Tally(sorted(rows.values(), key=lambda row: (-row.opened, -RANK[row.severity], -row.newest)),
                 most_first(Told(people[pk], *each) for pk, each in everybody.items()),
                 sum(row.opened for row in rows.values()))


def named(rows):
    """The lines of a page with their newest alarm, rule and channel read."""
    from sensors.models import AlarmRule, Channel
    alarms = Alarm.objects.select_related('site', 'production_department', 'unit', 'system', 'device', 'point__unit',
                                          'point__system').in_bulk([row.newest for row in rows])
    rules = AlarmRule.all_objects.select_related('channel__device').in_bulk([row.rule for row in rows if row.rule])
    channels = {channel.channel_no: channel for channel in Channel.all_objects.select_related('device').filter(
        channel_no__in=[row.channel for row in rows if row.channel is not None])}
    for row in rows:
        row.newest, row.rule, row.channel = alarms[row.newest], rules.get(row.rule), channels.get(row.channel)
    return rows
