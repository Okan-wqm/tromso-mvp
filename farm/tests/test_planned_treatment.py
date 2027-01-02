"""A prescription entered before its first day (the vet's finding 13 of 02.01.2027: a start tomorrow was refused with "The date cannot be
in the future", so nobody could be told the day before): a planned course holds nothing until it begins, holds the fish of a harvest
planned for after it, binds nobody who handles the fish before it, and goes with the fish when they are moved (farm/health/courses.py)."""
import uuid

from django.urls import reverse

from config import attention
from core.island_props import props_of
from reports.compute import lice as lice_report
from reports.periods import Period

from ..handling import check
from ..health import courses, read, services, withdrawal
from ..health.courses import Answer
from ..models import Treatment, TreatmentMove
from ..stock import integrity, services as stock_services
from .helpers import brought_data
from .test_harvest_inside_withdrawal import HarvestInsideTestCase
from .test_health import treatment_data
from .test_stock import make_unit


class PlannedTestCase(HarvestInsideTestCase):
    """A bath of T-01 prescribed for the day after tomorrow, with a withdrawal of seven days."""

    def setUp(self):
        super().setUp()
        self.bath = self.medicine(days=7)
        self.client.force_login(self.user)

    def plan(self, first=-2, last=None):
        return self.treat(self.bath, first, first if last is None else last)

    def move(self, answer=None, count=500, days_ago=0, unit=None, **more):
        return stock_services.record_transfer(self.user, source=self.t1, batch=self.batch, day=self.day(days_ago),
                                              legs=[(unit or self.t2, count)], reason='density', course=answer, **more)

    def fresh(self, treatment):
        return Treatment.objects.get(pk=treatment.pk)


class EnteredTests(PlannedTestCase):
    def test_the_dialog_takes_a_first_day_to_come_and_says_so(self):
        data = {**treatment_data([self.t1], method='bath', medicine=str(self.bath.pk), start_date=self.day(-2).isoformat(),
                                 end_date=self.day(-2).isoformat()), **brought_data()}
        sent = self.client.post(reverse('farm:treatment_record'), data)
        self.assertEqual(sent.status_code, 302, sent.context and sent.context['form'].errors)
        self.assertTrue(courses.planned(Treatment.objects.get()))
        said = services.handling([self.t1], self.day(-2), 'bath', self.bath, 'sea_lice').notes
        self.assertTrue(any(line.startswith('Planned: it begins on') for line in said), said)

    def test_no_further_ahead_than_a_last_day(self):
        self.assertEqual(self.refused(self.plan, -29)['date'], ['The first day can be planned at most 28 days ahead.'])
        self.plan(-28)

    def test_the_list_says_planned_and_the_withdrawal_it_will_put_on_the_fish(self):
        treatment = self.plan()
        for query in ({}, {'show': 'planned'}):
            page = self.client.get(reverse('farm:treatments'), {'ui': 'next', **query}).content.decode()
            [row] = props_of(page, 'list-page')['table']['rows']
            self.assertEqual([chip['text'] for chip in row['cells']['days']['chips']], ['Planned'])
            self.assertIn(self.batch.code, row['cells']['batches']['text'])
            self.assertIn(stock_services.shown_date(self.day(-10)), row['cells']['batches']['text'])        # 7 days after it
        self.assertContains(self.client.get(reverse('farm:treatments'), {'ui': 'classic'}), 'Planned')
        [reached] = withdrawal.of_treatments([self.fresh(treatment)])[treatment.pk]
        self.assertFalse(reached.held)

    def test_who_gives_it_is_told_the_day_before(self):
        self.plan(-2)
        self.assertEqual(attention.planned(self.user), [])
        self.plan(-1)
        [ask] = attention.planned(self.user)
        self.assertIn('T-01', ask.text)
        self.assertIn(stock_services.shown_date(self.day(-1)), ask.text)

    def test_what_nobody_said_was_given_is_said_on_the_lice_report(self):
        """Once its day has come it counts as given (the fish are held), and the report says that nobody has said so."""
        treatment = self.treat(self.bath, 1, 1)
        self.assertFalse(read.never_said_given(treatment))
        Treatment.objects.filter(pk=treatment.pk).update(created_at=treatment.created_at - (self.today - self.day(3)))
        treatment = self.fresh(treatment)
        self.assertTrue(read.never_said_given(treatment))
        self.assertTrue(read.last_day_open(treatment))
        found = lice_report.week_treatments(self.bergen, Period.of('week', treatment.start_date))
        self.assertIn(treatment, found)
        self.going_on(services.change_last_day, self.user, treatment, treatment.end_date)
        self.assertFalse(read.never_said_given(self.fresh(treatment)))


class HeldTests(PlannedTestCase):
    def test_the_fish_are_free_until_it_begins_and_held_after_it(self):
        self.plan()
        self.assertEqual(self.held(), [])
        self.harvest(0, count=100, kilos='120')                     # for food, today: nothing was given yet
        self.assertEqual(self.held(day=self.day(-1)), [])
        self.assertEqual([each.until for each in self.held(day=self.day(-3))], [self.day(-10)])
        later = check.assess('harvest', self.t1, self.day(-3), self.batch)          # a harvest planned for the day after it
        self.assertIn('withdrawal', [warning.warning for warning in later.warnings])

    def test_it_stops_nobody_from_moving_or_harvesting_every_fish_before_it(self):
        self.plan()
        self.harvest(0, count=2000, kilos='2400', everything=True)
        self.assertEqual(integrity.problems(), [])


class MovedTests(PlannedTestCase):
    def post(self, **more):
        return self.client.post(reverse('farm:stock_transfer', args=[self.t1.pk]), {
            'token': str(uuid.uuid4()), 'batch': str(self.batch.pk), 'date': self.day(0).isoformat(), 'notes': '', 'reason': 'density',
            'rows-TOTAL_FORMS': '1', 'rows-INITIAL_FORMS': '0', 'rows-MIN_NUM_FORMS': '1', 'rows-MAX_NUM_FORMS': '12',
            'rows-0-unit': str(self.t2.pk), 'rows-0-count': '2000', **more})

    def test_the_move_asks_where_it_is_given(self):
        treatment = self.plan()
        self.assertContains(self.post(), 'Is it given to them in T-02, and who gives it?', status_code=422)
        sent = self.post(course_goes_on='goes_on', course_by='The lice team')
        self.assertEqual(sent.status_code, 302, sent.context and sent.context['form'].errors)
        self.assertEqual(TreatmentMove.objects.get().carried_on_by, 'The lice team')
        treatment = self.fresh(treatment)
        self.assertEqual(courses.places(treatment), {self.t1.pk: self.day(-2), self.t2.pk: self.day(-2)})
        self.assertIn('is given in T-02 from', courses.moves_said(treatment)[0])
        [line] = [each.brought.said() for each in read.recent_treatments([self.t2])[self.t2.pk]]
        self.assertIn('It is given here from', line)
        self.assertEqual(self.held(self.t2), [])
        self.assertEqual([each.until for each in self.held(self.t2, self.day(-3))], [self.day(-10)])
        self.assertEqual(integrity.problems(), [])

    def test_fish_it_is_not_given_to_are_not_held_and_lengthen_nothing(self):
        treatment = self.plan()
        self.move(Answer(False))
        self.assertEqual(self.held(self.t2, self.day(-3)), [])
        self.assertIn('is not given in T-02', courses.moves_said(self.fresh(treatment))[0])
        self.assertEqual([each.until for each in self.held(day=self.day(-3))], [self.day(-10)])

    def test_a_move_nobody_was_asked_about_is_shown_where_the_fish_came(self):
        self.plan()
        self.move()
        [line] = [each.brought.said() for each in read.recent_treatments([self.t2])[self.t2.pk]]
        self.assertIn('nobody has said whether it is given here', line)

    def test_a_course_planned_after_the_fish_had_left_is_not_theirs(self):
        t3 = make_unit('T-03', self.hall)
        self.move(unit=t3)
        self.plan()
        self.assertEqual(read.recent_treatments([t3])[t3.pk], [])
