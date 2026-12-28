"""The reason hours were typed by hand and the note of a planned shift (XCK-16): asked for, so shown, on the lists of both
looks, to the person they are about and to who may change them; to nobody else."""
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from farm.tests.helpers import role

from .. import services
from ..models import AttendanceRecord, ShiftAssignment
from .helpers import user
from .helpers_people import employee, place
from .helpers_plan import MON, TUE, WED, PlanCase, at

REASON = 'Phone was in the workshop'
NOTE = 'Meet the well boat at 07:30'


class NotesShownTests(PlanCase):
    def setUp(self):
        super().setUp()
        self.ola.groups.add(role('Own plan', 'view_shiftassignment'))
        self.reader = user('reader', 'view_attendancerecord', 'view_shiftassignment', 'all_employee')
        services.enter_presence(self.lead, self.person, at(TUE, 6), at(TUE, 14), REASON)
        services.plan_shifts(self.lead, [(self.person, WED)], self.early)
        ShiftAssignment.objects.filter(employee=self.person, day=WED).update(note=NOTE)

    def page(self, who, name, ui):
        self.client.force_login(who)
        response = self.client.get(reverse(f'hr:production_{name}'), {'ui': ui, 'week': MON.isoformat()})
        self.assertContains(response, 'Haugland')
        return response.content.decode()

    def test_who_reads_them(self):
        for name, text in (('attendancerecord_list', REASON), ('shiftassignment_list', NOTE)):
            for ui in ('classic', 'next'):
                for who, told in ((self.lead, True), (self.boss, True), (self.ola, True), (self.reader, False)):
                    with self.subTest(page=name, ui=ui, who=who.username):
                        self.assertEqual(text in self.page(who, name, ui), told)

    def test_who_writes_one_is_told_that_the_person_reads_it(self):
        """The plan's form called it "for the lead's own planning" after the person had begun to see it."""
        self.client.force_login(self.lead)
        plan, hours = ShiftAssignment.objects.get(employee=self.person, day=WED), AttendanceRecord.objects.get(employee=self.person)
        for url in (reverse('hr:production_shiftassignment_create'), reverse('hr:production_shiftassignment_edit', args=[plan.pk]),
                    reverse('hr:production_attendancerecord_create'), reverse('hr:production_attendancerecord_edit', args=[hours.pk])):
            for ui in ('classic', 'next'):
                with self.subTest(url=url, ui=ui):
                    self.assertContains(self.client.get(url, {'ui': ui}), 'person reads it')

    def test_the_crew_does_not(self):
        colleague = user('colleague', 'view_shiftassignment', 'crew_shiftassignment')
        place(employee('E-77', '', '', user=colleague), self.dept_a)
        for ui in ('classic', 'next'):
            page = self.page(colleague, 'shiftassignment_list', ui)
            self.assertNotIn(NOTE, page)

    def test_the_week_costs_the_same_for_few_and_many_plans(self):
        """HR-C6: the new look asked the database once for each planned day whose plan it is."""
        def cost(ui):
            self.client.force_login(self.lead)
            with CaptureQueriesContext(connection) as queries:
                self.client.get(reverse('hr:production_shiftassignment_list'), {'week': MON.isoformat(), 'ui': ui})
            return len(queries)
        few = {}
        for ui in ('classic', 'next'):
            cost(ui)                                    # what a first page of the process looks up once
            few[ui] = cost(ui)
        for day in (MON, TUE):
            for person in (self.person, self.in_a):
                self.raw(day, self.early, person)
        self.assertEqual({ui: cost(ui) for ui in few}, few)
