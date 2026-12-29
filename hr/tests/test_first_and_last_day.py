"""The person's form and where they work (HR-7, HR-V2): the placement follows a first or last day that is moved, a new
department says from which day it counts, and nothing a person typed is dropped without a word."""
from datetime import date

from django.urls import reverse

from .. import checks, read, services
from ..models import Employee, Posting
from ..scope import PRODUCTION
from ..units import token
from .helpers_people import TOP, employee, place
from .helpers_plan import PlanCase, at, clock, d

TODAY = date(2026, 3, 4)


class PersonFormCase(PlanCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.boss)
        self.url = reverse('hr:production_employee_edit', args=[self.in_a.pk])

    def shown(self):
        """What a browser sends back of the form as the page draws it."""
        form = self.client.get(self.url).context['form']
        data = {name: ('' if (value := form[name].value()) is None else (value.isoformat() if isinstance(value, date) else
                                                                         str(value)))
                for name in form.fields if not form.fields[name].disabled}
        return {**data, 'version': str(Employee.objects.get(pk=self.in_a.pk).version)}

    def save(self, **changes):
        """The errors of the form saved with `changes`, or None when it was saved; its messages in `self.said`."""
        response = self.client.post(self.url, {**self.shown(), **changes}, follow=True)
        self.said = [str(message) for message in response.context['messages']]
        form = response.context.get('form')
        return dict(form.errors) if form is not None and form.errors else None

    def placements(self):
        return [(row.department.code, row.valid_from, row.valid_until)
                for row in Posting.objects.filter(employee=self.in_a).order_by('valid_from')]


class ThePlacementFollowsTests(PersonFormCase):
    def test_a_first_day_moved_back(self):
        self.assertIsNone(self.save(joined_on='2025-12-01'))
        self.assertEqual(self.placements(), [('HAT-A', d(1, 12, 2025), None)])

    def test_a_first_day_moved_forward(self):
        self.assertIsNone(self.save(joined_on='2026-02-01'))
        self.assertEqual(self.placements(), [('HAT-A', d(1, 2), None)])
        self.assertEqual([problem for problem in checks.problems() if problem[0] == 'placement_before_joined'], [])

    def test_a_first_day_past_a_whole_placement(self):
        services.move(self.boss, self.in_a, self.dept_b, 'Feeder', d(1, 2))
        self.assertIsNone(self.save(joined_on='2026-02-10'))
        self.assertEqual(self.placements(), [('NUR-B', d(10, 2), None)])

    def test_a_first_day_moved_back_moves_the_first_placement_only(self):
        services.move(self.boss, self.in_a, self.dept_b, 'Feeder', d(1, 2))
        self.assertIsNone(self.save(joined_on='2025-12-01'))
        self.assertEqual(self.placements(), [('HAT-A', d(1, 12, 2025), d(31, 1)), ('NUR-B', d(1, 2), None)])

    def test_a_contract_extended_and_its_lead_plans_them_again(self):
        self.assertIsNone(self.save(left_on='2026-06-30'))
        self.assertEqual(self.placements(), [('HAT-A', TOP, d(30, 6))])
        self.assertIsNone(self.save(left_on='2026-12-31'))
        self.assertEqual(self.placements(), [('HAT-A', TOP, d(31, 12))])
        self.assertIn('are not brought back', ' '.join(self.said))
        with clock(at(d(15, 7), 12)):
            self.assertIn(self.in_a, [row.employee for row in read.week(self.lead, d(13, 7), realm=PRODUCTION).rows])

    def test_a_contract_shortened(self):
        self.save(left_on='2026-06-30')
        self.assertIsNone(self.save(left_on='2026-05-31'))
        self.assertEqual(self.placements(), [('HAT-A', TOP, d(31, 5))])
        self.assertNotIn('are not brought back', ' '.join(self.said))

    def test_a_last_day_taken_back(self):
        self.save(left_on='2026-03-06')
        self.assertIsNone(self.save(left_on=''))
        self.assertEqual(self.placements(), [('HAT-A', TOP, None)])

    def test_a_placement_that_ended_before_the_last_day_stays_ended(self):
        gap = employee('E-90', 'Gap')
        place(gap, self.dept_a, until=d(31, 1))
        services.leave_company(self.boss, gap, d(6))
        services.leave_company(self.boss, gap, None)
        self.assertEqual(Posting.objects.get(employee=gap).valid_until, d(31, 1))

    def test_first_and_last_day_at_once(self):
        self.save(left_on='2026-06-30')
        self.assertIsNone(self.save(joined_on='2026-02-01', left_on='2026-12-31'))
        self.assertEqual(self.placements(), [('HAT-A', d(1, 2), d(31, 12))])

    def test_every_step_is_in_the_log(self):
        from core import audit
        from core.models import AuditLog
        steps = AuditLog.objects.filter(entity_type=audit.entity_type_of(Posting))
        before = steps.count()
        self.save(joined_on='2025-12-01')
        self.assertEqual(steps.count(), before + 1)


class FromWhichDayTests(PersonFormCase):
    def test_a_new_department_asks_for_its_day_and_keeps_the_months_before(self):
        """HR-V2: the old first day stood in the box, so a change saved as the page offered it moved January and February
        to the new department as well."""
        form = self.client.get(self.url).context['form']
        self.assertIn(form['from_day'].value(), (None, ''))
        self.assertIn('Here since 01.01.2026', str(form['from_day'].help_text))
        errors = self.save(department=token(self.dept_b))
        self.assertEqual(errors['from_day'], ['Say from which day the change counts.'])
        self.assertIsNone(self.save(department=token(self.dept_b), from_day='2026-03-09'))
        self.assertEqual(self.placements(), [('HAT-A', TOP, d(8)), ('NUR-B', d(9), None)])

    def test_the_first_day_typed_on_purpose_still_corrects_in_place(self):
        self.assertIsNone(self.save(department=token(self.dept_b), from_day='2026-01-01'))
        self.assertEqual(self.placements(), [('NUR-B', TOP, None)])

    def test_a_day_with_nothing_to_change_is_refused_in_words(self):
        errors = self.save(from_day='2026-03-07')
        self.assertIn('Nothing would change on this day', errors['from_day'][0])
        self.assertIsNone(self.save(from_day='2026-01-01'))                       # the day it has: no change, as before

    def test_a_move_sent_again_is_the_same_move(self):
        """The network cut after Save: the second sending holds what is stored, so it is said to be saved, once."""
        sent = {**self.shown(), 'department': token(self.dept_b), 'from_day': TODAY.isoformat()}
        first = self.client.post(self.url, sent)
        again = self.client.post(self.url, sent)
        self.assertEqual((first.status_code, again.status_code), (302, 302))
        self.assertEqual(self.placements(), [('HAT-A', TOP, d(3)), ('NUR-B', d(4), None)])
