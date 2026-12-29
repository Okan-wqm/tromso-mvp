"""Who is notified of an alarm at a level (the recipient rules, alarms.models.RecipientRule): every live, active rule of that
level whose site and production department are the alarm's or every one (an alarm of the alarm system that none
reaches: every rule, `Router.reaching`), and whose least severity the alarm reaches; its
role's active members or its person, if active; with `on_shift_only`, only those on shift now (hr.read.on_shift). A person
reached by several rules is notified once, by the first. The alarm system's own alarm that alarms reach nobody (TO_OVERSEERS)
goes to everybody those rules name when nobody they name is on shift.

A pass reads the rules, the roles' members and who is on shift once (`Router`), whatever the number of alarms it routes
(alarm plan, defect 7).

An alarm on a sealed experiment's cell (core.sealing) reaches only the people who may see it (its team, a grantee of
its water, a person holding Oversee, the platform admin unless the experiment is private): its text names the unit and
the value, which do not exist for anyone else. Which alarms lie on a sealed cell is read once per pass (`prepare`);
only for those is each person checked."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser

from core import sealing

from hr import read as hr_read

from . import place, transports
from .models import RANK, Channel, RecipientRule, Source

# The alarm system's own alarm that critical alarms reached nobody (alarms/sources.py, landing review 2, N3): it names
# none of them, and it goes to the rules its severity reaches and to every holder of Oversee, who sees them all.
UNREACHED = 'alarms_unreached'
# The alarm system's own alarm that no recipient rule is active (review 3, S2): nobody would be told of any alarm.
NO_RULES = 'alarm_rules_none'
# The alarm system's own alarm that no notification channel is connected (review 4, R3): no alarm leaves the system.
NO_CHANNEL = 'alarm_channels_none'
# The alarm system's own alarm that its queues were found out of step and repaired (alarms/services.py repair_queues):
# an alarm may have gone untold, and the holders of Oversee see every alarm.
QUEUES_REPAIRED = 'alarm_queues_repaired'
# The alarm system's own alarms that go to every holder of Oversee besides the rules.
TO_OVERSEERS = (UNREACHED, NO_RULES, NO_CHANNEL, QUEUES_REPAIRED)


@dataclass(frozen=True)
class Asked:
    """What the rules look at in an alarm, for a question about one nobody raised (alarms/read.py told_now): an ordinary
    alarm of a severity on a site, in a production department or in none."""
    severity: str
    site_id: object
    production_department_id: object
    source: str = Source.WATER_LIMIT


class Router:
    """The recipient rules as one pass reads them, for the alarms it routes: three queries at most (the rules, the roles'
    members, who is on shift, the last only when a rule asks), and one for which of `alarms` lie on a sealed cell. The
    alarms are given when it is made (review L1): a router that has not read which of them are sealed would route a
    sealed alarm to everyone, so there is no way to make one that has not."""

    def __init__(self, now, alarms):
        self.now = now
        self.rules = list(RecipientRule.objects.filter(is_active=True).select_related('user', 'role')
                          .order_by('created_at', 'id'))
        Membership = get_user_model().groups.through
        self.members = defaultdict(list)
        for membership in (Membership.objects.filter(group_id__in={rule.role_id for rule in self.rules if rule.role_id})
                           .select_related('user').order_by('user__username')):
            self.members[membership.group_id].append(membership.user)
        self._on_shift = None
        self._sees = {}
        self.alarms = {alarm.pk: alarm for alarm in alarms}
        self.routed = set(self.alarms)
        self.sealed = self._sealed(self.routed)
        self._keepers = None
        self._overseers = None
        self.connected = transports.connected_channels()       # read once a router (review 4, R4)

    @staticmethod
    def _sealed(ids):
        """Which of the alarms `ids` lie on a sealed cell: those someone outside every team may not see (one query, of
        these alarms only: core.sealing.hidden_among, never the history; sealing-hotfix REVIEW-1 M-3)."""
        from .models import Alarm
        if not ids:
            return set()
        with sealing.as_viewer(AnonymousUser()):
            return sealing.hidden_among(Alarm, ids)

    def sees(self, person, alarm):
        """Whether `person` may see `alarm` (asked only for an alarm on a sealed cell): which of the router's sealed
        alarms they may see is read once per person (one Reach, one statement of those alarms only; landing review 2,
        N6), never once per person and alarm."""
        from .models import Alarm
        if person.pk not in self._sees:
            with sealing.as_viewer(person):
                self._sees[person.pk] = self.sealed - sealing.hidden_among(Alarm, self.sealed)
        return alarm.pk in self._sees[person.pk]

    def on_shift(self):
        if self._on_shift is None:
            self._on_shift = hr_read.on_shift(self.now)
        return self._on_shift

    def reaching(self, alarm):
        """The rules whose site, department and least severity reach the alarm, at any level. An alarm of the alarm
        system itself (source 'system': the sensors cannot be read, a step failed, a unit cannot be evaluated) that no
        such rule reaches goes to every rule its severity reaches, whatever their site (cross review F8): a farm-wide one
        (no site) is the company-wide rules' first, and never nobody's."""
        severe = [rule for rule in self.rules if RANK[rule.min_severity] <= RANK[alarm.severity]]
        found = [rule for rule in severe if rule.site_id in (None, alarm.site_id)
                 and rule.production_department_id in (None, alarm.production_department_id)]
        if not found and alarm.source == Source.SYSTEM:
            return severe
        return found

    def people(self, rule, whoever=False):
        """The active people a rule names now (its person, or its role's members; on shift only, when it says so, unless
        `whoever`)."""
        people = [rule.user] if rule.user_id else self.members[rule.role_id]
        if rule.on_shift_only and not whoever:
            on_shift = self.on_shift()
            people = [person for person in people if person.pk in on_shift]
        return [person for person in people if person.is_active]

    def named(self, alarm, level, whoever=False):
        """{person id: (person, rule)} the rules that reach the alarm name at `level` now, each person once, by the first
        (`people`; the seal is not asked here: `recipients` does)."""
        found = {}
        for rule in self.reaching(alarm):
            if rule.level == level:
                for person in self.people(rule, whoever):
                    found.setdefault(person.pk, (person, rule))
        return found

    def path(self, alarm, wait):
        """[(after, level, [(person, rule)])]: the way an alarm opened now that nobody acknowledges would go through the
        levels that have rules, as the engine takes it (alarms/engine.py _route): each `wait` (its severity's escalation
        time) after the last one that names somebody, at once after one that names nobody. The people are those named
        now: a later step asks again when it comes."""
        level, after, steps = 0, timedelta(0), []
        while level is not None:
            people = list(self.named(alarm, level).values())
            if people or any(rule.level == level for rule in self.reaching(alarm)):
                steps.append((after, level, people))
            after += wait if people else timedelta(0)
            level = self.next_level(alarm, level)
        return steps

    def recipients(self, alarm, level):
        """[(user, rule)] notified of the alarm at `level`, each person once, by username. An alarm on a sealed cell
        goes to the people of the rules who may see it; when no rule names anyone who may, it goes at its first level
        to whoever keeps those fish: the experiment's lead and the people holding Oversee (review F8; `rule` None)."""
        if alarm.pk not in self.routed:
            raise ValueError(f'alarm {alarm.pk} is routed by a router not made for it: its seal was not read')
        found = {pk: pair for pk, pair in self.named(alarm, level).items()
                 if alarm.pk not in self.sealed or self.sees(pair[0], alarm)}
        reaching = self.reaching(alarm)
        first = level == min((rule.level for rule in reaching), default=0)
        at_level = [rule for rule in reaching if rule.level == level]
        own = alarm.source == Source.SYSTEM and alarm.parameter in TO_OVERSEERS
        if own and not found:
            # Its rules name only those on shift and nobody is: everybody they name, on shift or not. This alarm says that
            # alarms reach nobody, so it must reach somebody (audit of 2026-12-26, HR-V1).
            found = self.named(alarm, level, whoever=True)
        # A sealed alarm at a level where nobody named may see it goes to the keepers of its fish, at EVERY level that
        # has rules (review 3, S1: an escalation is never lost to the seal), and at the first when no rule reaches it.
        if alarm.pk in self.sealed and not found and (at_level or (first and not reaching)) \
                and not any(self.sees(person, alarm) for rule in at_level for person in self.people(rule)):
            keepers = self.keepers(alarm)
            if any(rule.on_shift_only for rule in at_level):
                # The level says "those on shift": its keepers on shift first, all of them when none is (review 4, R6).
                on_shift = self.on_shift()
                keepers = [person for person in keepers if person.pk in on_shift] or keepers
            for person in keepers:
                found.setdefault(person.pk, (person, None))
        if own and first:
            for person in self.overseers():
                found.setdefault(person.pk, (person, None))
        return sorted(found.values(), key=lambda pair: pair[0].get_username())

    def deliveries(self, alarm, level):
        """[(user, channel, rule)] of `recipients`: the rule's channel. The alarm system's own TO_OVERSEERS alarms go
        to every one of their recipients, named by a rule or not, on the rule's channel and on every connected channel
        besides (landing review 5, N1: the alarm that says notifications cannot leave must itself leave; the Oversee
        holders are mostly the very people the rules name). A keeper of the fish told without a rule (review 4, R2,
        R6) on one channel that can leave: the level's first connected rule channel, else the first connected channel;
        push only when nothing is connected."""
        found = []
        own = alarm.source == Source.SYSTEM and alarm.parameter in TO_OVERSEERS
        for user, rule in self.recipients(alarm, level):
            if own:
                ruled = [rule.channel] if rule is not None else []
                channels = list(dict.fromkeys([*ruled, *self.connected])) or [Channel.PUSH]
            elif rule is not None:
                channels = [rule.channel]
            else:
                channels = [self.keeper_channel(alarm, level)]
            found += [(user, channel, rule) for channel in channels]
        return found

    def keeper_channel(self, alarm, level):
        """The one channel a keeper is told on at `level`: the level's first connected rule channel, else the first
        connected channel, else push (nothing is connected: it waits, and the alarm system says so)."""
        ruled = [rule.channel for rule in self.reaching(alarm) if rule.level == level]
        return next((channel for channel in ruled if channel in self.connected),
                    self.connected[0] if self.connected else Channel.PUSH)

    def keepers(self, alarm):
        """Who keeps the fish of a sealed alarm's cell: its experiment's live lead and the active Oversee holders, among
        those who may see the alarm. The cell is the alarm's place (alarms/place.py: its point's, its unit subject's or
        its sensor channel's), so a sensor alarm, which has no point, finds them too (review W4)."""
        provider = sealing.provider()
        if provider is None:
            return []
        if self._keepers is None:
            # Every sealed alarm's place at once, with the moment it opened, read on each cell's own clock (review 4,
            # R1): one open past its cell's last day keeps the keepers it had; one read a router (review 3, S5).
            wanted = {pk: (*place.of_alarm(self.alarms[pk]), self.alarms[pk].opened_at) for pk in self.sealed}
            found = provider.keepers_of([spot for spot in wanted.values() if spot[0] or spot[1]])
            self._keepers = {pk: found.get(spot, []) for pk, spot in wanted.items()}
        return [person for person in self._keepers.get(alarm.pk, []) if self.sees(person, alarm)]

    def overseers(self):
        """The active holders of Oversee (the keepers of no particular cell), read once a router."""
        provider = sealing.provider()
        if provider is None:
            return []
        if self._overseers is None:
            self._overseers = provider.keepers_of([(None, None, None)])[(None, None, None)]
        return self._overseers

    def next_level(self, alarm, level):
        """The first level above `level` with a rule that reaches the alarm, or None."""
        return min((rule.level for rule in self.reaching(alarm) if rule.level > level), default=None)


def recipients(alarm, level, now):
    """[(user, rule)] notified of the alarm at `level` (`Router`)."""
    return Router(now, [alarm]).recipients(alarm, level)


def next_level(alarm, level, now=None):
    """The first level above `level` with a rule that reaches the alarm (`Router`)."""
    return Router(now, [alarm]).next_level(alarm, level)
