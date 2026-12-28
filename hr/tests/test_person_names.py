"""One search and one order of people's names on every HR page (HR-11, HR-20): by the name shown, the account's or the
person's own."""
from django.contrib.auth import get_user_model
from django.urls import reverse

from .. import read, services
from ..models import AttendanceRecord
from ..scope import PRODUCTION, team
from .helpers import user
from .helpers_people import employee, place
from .helpers_plan import MON, TUE, WED, PlanCase, at, d


class FoundByNameTests(PlanCase):
    def test_a_person_with_an_account_is_found_on_every_list(self):
        self.leave(d(9), d(10))
        AttendanceRecord.objects.create(employee=self.person, clock_in=at(TUE, 6), clock_out=at(TUE, 14), via='self')
        self.client.force_login(self.boss)
        for name, params in (('employee_list', {}), ('leaverequest_list', {'tab': 'all'}), ('attendancerecord_list', {}),
                             ('shiftassignment_list', {})):
            for word, found in (('Haugland', 1), ('ola', 1), ('E-50', 1), ('Nobody', 0)):
                with self.subTest(page=name, word=word):
                    page = self.client.get(reverse(f'hr:production_{name}'), {**params, 'q': word})
                    self.assertEqual(len(list(page.context['objects'])), found)


class OneOrderTests(PlanCase):
    def setUp(self):
        super().setUp()
        for name, first, last in (('zz', 'Zoe', 'Zimmer'), ('berit', '', ''), ('low', 'lars', 'de Vries')):
            account = user(name)
            get_user_model().objects.filter(pk=account.pk).update(first_name=first, last_name=last)
            person = employee(f'E-{name}', '', '', user=account)
            place(person, self.dept_a)
        self.expected = ['Ann Alfa', 'berit', 'lars de Vries', 'Ola Haugland', 'Zoe Zimmer']

    def test_every_list_of_people_has_it(self):
        everyone = [person for person in team(self.lead, realm=PRODUCTION)]
        for person in everyone:
            services.file_leave(self.lead, person, self.annual, d(9), d(9))
            self.raw(WED, self.early, person)
        self.client.force_login(self.lead)
        leave = self.client.get(reverse('hr:production_leaverequest_list'), {'tab': 'all'}).context['objects']
        form = self.client.get(reverse('hr:production_attendancerecord_create'), headers={'X-Modal': '1'}).context['form']
        lists = {
            'team': [person.full_name for person in everyone],
            'list': [person.full_name for person in
                     self.client.get(reverse('hr:production_employee_list')).context['objects']],
            'schedule': [row.employee.full_name for row in read.week(self.lead, MON, realm=PRODUCTION).rows],
            'board': [row.employee.full_name for row in read.board(self.lead, realm=PRODUCTION).rows],
            'chart': [person.name for person in read.chart_people(self.lead, PRODUCTION, WED)[0][('production', self.dept_a.pk)]],
            'leave': [row['request'].employee.full_name for row in leave],
            'chooser': [label for value, label in form.fields['employee'].choices if value],
        }
        for name, found in lists.items():
            with self.subTest(list=name):
                self.assertEqual(found, self.expected)

    def test_the_crew_has_it_too(self):
        worker = user('worker', 'view_shiftassignment', 'crew_shiftassignment')
        place(employee('E-W', '', '', user=worker), self.dept_a)
        self.assertEqual([row.name for row in read.crew_week(worker, MON).rows], self.expected)
