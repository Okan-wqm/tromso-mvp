"""What the lists offer and say: the marks of the schedule in words (HR-C9), one's own row without buttons that lead to a
refusal (HR-C8, HR-C11), a record named by the clock its page shows (HR-C10), and the attendance page's reads (HR-C4)."""
import re
from datetime import datetime, timezone as utc

from django.urls import reverse
from django.utils.html import strip_tags

from core.models import AuditLog
from farm.models import ProductionDepartment, Site
from farm.tests.helpers import role

from .. import read, scope, services
from ..models import AttendanceRecord, LeaveRequest
from .helpers_people import employee, place
from .helpers_plan import MON, TUE, WED, PlanCase, at, d


class MarksInWordsTests(PlanCase):
    def test_each_mark_of_the_page_is_said_under_the_table(self):
        self.raw(MON, self.late)
        self.raw(TUE, self.early)                     # 7 hours of rest
        self.settings(standard_week_minutes=600)
        self.client.force_login(self.lead)
        short, long = 'The rest since the last shift is shorter than the minimum.', 'The week is longer than the standard week.'
        page = self.client.get(reverse('hr:production_shiftassignment_list'), {'week': MON.isoformat()}).content.decode()
        listed = page[page.index('What the marks say'):page.index('</main>')]
        self.assertEqual([strip_tags(row) for row in re.findall(r'<li>(.*?)</li>', listed, re.S)],
                         [f'Ola Haugland, Tue 03.03.2026: {short}', f'Ola Haugland, the week: {long}'])
        props = self.client.get(reverse('hr:production_shiftassignment_list'), {'week': MON.isoformat(), 'ui': 'next'}).context['props']
        self.assertEqual([(row['name'], row['text']) for row in props['notices']['rows']],
                         [('Ola Haugland', f'Tue 03.03.2026: {short}'), ('Ola Haugland', f'the week: {long}')])

    def test_a_week_without_marks_has_no_list(self):
        self.client.force_login(self.lead)
        self.assertNotContains(self.client.get(reverse('hr:production_shiftassignment_list'), {'week': MON.isoformat()}), 'What the marks say')


class OnesOwnRowTests(PlanCase):
    """The lead works in their own department: they plan and correct the others, never themself."""

    def setUp(self):
        super().setUp()
        self.me = employee('E-60', '', '', user=self.lead)
        place(self.me, self.dept_a)
        self.client.force_login(self.lead)

    def test_no_day_of_ones_own_is_offered_for_planning(self):
        page = self.client.get(reverse('hr:production_shiftassignment_list'), {'week': MON.isoformat()}).content.decode()
        self.assertNotIn(f'data-cell="{self.me.pk}:', page)
        self.assertNotIn(f'?employee={self.me.pk}&', page)
        self.assertIn(f'data-cell="{self.person.pk}:', page)
        rows = self.client.get(reverse('hr:production_shiftassignment_list'), {'week': MON.isoformat(), 'ui': 'next'}).context['props']['grid']['rows']
        cells = {row['key']: row['cells'][0] for row in rows}
        self.assertEqual((cells[str(self.me.pk)]['fixed'], cells[str(self.me.pk)]['add']), (True, None))
        self.assertFalse(cells[str(self.person.pk)]['fixed'])
        self.assertIsNotNone(cells[str(self.person.pk)]['add'])

    def test_ones_own_hours_have_no_correct_and_no_void(self):
        mine = AttendanceRecord.objects.create(employee=self.me, clock_in=at(WED, 6), clock_out=at(WED, 11), via='self')
        theirs = AttendanceRecord.objects.create(employee=self.person, clock_in=at(WED, 6), clock_out=at(WED, 11), via='self')
        page = self.client.get(reverse('hr:production_attendancerecord_list')).content.decode()
        link = lambda name, record: f'href="{reverse(f"hr:production_attendancerecord_{name}", args=[record.pk])}"'  # noqa: E731
        for name in ('edit', 'delete'):
            self.assertNotIn(link(name, mine), page)
            self.assertIn(link(name, theirs), page)
        self.assertIn(link('detail', mine), page)                 # it opens its read page, never the form


class NamedByItsClockTests(PlanCase):
    def test_a_stretch_and_its_log_say_the_time_of_the_page(self):
        Site.objects.filter(pk=self.dept_a.site_id).update(timezone='Europe/Oslo')
        record = services.enter_presence(self.lead, self.person, datetime(2026, 3, 2, 23, 30, tzinfo=utc.utc),
                                         datetime(2026, 3, 3, 7, 0, tzinfo=utc.utc), 'Forgot')
        self.assertEqual(str(record), 'Ola Haugland: 03.03.2026 00:30')
        self.assertEqual(AuditLog.objects.filter(entity_id=str(record.pk)).latest('pk').entity_label, str(record))

    def test_days_are_written_as_everywhere_else(self):
        self.leave(d(9), d(10))
        self.assertEqual(str(LeaveRequest.objects.get()), 'Ola Haugland: 09.03.2026 – 10.03.2026')
        self.assertEqual(str(self.plan(WED, self.early)[0]).split(':')[0], 'Ola Haugland, 04.03.2026')


class AttendanceReadsTests(PlanCase):
    def test_the_stretches_are_read_once(self):
        """Every condition stands on the row; the list of every stretch ever reached is not made first."""
        self.ola.groups.add(role('Office all', 'view_attendancerecord'))
        ProductionDepartment.objects.filter(pk=self.dept_b.pk).update(manager=self.lead)
        for who in (self.lead, self.ola, self.boss):
            for realm in (None, scope.PRODUCTION, scope.OFFICE):
                sql = str(scope.stretches(who, read.governed(AttendanceRecord.objects.all()), realm).query)
                self.assertEqual(sql.count('FROM "attendance_records"'), 1, (who.username, realm))
