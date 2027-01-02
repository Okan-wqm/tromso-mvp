"""Reading the alarms: whether one is open, acknowledged, at which level, whether anyone could be notified, a
notification's state, whether a transport is connected, who may acknowledge, and an alarm's history in time order. Every
state is read from the append-only rows, never stored. `attention`: what needs a look now, alarms and water together."""
import logging
from dataclasses import dataclass
from datetime import timedelta

from django.db.models import Count, Exists, Max, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce
from django.utils import formats, timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.utils.translation import gettext as _, ngettext

from core import elapsed, sealing
from core.templatetags.dates import site_clock

from .models import (OPEN, RANK, Acknowledgement, AcknowledgementNote, Alarm, AlarmClearance, AlarmShelve, AlarmWorkerStatus, Channel,
                     DeliveryAttempt, Escalation, Notification, NotificationKind, OutboxEntry, Outcome, RecipientRule,
                     Source)
from .rules import current as current_rules
from .transports import connected_channels

ACKNOWLEDGE = 'alarms.change_alarm'
SHELVE = 'alarms.add_alarmshelve'
WORST_FIRST = sorted(RANK, key=RANK.get, reverse=True)
QUEUED, SENT, FAILED = 'queued', 'sent', 'failed'
logger = logging.getLogger(__name__)


def is_open(alarm):
    return not AlarmClearance.objects.filter(alarm=alarm).exists()


def acknowledged(alarm):
    return Acknowledgement.objects.filter(alarm=alarm).exists()


def level(alarm):
    """The level the alarm is at: 0, or the last level it was escalated to."""
    return Escalation.objects.filter(alarm=alarm).aggregate(top=Max('level'))['top'] or 0


def nobody_notified(alarm):
    """Whether no notification was queued for it at all: nobody to notify (no recipient rule reaches it)."""
    return not Notification.objects.filter(alarm=alarm).exists()


def through_critical(alarms):
    """{alarm id} of `alarms` that have no notification of their own because the critical alarm of the same value had them: a
    warning is not notified while its critical is open (engine `_unsuppressed`). An open one waits for a critical that is open
    now; a cleared one for a critical that was still open when it cleared. The pages said "Nobody to notify" of these, in
    red, while the people were told of the critical one."""
    from . import sources

    warnings = {alarm.pk: levels for alarm in alarms if alarm.severity == 'warning' and (levels := sources.levels_of(alarm))}
    if warnings:
        told = set(Notification.objects.filter(alarm__in=warnings).values_list('alarm_id', flat=True))
        warnings = {pk: levels for pk, levels in warnings.items() if pk not in told}
    if not warnings:
        return set()
    ends = {alarm.pk: _until(alarm) for alarm in alarms if alarm.pk in warnings}
    cleared = [end for end in ends.values() if end is not None]
    then = OPEN | Q(clearance__cleared_at__gte=min(cleared), opened_at__lte=max(cleared)) if cleared else OPEN
    units = {place for kind, place, *_slot in warnings.values() if kind == 'water' and place}
    devices = {place for kind, place, *_slot in warnings.values() if kind == 'clock'}
    criticals = {}
    for critical in Alarm.objects.filter(
            then, Q(source=Source.WATER_LIMIT) & (Q(unit__in=units) | Q(unit=None, point__unit__in=units))
            | Q(source=Source.SYSTEM, device__in=devices), severity='critical').select_related('point', 'clearance'):
        criticals.setdefault(sources.levels_of(critical), []).append((critical.opened_at, _until(critical)))

    def covered(pk):
        end = ends[pk]
        return any(until is None and (end is None or opened <= end) or None not in (until, end) and opened <= end <= until
                   for opened, until in criticals.get(warnings[pk], ()))
    return {pk for pk in warnings if covered(pk)}


def mark_untold(alarms):
    """Sets on each alarm `untold`: why no notification of it is written though that is no "Nobody to notify": 'critical',
    its people were told of the critical alarm of the same value (`through_critical`); 'next', no pass has asked yet whom it
    goes to: the one that opened it still runs, or, for the alarm system's own, the next one will (they are raised after
    the step that tells people, engine.run_once); '' for any other. Returns the alarms."""
    alarms = list(alarms)
    through = through_critical(alarms)
    worker = AlarmWorkerStatus.objects.order_by('-started_at').first()
    ended = worker and worker.last_pass_at                        # written when the pass is over, its length beside it
    began = ended and ended - timedelta(milliseconds=worker.last_pass_ms or 0) - timedelta(seconds=1)     # and its writing
    for alarm in alarms:
        early = bool(ended) and alarm.opened_at >= (began if alarm.source == Source.SYSTEM else ended)
        alarm.untold = 'critical' if alarm.pk in through else 'next' if early and nobody_notified(alarm) else ''
    return alarms


def _until(alarm):
    """When an alarm cleared, or None while it is open."""
    clearance = getattr(alarm, 'clearance', None)
    return clearance and clearance.cleared_at


def persists(alarm, seen):
    """Whether an alarm's notification is tried until it is sent, never given up: a critical one while nobody has
    acknowledged its alarm (`seen`), open or cleared (N7: clearing does not end it). The outbox's rule and the page's."""
    return alarm.severity == 'critical' and not seen


def status(notification):
    """'sent' once a transport took it (or a flood message covered it); 'failed' once its severity's delivery attempts
    failed, for a critical alarm's only once the alarm is acknowledged (`persists`: until then it is tried again); else
    'queued'."""
    attempts = DeliveryAttempt.objects.filter(notification=notification)
    if attempts.filter(outcome__in=[Outcome.SENT, Outcome.GROUPED]).exists():
        return SENT
    if not OutboxEntry.objects.filter(notification=notification).exists():
        return FAILED                          # given up: its attempts used up, or its alarm cleared before the first
    failed = attempts.filter(outcome=Outcome.FAILED).count()
    alarm = notification.alarm
    used_up = failed >= current_rules().delivery_attempts(alarm.severity)
    return FAILED if used_up and not persists(alarm, acknowledged(alarm)) else QUEUED


def connected():
    """{channel: whether a transport is connected for it}, for the pages' notice that nothing is sent."""
    channels = connected_channels()
    return {channel.value: channel.value in channels for channel in Channel}


def rules_naming_outsiders():
    """The active recipient rules that name a person who does not hold Oversee (landing review 4, R6): an alarm on a
    confidential experiment's tanks reaches of a rule's people only those who work on that experiment or hold Oversee,
    and goes to the experiment's lead and the Oversee holders when none does. Said on the rules' page, so the admin can
    fix the rule. A fact of the configuration alone (the rules, the roles, who holds Oversee), said whether or not a
    confidential experiment runs now (landing review 5, N4: a warning that came and went with one would tell everyone
    who reads the rules that one runs, and since which day); nothing sealed is read."""
    from django.contrib.auth import get_user_model

    from core import sealing
    provider = sealing.provider()
    if provider is None or not hasattr(provider, 'holders'):
        return []
    holders = set(provider.holders().values_list('pk', flat=True))
    rules = list(RecipientRule.objects.filter(is_active=True).select_related('user', 'role'))
    members = {}
    for group, user in get_user_model().groups.through.objects.filter(
            group__in={rule.role_id for rule in rules if rule.role_id}, user__is_active=True).values_list(
            'group', 'user'):
        members.setdefault(group, set()).add(user)
    return [rule for rule in rules
            if ({rule.user_id} if rule.user_id else members.get(rule.role_id, set())) - holders]


@dataclass(frozen=True)
class Step:
    """One step of who would be told (`told_now`): how long after the alarm opens, its level, the names, and how many more
    are on shift whom the reader may not know of."""
    after: object
    level: int
    names: list
    unnamed: int


def _asked(router, severity):
    """[(name, site, the ordinary alarm of `severity` there: routing.Asked)]: the places whose alarms the rules are asked
    about: every site, and every department a rule names (its alarms reach others besides)."""
    from farm.models import ProductionDepartment, Site

    from .routing import Asked
    departments = {}
    for department in ProductionDepartment.objects.filter(
            pk__in={rule.production_department_id for rule in router.rules}).order_by('name'):
        departments.setdefault(department.site_id, []).append(department)
    return [(f'{site} › {department.name}' if department else str(site), site,
             Asked(severity, site.pk, department and department.pk))
            for site in Site.objects.order_by('name') for department in (None, *departments.get(site.pk, []))]


def told_now(user, now=None):
    """[([places], [(severity, [Step])])]: whom the recipient rules name for an alarm opened at `now`, and after them while
    nobody acknowledges it (no step at all: nobody, at any level), for every site and every department a rule names, the
    places with the same answer together. The question of the outbox put before the alarm: `routing.Router` answers both.
    It is about ordinary alarms: nothing sealed is read, and whom one on a confidential experiment reaches is another
    question (`rules_naming_outsiders`).

    Who is on shift is said by name only of the people whose being on duty `user` may know (hr.scope.duty_known); of the
    others it is counted. Whoever a rule names always, on shift or not, is named: the rules are what the page shows."""
    from core.people import person_name
    from hr.scope import duty_known

    from .routing import Router
    now = now or timezone.now()
    rules, router = current_rules(), Router(now, [])
    asked = [(place, severity, router.path(alarm, rules.escalation_after(severity)))
             for severity in WORST_FIRST for place, _site, alarm in _asked(router, severity)]
    known = duty_known(user, {person.pk for _place, _severity, path in asked for _after, _level, people in path
                              for person, rule in people if rule.on_shift_only})
    answers = {}
    for place, severity, path in asked:
        steps = []
        for after, level, people in path if any(people for _after, _level, people in path) else ():     # else: nobody
            names = [person_name(person) for person, rule in people if not rule.on_shift_only or person.pk in known]
            steps.append(Step(after, level, sorted(names), len(people) - len(names)))
        answers.setdefault(place, []).append((severity, steps))
    together = []
    for place, answer in answers.items():
        same = next((places for places, told in together if told == answer), None)
        if same is None:
            together.append(([place], answer))
        else:
            same.append(place)
    return together


@dataclass(frozen=True)
class EmptyShift:
    """Alarms of `severity` at `places` count on people on shift and none of them is, some time in the next `days`.

    `level`: the one level that names nobody then while another names somebody always, or None: no rule names anybody then,
    at any level. `cannot`: the rules name nobody who can ever be on shift (no active person with an employee record); else
    `empty`, the stretches the plan leaves without any of them, and `unplanned`, those it says nothing about yet. `site`: the
    clock the times are read on."""
    severity: object
    places: list
    site: object
    level: int | None
    days: int
    cannot: bool
    empty: list
    unplanned: list

    @property
    def where(self):
        """The places, the severity and the level it is about: "Bergen · Critical · level 0"."""
        return ' · '.join([', '.join(self.places), str(self.severity.label),
                           *([_('level %(level)s') % {'level': self.level}] if self.level is not None else [])])

    @property
    def said(self):
        """Its sentences, the same on every page that says it: when nobody is on shift, when the plan says nothing yet, and what
        an alarm does then."""
        if self.cannot:
            found = [_('The alarm recipient rules tell only people on shift and name nobody who can be: no active person with an '
                       'employee record.')]
        else:
            found = [*self._stretches(_('Nobody the alarm recipient rules name is on shift from %(start)s to %(end)s.'), self.empty),
                     *self._stretches(_('The shift schedule has no plan yet for the people they name from %(start)s to %(end)s.'),
                                      self.unplanned)]
        return [*found, _('An alarm then reaches nobody by these rules.') if self.level is None else
                _('An alarm then goes past this level at once, to the people of the others.')]

    def _stretches(self, words, gaps):
        """The first of them in words, on the site's clock, and how many more there are."""
        def shown(moment):
            return formats.date_format(site_clock(moment, self.site), 'DATETIME_FORMAT')
        more = len(gaps) - 1
        return [*(words % {'start': shown(gap.start), 'end': shown(gap.end)} for gap in gaps[:1]),
                *([ngettext('And %(count)s more time in the next %(days)s days.', 'And %(count)s more times in the next %(days)s days.',
                            more) % {'count': more, 'days': self.days}] if more > 0 else [])]


def empty_shifts(now=None, planner=None):
    """[EmptyShift]: when nobody is on shift whom the recipient rules count on, so far ahead as each severity's rule says
    (Alarm severity rules; 0: never). Asked only where a rule tells people on shift only and none beside it tells somebody
    always; the plan is read by hr.read.DutyRoster alone. `planner`: only what this person can mend on the Shift schedule,
    the times without anybody of whom they reach one (hr.scope.team)."""
    from hr.models import Employee
    from hr.read import DutyRoster
    from hr.scope import team

    from .routing import Router
    now = now or timezone.now()
    router = Router(now, [])
    if not any(rule.on_shift_only for rule in router.rules):
        return []
    rules, asked = current_rules(), {}
    for severity in WORST_FIRST:
        for place, site, alarm in _asked(router, severity) if rules.shift_ahead(severity) else ():
            reaching = router.reaching(alarm)
            always = {rule.level for rule in reaching if not rule.on_shift_only and router.people(rule)}
            levels = sorted({rule.level for rule in reaching if rule.on_shift_only} - always)
            for level in levels if always else [None] if levels else ():
                accounts = {pk for each in (levels if level is None else [level])
                            for pk in router.named(alarm, each, whoever=True)}
                key = (level, frozenset(accounts), site.timezone)
                if not any(other[1:] == key and place in found[0] for other, found in asked.items()):   # a worse one says it
                    asked.setdefault((severity, *key), ([], site))[0].append(place)
    everybody = {pk for _severity, _level, accounts, _zone in asked for pk in accounts}
    if planner is not None:
        reached = set(team(planner).filter(user__in=everybody).values_list('user', flat=True))
        asked = {key: found for key, found in asked.items() if key[2] & reached}
    rosters, found = {}, []
    for (severity, level, accounts, _zone), (names, site) in asked.items():
        ahead = rules.shift_ahead(severity)
        if ahead not in rosters:
            rosters[ahead] = DutyRoster(now, now + ahead, Employee.objects.filter(user__in=everybody))
        roster = rosters[ahead]
        cannot = not accounts & {person.user_id for person in roster.people}
        gaps = [] if cannot else roster.gaps(accounts)
        if cannot or gaps:
            empty, unplanned = ([gap for gap in gaps if gap.no_plan is said] for said in (False, True))
            found.append(EmptyShift(severity, names, site, level, ahead.days, cannot, empty, unplanned))
    return [each for each in found if planner is None or not each.cannot]


def empty_shifts_for(user, now=None):
    """The `empty_shifts` a person is told of: all of them, who reads the alarm recipients; only what they can mend, who plans
    shifts; none, anyone else."""
    if user.has_perm('alarms.view_recipientrule'):
        return empty_shifts(now)
    return empty_shifts(now, planner=user) if plans_shifts(user) else []


def plans_shifts(user):
    """Whether they plan people on the Shift schedule."""
    return any(user.has_perm(f'hr.{verb}_shiftassignment') for verb in ('add', 'change'))


def may_acknowledge(user, alarm):
    """Who may say they saw an alarm: who holds Alarms: Edit, or a person one of its notifications went to."""
    return alarm is not None and alarm.pk in acknowledgeable(user, [alarm])


def acknowledgeable(user, alarms):
    """{alarm id} of `alarms` that `user` may acknowledge (the one rule, `may_acknowledge`), in one query at most
    however many: a page of alarm events asks it once (the landing review, m-9)."""
    alarms = [alarm for alarm in alarms if alarm is not None]
    if not alarms:
        return set()
    if user.has_perm(ACKNOWLEDGE):
        return {alarm.pk for alarm in alarms}
    return set(Notification.objects.filter(alarm__in=alarms, recipient=user).values_list('alarm_id', flat=True))


def note_of(ack):
    """The note in force on an acknowledgement: the last one written (each replaces the one before it), or None."""
    return AcknowledgementNote.objects.filter(acknowledgement=ack).order_by('-id').first()


def _in_force(now):
    """The snoozes in force at `now`: begun, not past their `until`, not ended by then. One stamped ahead of the clock,
    which was set back since, has ended (`ended`): how much of it is left is not known, and it never comes into force
    again when the clock reaches it (its people were told it ended before it "began": ALM-4)."""
    return (Q(shelved_at__lte=now, until__gt=now)
            & ~Q(pk__in=AlarmShelve.objects.filter(end__ended_at__lte=now).values('pk'))
            & ~Exists(Notification.objects.filter(shelve=OuterRef('pk'), kind=NotificationKind.RESUMED,
                                                  queued_at__lt=OuterRef('shelved_at'))))


def snoozes(alarm_ids, now):
    """{alarm id: its snooze in force at `now`}."""
    return {row.alarm_id: row for row in AlarmShelve.objects.filter(_in_force(now), alarm__in=alarm_ids)
            .select_related('user')}


def ended(alarm_ids, now):
    """{alarm id: its last snooze that has ended by `now`} (its time out, ended early, or stamped ahead of a clock set
    back since: `_in_force`)."""
    found = {}
    for row in AlarmShelve.objects.filter(alarm__in=alarm_ids).select_related('end'):
        over = row.ends_at() <= now or elapsed.ahead(row.shelved_at, now)
        if over and (row.alarm_id not in found or row.ends_at() > found[row.alarm_id].ends_at()):
            found[row.alarm_id] = row
    return found


def resumed(alarm_ids, now):
    """{alarm id: when its last snooze ended}, for the alarms a snooze of which has ended by `now`: their escalation
    time is counted again from then."""
    return {alarm_id: row.ends_at() for alarm_id, row in ended(alarm_ids, now).items()}


def may_snooze(user, alarm, now=None):
    """Whether `user` may snooze the alarm now (Alarm snoozes: Create; an open alarm with none in force)."""
    from .health import OWN_HEALTH
    return (user.has_perm(SHELVE) and is_open(alarm) and not (alarm.source == 'system' and alarm.parameter in OWN_HEALTH)
            and alarm.pk not in snoozes([alarm.pk], now or timezone.now()))


def listing(state='open', now=None):
    """The alarms for the page, open ones first, each with its state annotated (and until when it is snoozed, if it
    is); `state` 'open' or 'all'."""
    now = now or timezone.now()
    alarms = Alarm.objects.select_related('site', 'production_department', 'point', 'clearance').annotate(
        is_cleared=Exists(AlarmClearance.objects.filter(alarm=OuterRef('pk'))),
        acknowledgements_count=Count('acknowledgements', distinct=True),
        notifications_count=Count('notifications', distinct=True),
        top_level=Max('escalations__level'),
        snoozed_until=Subquery(AlarmShelve.objects.filter(_in_force(now), alarm=OuterRef('pk')).values('until')[:1]))
    if state == 'open':
        alarms = alarms.filter(OPEN)
    return alarms.order_by('is_cleared', '-opened_at', '-id')


# How far behind the newest alarm the ones counted once for good end: no alarm numbered that long ago is still unwritten.
SETTLED = 1000
# How much of the signature of what was counted the address carries.
SIGNED = 16


class Listed:
    """The alarms of the page as django.core.paginator asks for them, `listing`'s rows in its order, read so that ten years
    of them cost what a week does (the list asks for itself every 30 s): the open ones from their own queue, the cleared
    ones newest first by the index of `opened_at`, and what `listing` adds to a row (its counts, its snooze) for the
    page's alarms only. Every alarm there is (`state` 'all') is counted once: `counted` says up to which alarm and how
    many, and the next look counts the ones after it. It is signed with what the person may read (core.sealing.reach_key):
    a count made for another reach, or typed into the address, is made anew."""

    def __init__(self, state='open', counted='', now=None):
        self.state, self.counted, self.now = state, counted, now or timezone.now()
        self.open = list(Alarm.objects.filter(OPEN).order_by('-opened_at', '-id').values_list('pk', flat=True))

    def count(self):
        if self.state == 'open':
            return len(self.open)
        upto, below = self._counted()
        self.counted = self._signed(upto, below)
        return below + Alarm.objects.filter(pk__gt=upto).count()

    def _counted(self):
        numbers = self.counted.split('.')[:2]
        if len(numbers) == 2 and all(each.isdecimal() for each in numbers) \
                and constant_time_compare(self.counted, self._signed(*numbers)):
            return int(numbers[0]), int(numbers[1])
        newest = Alarm.objects.order_by('-pk').values_list('pk', flat=True).first() or 0
        upto = max(newest - SETTLED, 0)
        return upto, Alarm.objects.filter(pk__lte=upto).count()

    @staticmethod
    def _signed(upto, below):
        said = f'{upto}.{below}'
        return f'{said}.{salted_hmac("alarms.read.Listed", f"{said}.{sealing.reach_key()}", algorithm="sha256").hexdigest()[:SIGNED]}'

    def __getitem__(self, cut):
        ids = self.open[cut]
        missing = cut.stop - cut.start - len(ids)
        if self.state != 'open' and missing > 0:
            after = max(cut.start - len(self.open), 0)
            ids += Alarm.objects.exclude(pk__in=self.open).order_by('-opened_at', '-id').values_list(
                'pk', flat=True)[after:after + missing]
        found = {alarm.pk: alarm for alarm in listing('all', self.now).filter(pk__in=ids)}
        return [found[pk] for pk in ids if pk in found]


def open_criticals():
    """[(id, what it is about)] of the open critical alarms, the newest first, whatever the list on the screen shows: what a
    screen reader is told of when one is new (templates/alarms/_criticals.html)."""
    return [(alarm.pk, alarm.said) for alarm in Alarm.objects.filter(OPEN, severity='critical').order_by('-opened_at', '-id')
            .only('summary', 'words')]


@dataclass(frozen=True)
class Event:
    at: object
    kind: str            # opened, notified, delivered, escalated, acknowledged, noted, snoozed, snooze_ended, cleared
    row: object
    state: str = ''      # a notification's: queued, sent or failed; a note's: corrected (another replaced it)


def history(alarm):
    """Everything that happened to an alarm, in time order."""
    events = [Event(alarm.opened_at, 'opened', alarm)]
    for notification in alarm.notifications.select_related('recipient', 'rule').prefetch_related('attempts'):
        events.append(Event(notification.queued_at, 'notified', notification, status(notification)))
        events += [Event(attempt.attempted_at, 'delivered', attempt) for attempt in notification.attempts.all()]
    events += [Event(escalation.escalated_at, 'escalated', escalation) for escalation in alarm.escalations.all()]
    for ack in alarm.acknowledgements.select_related('user', 'notification').prefetch_related('notes'):
        events.append(Event(ack.acknowledged_at, 'acknowledged', ack))
        notes = [*ack.notes.all()]
        corrected = {note.replaces_id for note in notes}
        events += [Event(note.written_at, 'noted', note, 'corrected' if note.pk in corrected else '') for note in notes]
    for shelve in alarm.shelves.select_related('user', 'end', 'end__user'):
        events.append(Event(shelve.shelved_at, 'snoozed', shelve))
        if getattr(shelve, 'end', None) is not None:
            events.append(Event(shelve.end.ended_at, 'snooze_ended', shelve.end))
    clearance = AlarmClearance.objects.filter(alarm=alarm).first()
    if clearance is not None:
        events.append(Event(clearance.cleared_at, 'cleared', clearance))
    order = ['opened', 'notified', 'delivered', 'escalated', 'acknowledged', 'noted', 'snoozed', 'snooze_ended', 'cleared']
    return sorted(events, key=lambda event: (event.at, order.index(event.kind)))


@dataclass(frozen=True)
class Attention:
    """What needs a look now, for the new look's status strip (core/ui.py) and a page's open-alarms figure, on every site
    or on one: the open alarms, and every stocked unit on rungs 1 to 4 of the monitoring cards' own ladder by the one
    rule the cards apply (monitoring.read.upper_state: its water, its stock over capacity, an estimate that says weigh
    now), so it never says "no open alarms" while a unit is critical whose alarm is not raised yet, over capacity, due to
    be weighed now, blind (an old or missing temperature or oxygen, no point at all) or unjudged (no limit for its fish).
    It is worked out with every section shown, as a card is for a person who may read them all (a person who may not
    read the water sees no blind or unjudged card); the notes (a withdrawal, weigh soon, an open health event) are not
    counted.
    `farm_wide`: the open alarms that belong to no site (the live values cannot be read, an alarm step failed, the rules
    incomplete); a site's count holds them too, as they are about every site. `unreadable`: units whose water could not
    be read at all (each read on its own, as the engine does), whose feeding could not be read (unless their water is
    critical), or whose state could not be worked out: never counted as fine. `units`: (unit id, rung) of each
    stocked unit, for a caller (and the tests) to compare with the cards. `unalarmed`: the stocked units whose water is
    critical or past a warning (the rungs the engine raises a water alarm for) with no open alarm of their own of that
    level: a critical one needs a critical, whatever warning is open about it; nothing is said of a rung the
    engine never raises an alarm for (blind, no limit, over capacity, weigh now)."""
    alarms: int = 0
    alarms_critical: int = 0
    farm_wide: int = 0
    critical: int = 0
    warning: int = 0
    blind: int = 0
    unjudged: int = 0
    unreadable: int = 0
    units: tuple = ()
    unalarmed: int = 0

    @property
    def status(self):
        if self.alarms_critical or self.critical:
            return 'critical'
        if self.alarms or self.warning or self.blind or self.unjudged or self.unreadable:
            return 'warning'
        return ''

    @property
    def quiet(self):
        """Nothing open, and every stocked unit OK or a note on the cards: the only case "No open alarms" may be said."""
        return not self.status


UNREADABLE = 'unreadable'
CACHE_KEY = 'alarms.read.attention'


def open_alarms():
    """[(site id or None, severity, the unit it is about or None)] of the open alarms (not cleared: listing('open')'s rule,
    without its annotations): the unit it kept when it opened (alarms/place.py; a unit read at its system has no point of
    its own), else its point's (audit of 2026-12-26, ALM-6)."""
    return list(Alarm.objects.filter(OPEN).values_list('site_id', 'severity', Coalesce('unit_id', 'point__unit_id')))


def _each(what, units, read):
    """({unit id: what `read(units)` says of it}, [the ids of the units it could not be read for]): one read for all of
    them; when it fails, each unit on its own (a savepoint each), so one unit that cannot be read never hides the others
    (as alarms/sources.py `_read` does for the engine). `what` names it in the log."""
    from django.db import transaction

    try:
        with transaction.atomic():
            return read(units), []
    except Exception:
        logger.exception('The %s of the units could not be read at once; each unit is read on its own.', what)
    found, failed = {}, []
    for unit in units:
        try:
            with transaction.atomic():
                found.update(read([unit]))
        except Exception:
            logger.exception('The %s of unit %s could not be read.', what, unit)
            failed.append(unit.pk)
    return found, failed


def _unit_water(units, now):
    """{unit id: [PointWater]} of the units' points (the middle one first), and [the ids of the units that could not be
    read] (`_each`)."""
    from farm.water import read as water_read
    return _each('water', units, lambda some: water_read.points_water(some, now, middle_only=[unit.pk for unit in some]))


def _unit_feeding(units, held):
    """{unit id: UnitFeeding with today's ration alone} (farm.feeding.read.rations_today, the cards' own), and [the ids of
    the units it could not be read for] (`_each`): what says whether a unit's estimate needs weighing now. No feed
    conversion and no last feeding: the strip says neither."""
    from farm.feeding import read as feeding_read
    from farm.stock.dates import local_today

    def rations(some):
        today = {unit.pk: local_today(unit) for unit in some}
        return {pk: feeding_read.UnitFeeding(today[pk], ration=day)
                for pk, day in feeding_read.rations_today({pk: held[pk] for pk in today}).items()}
    return _each('feeding', units, rations)


def _key():
    from core import sealing
    return ':'.join(filter(None, (CACHE_KEY, sealing.reach_key())))


def attention_kept():
    """What `attention()` read in the last seconds, or None: what a page may say at once when it is drawn (core/ui.py `context`),
    without waiting for every unit's water to be read."""
    from django.conf import settings
    from django.core.cache import cache

    found = cache.get(_key()) if settings.ATTENTION_CACHE_SECONDS else None
    return None if found is None else _count(*found)


def snapshot(now=None):
    """(open alarms, [(unit id, site id, rung, its water's level: 'critical', 'warning' or '')] of every stocked
    unit): what `attention` counts, read once. Without `now` it is kept for settings.ATTENTION_CACHE_SECONDS, so a farm's open pages ask the database once in that time, not
    once each. It is read through the sealed managers (the units, the alarms), so it is kept per what the person reads
    (core.sealing.reach_key: one copy for everyone from whom nothing is hidden, one per set of hidden work): a count
    made for a lead is never served to an outsider, nor an outsider's to the people who keep the fish (review L3)."""
    from django.conf import settings
    from django.core.cache import cache

    from farm.stock.read import read_once

    seconds = settings.ATTENTION_CACHE_SECONDS
    key = _key()
    if now is None and seconds:
        kept = cache.get(key)
        if kept is not None:
            return kept
    with read_once():                 # its stock, its rations and its estimates fold the same fish
        found = _snapshot(now)
    if now is None and seconds:
        cache.set(key, found, seconds)
    return found


def _snapshot(now):
    from django.utils import timezone

    from farm.models import Tank
    from farm.stock import read as stock_read

    now = now or timezone.now()
    units = list(Tank.objects.select_related('production_department__site'))
    held = stock_read.stock_of(units) if units else {}
    stocked = [unit for unit in units if unit.pk in held]
    # A unit whose fish data the person may not read keeps its water's rung, as the monitoring wall keeps its card,
    # without the fish's (sealing-hotfix REVIEW-1 M-2).
    sealed = stock_read.withheld(units) if units else frozenset()
    watched = [unit for unit in units if unit.pk in held or unit.pk in sealed]
    water, failed = _unit_water(watched, now) if watched else ({}, [])
    feeding, unfed = _unit_feeding(stocked, held) if stocked else ({}, [])
    if stocked:
        # the Over state at the estimate now, as the cards read it (REVIEW-06-08 M2; H1 of REVIEW-1 of core-fixes-5: the
        # one reader, as the system), from the walk just made when it is the system's
        from farm.feeding import read as feeding_read
        feeding_read.with_estimates({unit.pk: held[unit.pk] for unit in stocked},
                                    days={pk: found.ration for pk, found in feeding.items()} if feeding else None)
    rungs = []
    for unit in watched:
        site = unit.production_department.site_id if unit.production_department_id else None
        rungs.append((unit.pk, site, *_rung(unit, held.get(unit.pk), water, feeding, failed, unfed, now)))
    return open_alarms(), rungs


def _rung(unit, own, water, feeding, failed, unfed, now):
    """(the rung of one stocked unit, its water's level 'critical', 'warning' or '': what the engine raises a water alarm
    for). The rung is monitoring.read.upper_state's, OK below it, or UNREADABLE: its water could not be read, its feeding
    could not be read and its water is not critical, or working it out raised (logged). Each unit on its own, so one never
    hides the others and the strip never answers 500 for one."""
    from farm.stock.dates import local_today
    from monitoring import read as monitoring_read

    if unit.pk in failed:
        return UNREADABLE, ''
    try:
        rungs = monitoring_read.water_rungs(monitoring_read.middle_of(water.get(unit.pk, ())), now)
        watered = 'critical' if rungs.critical else 'warning' if rungs.warning else ''
        if unit.pk in unfed and not rungs.critical:
            return UNREADABLE, watered
        drift = monitoring_read.weigh(monitoring_read.lines_of(own, feeding.get(unit.pk), local_today(unit)))
        state = monitoring_read.upper_state(rungs, own is not None and own.over_capacity, drift)
    except Exception:
        logger.exception('The state of unit %s could not be worked out.', unit)
        return UNREADABLE, ''
    return (state.key if state is not None else monitoring_read.OK), watered


def _count(alarms, rungs, site=None, every=True):
    keep = (lambda each: True) if every else (lambda each: each == site)
    here = [severity for each, severity, _unit in alarms if keep(each) or each is None]
    mine = [(unit, rung) for unit, each, rung, _watered in rungs if keep(each)]
    keys = [rung for _unit, rung in mine]
    alarmed = {(unit, severity) for _each, severity, unit in alarms if unit is not None}
    return Attention(alarms=len(here), alarms_critical=here.count('critical'),
                     farm_wide=sum(1 for each, _severity, _unit in alarms if each is None),
                     unalarmed=sum(1 for unit, each, _rung, watered in rungs
                                   if keep(each) and watered and (unit, 'critical') not in alarmed
                                   and not (watered == 'warning' and (unit, watered) in alarmed)),
                     critical=keys.count('critical'), warning=keys.count('warning'), blind=keys.count('blind'),
                     unjudged=keys.count('unjudged'), unreadable=keys.count(UNREADABLE), units=tuple(mine))


def attention_all(now=None):
    """(the farm's Attention, {site id: Attention}) from ONE reading of the water (`snapshot`, kept for every viewer): what
    a page that shows the farm and its sites (the company overview) asks once. Each site's count holds the farm-wide
    alarms too (`farm_wide` says how many of its alarms they are); a site with no stocked unit and no alarm of its own is
    not listed (`attention(site=...)` gives it, the farm-wide alarms only). A unit or an alarm on no site is in the farm's
    figure only."""
    alarms, rungs = snapshot(now)
    sites = ({each for _unit, each, _rung, _watered in rungs if each is not None}
             | {each for each, _severity, _unit in alarms if each is not None})
    return _count(alarms, rungs), {each: _count(alarms, rungs, each, every=False) for each in sites}


def attention(now=None, site=None):
    """What needs a look now (Attention), on every site, or on `site` (a Site or its id): the open alarms there, the
    farm-wide ones with them, and its stocked units on the cards' ladder. The one reader of the open alarms for the new
    look's strip, a page's open-alarms figure and a site's count."""
    if site is None:
        return attention_all(now)[0]
    alarms, rungs = snapshot(now)
    return _count(alarms, rungs, getattr(site, 'pk', site), every=False)


def attention_by_site(now=None):
    """{site id: Attention} of every site with a stocked unit or an open alarm (`attention_all`'s second half)."""
    return attention_all(now)[1]


def opened_at(points, start, end, system=None):
    """The alarms opened from `start` to before `end` at these sampling points: a water limit's at the point, a sensor
    rule's on a channel bound there, and with `system` a rule's on a channel bound to the system itself; oldest first.
    The alarms a unit's or a system's water history marks (Tank › Water, System › Water)."""
    here = Q(point__in=points) | Q(sensor_event__binding__point__in=points)
    if system is not None:
        here |= Q(sensor_event__binding__system=system)
    return Alarm.objects.filter(here, opened_at__gte=start, opened_at__lt=end).order_by('opened_at')
