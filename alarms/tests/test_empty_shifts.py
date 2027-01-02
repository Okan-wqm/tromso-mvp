"""Days ahead: when nobody is on shift whom the recipient rules count on (alarms.read.empty_shifts), said on Alarm recipients
and, to who plans those people, on the Shift schedule. An empty night, a plan not made yet and rules that name nobody are
said apart; a rule that tells somebody always is no question."""
from datetime import datetime

from django.contrib.auth.models import Group
from django.db import IntegrityError, transaction
from django.urls import reverse

from farm.tests.helpers import role
from hr.models import ShiftAssignment
from hr.tests.helpers import user
from hr.tests.helpers_people import employee, place
from hr.tests.helpers_plan import PlanCase, UTC, d

from .. import read
from ..models import RecipientRule, SeverityPolicy

NOW = datetime(2026, 3, 4, 12, 0, tzinfo=UTC)             # Wednesday, the clock of PlanCase; the site is on UTC


def at(day, hour):
    return datetime(2026, 3, day, hour, tzinfo=UTC)


class EmptyShiftCase(PlanCase):
    """Three operators, told while on shift: one has the early shift (06 to 14), one the late (14 to 22), one the nights, every
    day of the coming week."""

    def setUp(self):
        super().setUp()
        self.operators = Group.objects.create(name='Operators')
        self.kari, self.per, self.chief = user('kari'), user('per'), user('chief')
        self.late.starts_at, self.late.ends_at = self.early.ends_at, self.night.starts_at      # 14 to 22: no hour between
        self.late.save()
        people = {self.person: self.early}
        for number, account, shift in (('E-51', self.kari, self.late), ('E-52', self.per, self.night)):
            people[employee(number, '', '', user=account)] = shift
        for person, shift in people.items():
            if person != self.person:
                place(person, self.dept_a)
            person.user.groups.add(self.operators)
            for day in range(3, 13):
                ShiftAssignment.objects.create(employee=person, day=d(day), shift=shift)
        self.rule(role=self.operators, on_shift_only=True)

    def rule(self, **fields):
        return RecipientRule.objects.create(**{'site': self.site, 'min_severity': 'warning', 'level': 0, **fields})

    def free(self, day, off=True):
        """The night of `day` without its shift: a day off planned, or nothing."""
        night = ShiftAssignment.objects.filter(day=d(day), shift=self.night)
        night.update(shift=None) if off else night.delete()

    def said(self, **asked):
        """[(places, level, empty, unplanned)], the stretches as (start, end)."""
        return [(each.places, each.level, *([(gap.start, gap.end) for gap in gaps] for gaps in (each.empty, each.unplanned)))
                for each in read.empty_shifts(NOW, **asked)]


class EmptyShiftTests(EmptyShiftCase):
    def test_a_night_left_empty_is_said_days_ahead_and_a_full_plan_says_nothing(self):
        self.assertEqual(self.said(), [])
        self.free(6)
        self.assertEqual(self.said(), [([str(self.site)], None, [(at(6, 22), at(7, 6))], [])])
        self.rule(user=self.chief, level=1)                                      # now the alarm goes on to somebody
        self.assertEqual(self.said(), [([str(self.site)], 0, [(at(6, 22), at(7, 6))], [])])
        always = self.rule(user=self.chief)                                      # told at the same level, on shift or not
        self.assertEqual(self.said(), [])
        always.delete()
        self.chief.is_active = False
        self.chief.save()
        self.assertEqual(self.said(), [([str(self.site)], None, [(at(6, 22), at(7, 6))], [])])

    def test_a_plan_not_made_yet_is_another_word(self):
        ShiftAssignment.objects.filter(day__gte=d(9)).delete()
        self.free(6)
        self.assertEqual(self.said(), [([str(self.site)], None, [(at(6, 22), at(7, 6))], [(at(9, 6), at(11, 12))])])

    def test_how_far_ahead_is_the_farms_rule_of_the_severity(self):
        self.free(6)
        policies = SeverityPolicy.objects
        self.assertEqual(dict(policies.values_list('severity', 'shift_ahead_days')), {'critical': 7, 'warning': 0})
        policies.filter(severity='critical').update(shift_ahead_days=2)
        self.assertEqual(self.said(), [])
        policies.filter(severity='critical').update(shift_ahead_days=0)
        policies.filter(severity='warning').update(shift_ahead_days=3)
        self.assertEqual([(each.severity, each.days) for each in read.empty_shifts(NOW)], [('warning', 3)])
        policies.filter(severity='critical').update(shift_ahead_days=3)
        self.assertEqual([each.severity for each in read.empty_shifts(NOW)], ['critical'])        # said once, the worst
        with self.assertRaises(IntegrityError), transaction.atomic():
            policies.filter(severity='critical').update(shift_ahead_days=29)

    def test_rules_that_name_nobody_who_can_be_on_shift(self):
        for account in (self.ola, self.kari, self.per):
            account.groups.remove(self.operators)
        self.chief.groups.add(self.operators)                                    # an account, and no employee record
        self.assertTrue(all(each.cannot and not each.empty and not each.unplanned for each in read.empty_shifts(NOW)))
        self.assertEqual(len(self.said()), 1)
        self.chief.groups.clear()
        self.assertEqual([each.cannot for each in read.empty_shifts(NOW)], [True])

    def test_who_plans_is_told_of_the_people_they_reach_and_nobody_else(self):
        self.free(6)
        self.assertEqual(len(self.said(planner=self.lead)), 1)
        self.assertEqual(self.said(planner=self.lead_b), [])                     # another department's
        schedule = reverse('hr:production_shiftassignment_list')
        self.ola.groups.add(role('Schedule reader', 'view_shiftassignment'))
        for person, count in ((self.lead, 1), (self.ola, 0)):                    # Ola reads the schedule, plans nothing
            self.client.force_login(person)
            for look in ('classic', 'next'):
                with self.subTest(person=person.username, look=look):
                    self.assertContains(self.client.get(schedule, {'ui': look}), 'data-notice="empty-shift"', count=count)

    def test_the_recipients_page_says_when_and_what_an_alarm_does_then(self):
        self.free(6)
        self.free(8)
        ShiftAssignment.objects.filter(day__gte=d(10)).delete()
        self.boss.groups.add(role('Rule reader', 'view_recipientrule'))
        self.client.force_login(self.boss)
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                page = self.client.get(reverse('alarms:recipientrule_list'), {'ui': look})
                self.assertContains(page, f'{self.site} · Critical: ')
                for said in ('is on shift from 06.03.2026 22:00 to 07.03.2026 06:00.', '1 more time in the next 7 days.',
                             'has no plan yet for the people they name from 10.03.2026 06:00 to 11.03.2026 12:00.',
                             'An alarm then reaches nobody by these rules.'):
                    self.assertContains(page, said)
        self.rule(user=self.chief, level=1)
        page = self.client.get(reverse('alarms:recipientrule_list'))
        self.assertContains(page, 'An alarm then goes past this level at once')
