"""Copying a week of the shift schedule (hr.services.week_copy, copy_week; hr.views.copy_week): only empty days are filled, what
the rules say is shown first, and what is ticked is copied whole or not at all."""
from datetime import time, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils.http import urlencode

from core.models import AuditLog, PlatformSettings
from core.test_world import MOMENT, world
from core.testing import DialogPages, FrozenClock

from .. import rules, services
from ..models import Shift, ShiftAssignment
from ..scope import PRODUCTION
from .helpers import user
from .helpers_people import employee, place
from .helpers_plan import MON, TUE, WED, PlanCase, d

NEXT = MON + timedelta(days=7)
THU = d(5)


def later(day):
    return day + timedelta(days=7)


class CopyCase(PlanCase):
    def setUp(self):
        super().setUp()
        self.kari = employee('E-51', 'Lie', 'Kari')
        place(self.kari, self.dept_a)

    def of(self, person=None, viewer=None, **where):
        rows = services.week_copy(viewer or self.lead, MON, NEXT, **where)
        return next((row for row in rows if row.employee == (person or self.person)), None)

    def copy(self, *people, viewer=None, to=NEXT):
        return services.copy_week(viewer or self.lead, MON, to, {person.pk for person in people or (self.person,)})

    def planned(self, person=None):
        return {row.day: row.shift for row in ShiftAssignment.objects.filter(employee=person or self.person, day__gte=NEXT)}

    def url(self, **query):
        return f"{reverse('hr:production_roster_copy')}?{urlencode({'week': WED.isoformat(), **query})}"


class WhatIsCopiedTests(CopyCase):
    def test_the_shifts_and_the_days_off_go_to_the_same_weekdays_and_the_notes_stay(self):
        self.raw(MON, self.early)
        self.raw(TUE, None)
        services.plan_day(self.lead, self.person, THU, self.late, 'Meet the vet')
        self.assertEqual(self.copy(), (3, []))
        self.assertEqual(self.planned(), {NEXT: self.early, later(TUE): None, later(THU): self.late})
        self.assertEqual(set(ShiftAssignment.objects.filter(day__gte=NEXT).values_list('note', 'created_by')), {('', self.lead.pk)})
        self.assertEqual(AuditLog.objects.filter(action='create', entity_label__contains=f'{later(THU):%d.%m.%Y}').count(), 1)

    def test_a_day_with_a_plan_stays_as_it_is_and_is_counted(self):
        self.raw(MON, self.early)
        self.raw(TUE, self.early)
        kept = self.raw(NEXT, self.late)
        self.raw(later(WED), None)
        row = self.of()
        self.assertEqual((row.changes, row.planned), ({later(TUE): self.early}, 1))
        self.assertEqual(self.copy()[0], 1)
        kept.refresh_from_db()
        self.assertEqual((kept.shift, kept.version, self.planned()[later(WED)]), (self.late, 1, None))

    def test_sent_twice_nothing_more_is_planned(self):
        self.raw(MON, self.early)
        self.assertEqual((self.copy()[0], self.copy()[0]), (1, 0))

    def test_a_shift_no_longer_in_use_is_left_out_and_counted(self):
        self.raw(MON, self.early)
        self.raw(TUE, self.late)
        Shift.objects.filter(pk=self.late.pk).update(status='inactive')
        self.assertEqual((self.of().changes, self.of().unused), ({NEXT: self.early}, 1))

    def test_days_past_a_last_day_or_with_another_lead_are_left_out_and_counted(self):
        self.raw(MON, self.early)
        self.raw(THU, self.early)
        self.raw(MON, self.early, self.kari)
        services.leave_company(self.lead, self.person, later(TUE))
        type(self.kari.postings.first()).objects.filter(employee=self.kari).update(valid_until=d(8))
        place(self.kari, self.dept_b, start=NEXT)
        self.assertEqual((self.of().changes, self.of().not_theirs), ({NEXT: self.early}, 1))
        everyone = self.of(viewer=self.boss)                   # who sees every day still plans nobody past their last one
        self.assertEqual((everyone.changes, everyone.not_theirs), ({NEXT: self.early}, 1))
        self.assertEqual((self.of(self.kari).changes, self.of(self.kari).not_theirs), ({}, 1))
        self.assertEqual(self.of(self.kari, self.boss).changes, {NEXT: self.early})        # HR plans everybody

    def test_the_schedules_department_narrows_it(self):
        self.raw(MON, self.early)
        self.raw(MON, self.early, self.in_b)
        self.assertEqual({row.employee for row in services.week_copy(self.boss, MON, NEXT)}, {self.person, self.in_b})
        self.assertEqual({row.employee for row in services.week_copy(self.boss, MON, NEXT, department=self.dept_b)}, {self.in_b})


class TheRulesTests(CopyCase):
    def test_leave_in_the_week_stops_the_copy_whole_and_is_shown_before(self):
        self.raw(MON, self.early)
        self.raw(TUE, self.early)
        self.raw(MON, self.early, self.kari)
        self.leave(later(TUE), later(TUE))
        row = self.of()
        self.assertTrue(row.blocks)
        self.assertEqual([(item.day, item.blocks) for item in row.findings], [(later(TUE), True)])
        with self.assertRaises(ValidationError) as refused:
            self.copy(self.person, self.kari)
        self.assertIn('Ola Haugland', refused.exception.messages[0])
        self.assertFalse(ShiftAssignment.objects.filter(day__gte=NEXT).exists())
        self.assertEqual(self.copy(self.kari)[0], 1)                    # without them the rest is copied

    def test_the_rest_to_the_plan_already_there_is_judged_as_a_save_judges_it(self):
        self.raw(MON, self.early)
        self.raw(NEXT - timedelta(days=1), self.night)                  # to Monday 06:00, when the early shift starts
        self.assertEqual([(item.code, item.blocks) for item in self.of().findings if item.day == NEXT], [(rules.REST_SHORT, False)])
        self.settings(rest_rule='block')
        self.assertTrue(self.of().blocks)
        self.assertRaises(ValidationError, self.copy)

    def test_the_limit_of_days_at_once_is_the_batch_plans(self):
        PlatformSettings.objects.update(plan_batch_cells=1)
        self.raw(MON, self.early)
        self.raw(TUE, self.early)
        with self.assertRaisesMessage(ValidationError, 'At most 1 days can be planned at once'):
            self.copy()
        self.assertFalse(self.planned())

    def test_a_day_planned_since_it_was_read_is_never_written_over(self):
        self.raw(MON, self.early)
        rows = services.week_copy(self.lead, MON, NEXT)
        kept = self.raw(NEXT, self.late)
        with mock.patch.object(services, 'week_copy', return_value=rows):
            self.assertRaisesMessage(ValidationError, 'already has a plan', self.copy)
        kept.refresh_from_db()
        self.assertEqual(kept.shift, self.late)


class WhoMayTests(CopyCase):
    def test_nobody_copies_their_own_week_and_a_reader_none(self):
        own = employee('E-70', '', '', user=self.lead)
        place(own, self.dept_a)
        self.raw(MON, self.early, own)
        self.assertIsNone(self.of(own))
        self.assertEqual(self.copy(own), (0, []))
        reader = user('reader', 'view_shiftassignment', 'change_shiftassignment')
        self.assertRaises(PermissionDenied, services.week_copy, reader, MON, NEXT)
        self.assertRaises(PermissionDenied, self.copy, viewer=reader)
        self.client.force_login(reader)
        self.assertEqual(self.client.get(self.url()).status_code, 403)
        self.assertNotContains(self.client.get(reverse('hr:production_shiftassignment_list')), 'schedule/copy/')

    def test_a_person_of_another_lead_is_not_copied(self):
        self.raw(MON, self.early, self.in_b)
        self.assertEqual(self.copy(self.in_b), (0, []))
        self.assertFalse(ShiftAssignment.objects.filter(day__gte=NEXT).exists())

    def test_the_queries_do_not_grow_with_the_people(self):
        def cost(number):
            for n in range(number):
                person = employee(f'E-{9000 + 100 * number + n}', f'P{number}', f'N{n}')
                place(person, self.dept_a)
                self.raw(MON, self.early, person)
            with CaptureQueriesContext(connection) as queries:
                self.assertGreaterEqual(len(services.week_copy(self.lead, MON, NEXT, realm=PRODUCTION)), number)
            return len(queries)
        cost(1)
        self.assertEqual(cost(2), cost(20))


class ThePageTests(CopyCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.lead)
        self.raw(MON, self.early)
        self.raw(TUE, self.early, self.kari)

    def test_shown_first_with_the_people_the_rules_stop_not_ticked(self):
        self.leave(NEXT, NEXT)
        page = self.client.get(self.url())
        form = page.context['form']
        self.assertEqual((form.monday, form.initial['people']), (NEXT, [str(self.kari.pk)]))
        self.assertEqual(dict(form.fields['people'].choices), {str(self.person.pk): 'Ola Haugland: 1 day',
                                                               str(self.kari.pk): 'Kari Lie: 1 day'})
        self.assertContains(page, 'Not ticked: this stops the copy')
        self.assertContains(page, 'The plan of 02.03.2026 – 08.03.2026: the shifts and the days off.')
        self.assertContains(page, 'Week 11: 09.03.2026 – 15.03.2026')
        self.assertFalse(self.planned())

    def test_copied_to_the_week_chosen_and_the_schedule_opens_on_it(self):
        to = MON + timedelta(days=21)
        answer = self.client.post(self.url(), {'to': to.isoformat(), 'people': [str(self.person.pk), str(self.kari.pk)]})
        self.assertRedirects(answer, f"{reverse('hr:production_shiftassignment_list')}?week={to.isoformat()}")
        self.assertEqual(set(ShiftAssignment.objects.filter(day__gte=NEXT).values_list('employee', 'day')),
                         {(self.person.pk, to), (self.kari.pk, to + timedelta(days=1))})

    def test_another_week_is_read_again_and_nothing_is_saved(self):
        to = MON + timedelta(days=14)
        self.raw(to, self.late)
        page = self.client.post(self.url(), {'to': to.isoformat(), 'people': [str(self.person.pk)], '_draft': 'to'})
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.context['form'].initial['people'], [str(self.kari.pk)])
        self.assertContains(page, '1 day has a plan in that week already and stays as it is.')
        self.assertEqual(ShiftAssignment.objects.filter(day__gte=NEXT).count(), 1)

    def test_a_refusal_says_who_and_why_and_writes_nothing(self):
        self.leave(NEXT, NEXT)
        answer = self.client.post(self.url(), {'to': NEXT.isoformat(), 'people': [str(self.person.pk), str(self.kari.pk)]})
        self.assertContains(answer, 'Ola Haugland', status_code=422)
        self.assertFalse(self.planned() or self.planned(self.kari))
        answer = self.client.post(self.url(), {'to': NEXT.isoformat()})
        self.assertContains(answer, 'Tick at least one person.', status_code=422)

    def test_nothing_to_copy_is_said(self):
        self.copy(self.person, self.kari)
        page = self.client.get(self.url())
        self.assertContains(page, 'There is nothing to copy to this week.')
        self.assertContains(page, 'data-variant="primary" disabled')
        self.assertEqual(self.client.post(self.url(), {'to': NEXT.isoformat(), 'people': [str(self.person.pk)]}).status_code, 422)

    def test_what_the_rules_mark_is_told_after_the_save(self):
        self.settings(max_day_minutes=60)
        page = self.client.get(self.url())
        self.assertEqual(len(page.context['form'].initial['people']), 2)
        answer = self.client.post(self.url(), {'to': NEXT.isoformat(), 'people': [str(self.person.pk)]}, follow=True)
        self.assertContains(answer, 'The rules mark 1 thing in what was copied')


@override_settings(ALLOWED_HOSTS=['localhost', 'testserver'])
class BothLooksTests(DialogPages, FrozenClock, TestCase):
    NOW = MOMENT

    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        world(cls.admin, Client())

    def test_the_new_page_says_everything_the_classic_dialog_says(self):
        self.signed_in = self.admin
        self.client.force_login(self.admin)
        planned = ShiftAssignment.objects.filter(shift__isnull=False).order_by('day').first()
        long = Shift.objects.create(name='Long', code='LONG', starts_at=time(0), ends_at=time(23))
        ShiftAssignment.objects.filter(pk=planned.pk).update(shift=long)
        url = reverse('hr:roster_copy')
        props = self.assert_dialog_says_all('roster-copy', url, {'week': planned.day.isoformat()}, keep=())
        self.assertEqual(props['cancel']['href'].partition('?')[0], reverse('hr:shiftassignment_list'))
        for look in ('classic', 'next'):
            page = self.client.get(reverse('hr:shiftassignment_list'), {'ui': look, 'week': planned.day.isoformat()})
            self.assertContains(page, f'{url}?week=')
