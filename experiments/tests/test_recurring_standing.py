"""A recurring task at a tank is a standing fact of it (tasks/sealing.py), as its feeding table is: a confidential trial that
meets its days does not take the farm's round of the tank from the people who keep it. It was hidden whole from the day a
trial was booked over any of its days, for good: nobody outside could read, change or end the round that goes on making
their tasks. Each task of it is a record of its own day, and those of the trial's days are the trial's."""
from django.urls import reverse

from core import sealing
from farm.stock.dates import site_today
from farm.tests.helpers import may_record
from tasks import services
from tasks.models import Task, TaskSeries

from . import world
from .test_standing_rows import StandingCase, day_format

RIGHTS = tuple(f'{action}_{model}' for model in ('task', 'taskseries') for action in ('view', 'add', 'change', 'delete'))


class RecurringTaskTests(StandingCase):
    def setUp(self):
        for person in (self.researcher, self.lead):
            may_record(person, *RIGHTS)

    def series(self, first, last=None, title='Check the oxygen'):
        found = TaskSeries(title=title, frequency='daily', starts_on=self.day(first), ends_on=None if last is None else self.day(last))
        found.set_place(self.standing_tank)
        found.save()
        found.assignees.set([self.researcher])
        services.materialise(found)
        return found

    def seen(self, series, user=None):
        with sealing.as_viewer(user or self.researcher):
            return TaskSeries.objects.filter(pk=series.pk).exists()

    def listed(self, look, user=None):
        self.client.force_login(user or self.researcher)
        return world.page_text(self.client.get(reverse('tasks:taskseries_list'), {'ui': look}))

    def test_the_round_is_the_farms_before_a_trial_and_after_it_and_gone_with_the_tank_during_it(self):
        for first, last, there in ((3, 9, True), (-2, 2, False), (-10, -4, True)):
            with self.taken_back(first=first, last=last):
                self.trial(first, last)
                series = self.series(-30)
                self.assertEqual((self.seen(series), self.seen(series, self.lead)), (there, True))
                for look in ('classic', 'next'):
                    self.assertEqual(series.title in self.listed(look), there, look)
                self.client.force_login(self.researcher)
                self.assertEqual(self.client.get(reverse('tasks:taskseries_edit', args=[series.pk])).status_code,
                                 200 if there else 404)

    def test_a_round_of_the_trials_days_alone_stays_the_trials(self):
        self.trial(-10, -4)
        inside, wider = self.series(-9, -5), self.series(-9, 5)
        self.assertEqual((self.seen(inside), self.seen(wider), self.seen(inside, self.lead)), (False, True, True))

    def test_a_first_day_inside_the_trial_is_said_in_words_and_stays_as_it_is(self):
        self.trial(-10, -4)
        series = self.series(-9, 5)
        day = day_format(self.day(-9))
        for look in ('classic', 'next'):
            page = self.listed(look)
            self.assertIn('first day not shown', page)
            self.assertNotIn(f'from {day}', page)
            self.assertIn(f'from {day}', self.listed(look, self.lead))
        self.client.force_login(self.researcher)
        url = reverse('tasks:taskseries_edit', args=[series.pk])
        response = self.client.get(url)
        self.assertNotContains(response, self.day(-9).isoformat())
        self.assertNotContains(response, day)
        self.assertContains(response, 'first day not shown')
        sent = {name: value.isoformat() if hasattr(value, 'isoformat') else value for name, value in
                world.sent(response.context['form'], title='Check the oxygen twice', starts_on=self.day(-8).isoformat()).items()}
        answered = self.client.post(url, sent)
        self.assertEqual(answered.status_code, 302, answered.context and answered.context['form'].errors)
        series.refresh_from_db()
        self.assertEqual((series.title, series.starts_on, series.ends_on), ('Check the oxygen twice', self.day(-9), self.day(5)))

    def test_a_round_changed_before_a_booked_trial_is_changed_on_its_days_too(self):
        """The plan of the trial's days is not for whoever changes the round: left as it was, the old round's tasks would
        stand there beside the new one's."""
        self.trial(3, 9)
        series = self.series(-1)
        with sealing.system('the test counts the plan as stored'):
            before = set(Task.objects.filter(series=series, due_date__gte=self.day(3)).values_list('due_date', flat=True))
        self.assertTrue(before)
        with sealing.as_viewer(self.researcher):
            self.assertLess(Task.objects.filter(series=series, due_date__gte=self.day(3)).count(), len(before))
            found = TaskSeries.objects.get(pk=series.pk)
            found.title = 'Check the oxygen and the flow'
            found.save()
            services.replan(self.researcher, found)
        with sealing.system('the test reads the plan as stored'):
            ahead = Task.objects.filter(series=series, due_date__gte=site_today(series.place_site))    # the day the plan is from
            self.assertEqual(set(ahead.values_list('title', flat=True)), {'Check the oxygen and the flow'})
            self.assertEqual(ahead.count(), len(set(ahead.values_list('due_date', flat=True))))
