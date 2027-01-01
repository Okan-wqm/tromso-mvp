"""The tasks at a place where confidential work is done, and the people they are for who do not see it: said to who gives the
task, before and after to who starts a trial there, logged, never blocked (12b-G7); a recurring task whose task was moved to such a place is
planned again without a server error (12b-G11); and the weighings made tasks with a trial's start, for people who see its tanks."""
import html
from datetime import timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core import audit, sealing
from core.models import AuditLog
from core.testing import NoMidnightInside, one_moment
from farm.models.stock import OperationKind
from farm.stock import services as stock_services
from farm.tests.helpers import may_record, role
from tasks import places, read
from tasks.models import Task, TaskSeries
from tasks.tests import SUPERVISOR, form_data
from tasks.tests.test_series import series_data

from .. import design, services
from ..models import Experiment, ExperimentGroup, Member, Replicate, ReplicateUnit
from . import world

LIST = reverse('tasks:taskseries_list')


class SealedPlaceTestCase(NoMidnightInside, TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls, mixed=False)
        planner = role('task planner', *SUPERVISOR)
        for user in (cls.staff, cls.lead):
            user.groups.add(planner)
        cls.sealed_tank = cls.sealed_tanks[2]

    def said(self, response):
        return html.unescape(world.page_text(response))

    def save(self, user, url, data):
        self.client.force_login(user)
        response = self.client.post(url, data, follow=True)
        self.assertTrue(response.redirect_chain, 'the save was refused')
        return self.said(response)

    def add_series(self, user, place, people, title='Oxygen round', **fields):
        page = self.save(user, reverse('tasks:taskseries_create'), series_data(
            place, title=title, assignees=[each.pk for each in people], **{'starts_on': self.today.isoformat(), **fields}))
        with sealing.system('the test reads what was stored'):
            return page, TaskSeries.objects.get(title=title)

    def logged(self, record):
        with sealing.system('the test reads the log'):
            return [entry.changes['Do not see it'] for entry in AuditLog.objects.filter(
                entity_id=str(record.pk), changes__has_key='Do not see it')]


class GivenToSomeoneWhoDoesNotSeeItTests(SealedPlaceTestCase):
    SAID = 'Confidential work is done at this place, and these people do not see it: staff.'

    def test_who_gives_a_recurring_task_is_told_and_the_list_says_it(self):
        page, series = self.add_series(self.lead, self.sealed_tank, [self.staff, self.lead])
        self.assertIn(self.SAID, page)
        self.assertEqual(self.logged(series), [[None, 'staff']])
        for look in ('classic', 'next'):
            listed = self.said(self.client.get(f'{LIST}?ui={look}'))
            self.assertIn('Do not see this place, confidential work is done there: staff', listed)
            self.assertNotIn('Nobody', listed)
        page, _alone = self.add_series(self.lead, self.sealed_tank, [self.staff], title='Night round')
        for look in ('classic', 'next'):
            self.assertIn('Nobody', self.said(self.client.get(f'{LIST}?ui={look}')))

    def test_who_gives_a_task_is_told_and_its_drawer_says_it(self):
        page = self.save(self.lead, reverse('tasks:task_create'), form_data(
            site=places.site_key(self.sealed_tank), location=places.token(self.sealed_tank), title='Net check',
            due_date=self.today.isoformat(), assignees=[self.staff.pk]))
        self.assertIn(self.SAID, page)
        with sealing.system('the test reads what was stored'):
            task = Task.objects.get(title='Net check')
        self.assertEqual(self.logged(task), [[None, 'staff']])
        for look in ('classic', 'next'):
            drawer = self.said(self.client.get(f'{reverse("tasks:task_list")}?task={task.pk}&ui={look}'))
            self.assertIn('Do not see this place, confidential work is done there: staff', drawer)

    def test_nothing_is_said_where_everyone_sees_the_task(self):
        page, series = self.add_series(self.lead, self.open_tank, [self.staff])
        self.assertNotIn('Confidential work', page)
        page, sealed = self.add_series(self.lead, self.sealed_tank, [self.lead], title='Night round')
        self.assertNotIn('Confidential work', page)
        self.assertEqual(self.logged(series) + self.logged(sealed), [])
        self.assertNotIn('confidential', self.said(self.client.get(LIST)))

    def test_who_does_not_see_the_place_is_told_nothing_of_it(self):
        """A routine of the staff at an open unit; the unit is booked meanwhile: their own edit page is gone, and the list
        they read holds no word of it."""
        _page, series = self.add_series(self.lead, self.sealed_tank, [self.staff])
        self.client.force_login(self.staff)
        listed = self.said(self.client.get(LIST))
        self.assertNotIn('Oxygen round', listed)
        self.assertNotIn('onfidential', listed)


class RecordNotSeenTests(SealedPlaceTestCase):
    """A task whose record was made in confidential work that is over: its days reach back into it, the task itself is in the
    open. What the task says of its record is what the person looking may see, in the same words with the trial as without."""

    def test_a_task_says_of_its_record_what_a_farm_without_the_trial_says(self):
        task = Task(title='Collect the dead', due_date=self.today, record_kind='mortality')
        task.set_place(self.open_tank)
        task.save()
        Task.objects.filter(pk=task.pk).update(created_at=timezone.now() - timedelta(days=4))
        self.client.force_login(may_record(self.staff, 'add_stockoperation'))
        address = f'{reverse("tasks:task_list")}?task={task.pk}'

        def said():
            pages = [self.client.get(f'{address}&ui={look}') for look in ('classic', 'next')]
            return [(page.context['recorded'].said, page.context['record_url']) for page in pages]
        without = said()
        self.assertIn('Not recorded at T-01', without[0][0])
        self.assertIn('as far as you may see', without[0][0])
        self.assertIn(reverse('farm:stock_mortality', args=[self.open_tank.pk]), without[0][1])
        stock_services.record_mortality(self.boss, unit=self.open_tank, batch=self.open_batch,
                                        day=self.today - timedelta(days=3), count=2, cause='disease')
        self.assertIn('Recorded at T-01', said()[0][0])                            # in the open, it is there for them
        ReplicateUnit.objects.create(replicate=self.replicates[1], unit=self.open_tank,
                                     from_on=self.today - timedelta(days=4), until_on=self.today - timedelta(days=2))
        self.assertEqual(said(), without)
        self.client.force_login(self.lead)
        self.assertIn('Recorded at T-01', said()[0][0])


class BookedTestCase(SealedPlaceTestCase):
    """An ordinary unit, which the lead books for a confidential trial and then starts it. A draft seals nothing, however its
    tanks are placed (README, When sealing starts; experiments 0007): the unit's tasks go out of sight with the start."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.trial = Experiment.objects.create(
            code='E-2000-001', name='Diet', site=cls.site, species=cls.salmon, duration_days=20, starts_on=cls.today,
            hypothesis='h', primary_endpoint='bfcr', allocation_method='manual', allocation_note='Free tanks')
        Member.objects.create(experiment=cls.trial, user=cls.lead, role='lead')
        cls.slot = Replicate.objects.create(group=ExperimentGroup.objects.create(experiment=cls.trial, name='A'), number=1)

    def book(self, user=None, tank=None):
        self.trial.refresh_from_db()
        return self.save(user or self.lead, reverse('experiments:experiment_places', args=[self.trial.pk]), {
            'version': str(self.trial.version), 'seed': '1', 'note': 'as planned', 'action': 'save',
            'places-TOTAL_FORMS': '1', 'places-INITIAL_FORMS': '1', 'places-MIN_NUM_FORMS': '0', 'places-MAX_NUM_FORMS': '1000',
            'places-0-replicate': str(self.slot.pk), 'places-0-tanks': [str((tank or self.open_tank).pk)], 'places-0-system': '',
            'places-0-first': '', 'places-0-last': ''})

    def start(self, user=None):
        url = reverse('experiments:experiment_start', args=[self.trial.pk])
        self.client.force_login(user or self.lead)
        form = self.client.get(url).context['form']
        page = self.save(user or self.lead, url, {'version': str(form['version'].value()),
                                                  'start_ack': form.fields['start_ack'].widget.fingerprint})
        self.trial.refresh_from_db()
        self.assertEqual(self.trial.status, 'running')
        return page


class BookedUnderARoutineTests(BookedTestCase):
    """The staff's own routine at the unit."""

    def test_who_starts_the_trial_is_told_whose_routine_stops(self):
        _page, series = self.add_series(self.staff, self.open_tank, [self.staff])
        page = self.book()
        self.assertTrue(ReplicateUnit.objects.filter(replicate=self.slot, unit=self.open_tank).exists())
        self.assertNotIn('people who do not see them', page)                      # a draft hides nothing from them
        self.assertEqual(self.logged(series), [])
        self.client.force_login(self.staff)
        self.assertIn('Oxygen round', self.said(self.client.get(LIST)))
        page = self.start()
        self.assertIn('are for people who do not see them: Oxygen round (staff).', page)
        self.assertEqual(self.logged(series), [[None, 'staff']])
        self.client.force_login(self.staff)
        self.assertNotIn('Oxygen round', self.said(self.client.get(LIST)))        # why it has to be said

    def test_who_may_not_read_tasks_is_told_that_there_are_some_not_which(self):
        self.add_series(self.staff, self.open_tank, [self.staff])
        lead = world.person('lead2', *world.EXPERIMENT_RIGHTS, 'farm.view_tank', 'farm.view_system')
        Member.objects.filter(experiment=self.trial).update(user=lead)
        self.book(lead)
        page = self.start(lead)
        self.assertIn('There are tasks at the places of this experiment for people who do not see them', page)
        self.assertNotIn('Oxygen round', page)

    def test_nothing_is_said_when_nobody_loses_a_task(self):
        self.add_series(self.lead, self.open_tank, [self.lead])
        self.assertNotIn('people who do not see them', self.book() + self.start())

    def test_a_trial_that_starts_before_its_first_day_is_said_too(self):
        """A routine without an end meets the days to come: its tasks of those days go out of sight with the start and the routine
        itself on day 0, and then nobody is there to say it. Until then it is the staff's to read (tasks/sealing.py)."""
        _page, series = self.add_series(self.staff, self.open_tank, [self.staff])
        Experiment.objects.filter(pk=self.trial.pk).update(starts_on=self.today + timedelta(days=30))
        self.book()
        self.assertIn('are for people who do not see them: Oxygen round (staff).', self.start())
        self.assertEqual(self.logged(series), [[None, 'staff']])
        self.client.force_login(self.staff)
        self.assertIn('Oxygen round', self.said(self.client.get(LIST)))

    AHEAD = 'go out of sight of the people they are for: {}. First give them to someone who will see them.'

    def dialog(self, user=None):
        """What the Start dialog says, in both looks."""
        self.client.force_login(user or self.lead)
        url = reverse('experiments:experiment_start', args=[self.trial.pk])
        return [self.said(self.client.get(f'{url}?ui={look}')) for look in ('classic', 'next')]

    def test_the_start_dialog_says_ahead_which_tasks_go_out_of_sight(self):
        """Said after the start alone, it came too late to give the oxygen round to someone else first."""
        _page, series = self.add_series(self.staff, self.open_tank, [self.staff, self.lead])
        task = Task(title='Net check', due_date=self.today + timedelta(days=2))
        task.set_place(self.open_tank)
        task.save()
        task.assignees.add(self.staff)
        self.book()
        named = 'Oxygen round (staff); Net check (staff)'
        for page in self.dialog():
            self.assertIn(self.AHEAD.format(named), page)
        self.assertEqual(self.logged(series), [])                                  # a dialog that is read writes nothing
        self.assertIn(f'are for people who do not see them: {named}.', self.start())
        self.assertEqual(self.logged(series), [[None, 'staff']])

    def test_the_start_dialog_says_nothing_ahead_that_will_not_be_so(self):
        """Tasks before its first day or after its last, a routine of the trial's own people, a trial open to everyone."""
        self.add_series(self.lead, self.open_tank, [self.lead], title='Lead round')
        Experiment.objects.filter(pk=self.trial.pk).update(starts_on=self.today + timedelta(days=5))
        self.add_series(self.lead, self.open_tank, [self.staff], title='Until day 0',
                        ends_on=(self.today + timedelta(days=4)).isoformat())
        self.add_series(self.lead, self.open_tank, [self.staff], title='After it',
                        starts_on=(self.today + timedelta(days=26)).isoformat())
        self.book()
        for page in self.dialog():
            self.assertNotIn('out of sight', page)
        self.assertNotIn('people who do not see them', self.start())

    def test_nothing_is_said_ahead_of_a_trial_open_to_everyone(self):
        self.add_series(self.staff, self.open_tank, [self.staff])
        self.book()
        self.assertIn('out of sight', self.dialog()[0])
        Experiment.objects.filter(pk=self.trial.pk).update(audience='open')
        for page in self.dialog():
            self.assertNotIn('out of sight', page)

    def test_who_may_not_read_tasks_is_told_ahead_that_there_are_some_not_which(self):
        lead = world.person('trial_lead', *world.EXPERIMENT_RIGHTS, 'farm.view_tank', 'farm.view_system')
        Member.objects.filter(experiment=self.trial).update(user=lead)
        self.add_series(self.staff, self.open_tank, [self.staff])
        self.book(lead)
        for page in self.dialog(lead):
            self.assertIn('tasks at its places go out of sight of the people they are for', page)
            self.assertNotIn('Oxygen round', page)

    def amend(self, route, **data):
        placed = ReplicateUnit.objects.get(replicate=self.slot, unit=self.open_tank)
        return self.save(self.lead, reverse(f'experiments:{route}', args=[self.trial.pk, placed.pk]), {
            'version': str(self.trial.version), 'reason': 'Pump', **data})

    def test_who_replaces_a_tank_is_told_whose_routine_stops_at_the_new_one(self):
        other = world.make_unit('T-02', self.hall)
        _page, series = self.add_series(self.staff, other, [self.staff], title='Night round')
        self.book()
        self.assertNotIn('people who do not see them', self.start())
        page = self.amend('experiment_replace', new_unit=str(other.pk),
                          from_day=(self.today + timedelta(days=1)).isoformat())
        self.assertTrue(ReplicateUnit.objects.filter(replicate=self.slot, unit=other).exists())
        self.assertIn('are for people who do not see them: Night round (staff).', page)
        self.assertEqual(self.logged(series), [[None, 'staff']])

    def test_who_releases_a_tank_is_told_whose_routine_stays_out_of_sight(self):
        """A routine that ran on the trial's days stays with them after the tank has left, and goes on being planned."""
        _page, series = self.add_series(self.staff, self.open_tank, [self.staff])
        self.book()
        self.start()
        page = self.amend('experiment_release', last_day=self.today.isoformat())
        self.assertEqual(ReplicateUnit.objects.get(replicate=self.slot).until_on, self.today)
        self.assertIn('are for people who do not see them: Oxygen round (staff).', page)
        self.assertEqual(self.logged(series), [[None, 'staff'], [None, 'staff']])

    def test_who_closes_a_running_trial_to_its_readers_is_told(self):
        _page, series = self.add_series(self.staff, self.open_tank, [self.staff])
        Experiment.objects.filter(pk=self.trial.pk).update(audience='open')
        self.assertNotIn('people who do not see them', self.book() + self.start())
        self.assertEqual(self.logged(series), [])
        sharing = reverse('experiments:experiment_sharing', args=[self.trial.pk])
        page = self.save(self.lead, sharing, {'audience': 'sealed'})
        self.assertIn('are for people who do not see them: Oxygen round (staff).', page)
        self.assertEqual(self.logged(series), [[None, 'staff']])

    def test_a_draft_placed_where_another_trial_runs_says_and_logs_nothing_of_it_again(self):
        """The routine is out of the staff's sight for the running trial's sake, said and logged when it was given; a later
        draft on the tank, and who may read that draft, change nobody's sight."""
        _page, series = self.add_series(self.lead, self.sealed_tank, [self.staff])
        Experiment.objects.filter(pk=self.trial.pk).update(starts_on=self.today + timedelta(days=90))
        page = self.book(tank=self.sealed_tank)
        self.assertTrue(ReplicateUnit.objects.filter(replicate=self.slot, unit=self.sealed_tank).exists())
        page += self.save(self.lead, reverse('experiments:experiment_sharing', args=[self.trial.pk]), {'audience': 'private'})
        self.trial.refresh_from_db()
        self.assertEqual(self.trial.audience, 'private')
        self.assertNotIn('people who do not see them', page)
        self.assertEqual(self.logged(series), [[None, 'staff']])


class LogOfAWithdrawnPlanTests(BookedTestCase):
    """12b-G12: the entries that made the planned tasks were written before the trial started; once the plan is withdrawn no
    row was left to hide them, and the log showed who does what in the trial's tank on which day."""

    def read_by(self, user):
        with world.as_person(user):
            return [entry.action for entry in audit.readable(user).filter(entity_type='task', entity_label='Oxygen round')]

    def pause(self, user, series):
        with sealing.system('the test reads the version'):
            version = TaskSeries.objects.get(pk=series.pk).version
        self.save(user, reverse('tasks:taskseries_edit', args=[series.pk]), series_data(
            self.open_tank, title='Oxygen round', starts_on=self.today.isoformat(), assignees=[self.staff.pk], is_active='',
            version=str(version)))
        with sealing.system('the test reads what was stored'):
            self.assertFalse(Task.all_objects.filter(series=series, occurrence_date__gt=self.today).exists())

    def test_the_log_of_a_plan_withdrawn_inside_a_trial_goes_with_it(self):
        _page, series = self.add_series(self.staff, self.open_tank, [self.staff])
        self.assertEqual(self.read_by(self.researcher), ['create'] * 15)
        self.book()
        self.assertEqual(self.read_by(self.researcher), ['create'] * 15)         # a draft hides nothing
        self.start()
        self.assertEqual(self.read_by(self.researcher), [])
        self.pause(self.lead, series)
        self.assertEqual(self.read_by(self.researcher), [])
        self.assertEqual(sorted(self.read_by(self.lead)), ['create'] * 15 + ['delete'] * 15)

    def test_the_log_of_a_plan_withdrawn_where_everyone_sees_it_stays(self):
        _page, series = self.add_series(self.staff, self.open_tank, [self.staff])
        self.pause(self.staff, series)
        self.assertEqual(sorted(self.read_by(self.researcher)), ['create'] * 15 + ['delete'] * 15)


class PlannedAgainTests(SealedPlaceTestCase):
    def test_a_day_whose_task_was_moved_out_of_sight_is_not_made_again(self):
        """12b-G11: the staff renames the routine after the lead moved one of its tasks into the trial: a server error."""
        _page, series = self.add_series(self.staff, self.open_tank, [self.staff])
        moved = Task.objects.get(series=series, occurrence_date=self.today + timedelta(days=2))
        self.save(self.lead, reverse('tasks:task_edit', args=[moved.pk]), form_data(
            title=moved.title, category='other', site=places.site_key(self.sealed_tank),
            location=places.token(self.sealed_tank), due_date=moved.due_date.isoformat(), assignees=[self.lead.pk],
            version=str(moved.version)))
        page = self.save(self.staff, reverse('tasks:taskseries_edit', args=[series.pk]), series_data(
            self.open_tank, title='Oxygen round, twice', starts_on=self.today.isoformat(), assignees=[self.staff.pk],
            version=str(series.version)))
        self.assertIn('Oxygen round, twice', page)
        self.assertNotIn('XQZ', page)
        with sealing.system('the test reads what was stored'):
            days = list(Task.all_objects.filter(series=series).values_list('occurrence_date', flat=True))
        self.assertEqual(len(days), len(set(days)))
        self.assertEqual(len(days), 15)


class ReachingTests(SealedPlaceTestCase):
    def test_records_everyone_sees_cost_no_question_per_person(self):
        for number in range(3):
            self.add_series(self.staff, self.open_tank, [self.staff, self.lead], title=f'Round {number}')
        series = list(TaskSeries.objects.prefetch_related('assignees'))
        # who may read tasks, what is hidden from a viewer nobody has granted anything, and these records as that viewer:
        # three however many the records and their people are
        with self.assertNumQueries(3):
            found = read.reaching(series)
        with self.assertNumQueries(3):
            read.reaching(series[:1])
        self.assertEqual({(len(each.seen_by), len(each.lost), len(each.blind)) for each in found.values()}, {(2, 0, 0)})


class WeighingTaskTests(BookedTestCase):
    """E2: the weighings a trial's figures are read from, made tasks with its start for people who will see its tank. Their
    words are any farm's, and who is kept out of the trial reads no difference."""

    TITLE = 'Weigh the fish'

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.keeper = world.person('keeper', 'experiments.oversee_experiment', 'tasks.view_task', 'farm.view_tank',
                                  'farm.view_system', 'farm.view_stockoperation')
        cls.last = cls.today + timedelta(days=20)

    def begin(self, user=None, **chosen):
        """The start posted as the dialog offers it, with what was chosen of the weighings."""
        url = reverse('experiments:experiment_start', args=[self.trial.pk])
        self.client.force_login(user or self.lead)
        form = self.client.get(url).context['form']
        return self.client.post(url, {'version': str(form['version'].value()),
                                      'start_ack': form.fields['start_ack'].widget.fingerprint, **chosen}, follow=True)

    def tasks(self):
        with sealing.system('the test reads what was stored'):
            return [(task.title, task.unit.code, task.due_date, sorted(user.username for user in task.assignees.all()),
                     task.created_by) for task in Task.objects.filter(title=self.TITLE).order_by('due_date')]

    def test_the_dialog_offers_them_to_those_who_will_see_the_tank(self):
        self.book()
        self.client.force_login(self.lead)
        url = reverse('experiments:experiment_start', args=[self.trial.pk])
        for look in ('classic', 'next'):
            page = self.said(self.client.get(f'{url}?ui={look}'))
            self.assertIn('Make tasks for the weighings', page)
            self.assertIn(f'1 tank on {self.today:%d.%m.%Y}; 1 tank on {self.last:%d.%m.%Y}', page)
        form = self.client.get(url).context['form']
        offered = {user.username for user in form.fields['weighed_by'].queryset}
        self.assertTrue({'lead', 'keeper'} <= offered)
        self.assertNotIn('staff', offered)
        self.assertEqual(form['weighed_by'].value(), [self.lead.pk])

    def test_a_tick_makes_one_at_the_tank_on_its_first_day_and_on_its_last(self):
        self.book()
        page = self.said(self.begin(weigh='on', weighed_by=[self.lead.pk, self.keeper.pk]))
        self.assertIn('2 tasks made for the weighings', page)
        self.assertNotIn('people who do not see them', page)
        code = self.open_tank.code
        self.assertEqual(self.tasks(), [(self.TITLE, code, day, ['keeper', 'lead'], self.lead)
                                        for day in (self.today, self.last)])
        with sealing.system('the test reads what was stored'):               # each ends in a weighing: its form opens from it
            self.assertEqual({task.record_kind for task in Task.objects.filter(title=self.TITLE)}, {OperationKind.WEIGHING})
        self.client.force_login(self.keeper)                                  # who keeps the fish sees that it is due
        for look in ('classic', 'next'):
            listed = self.said(self.client.get(f'{reverse("tasks:task_list")}?ui={look}'))
            self.assertIn(self.TITLE, listed)
            self.assertNotIn(self.trial.code, listed)

    def test_no_tick_makes_none_and_a_tick_without_a_person_asks_who(self):
        self.book()
        response = self.begin(weigh='on')
        self.assertEqual((response.status_code, response.context['form'].errors['weighed_by']),
                         (422, ['Choose who weighs, or untick the tasks.']))
        self.assertEqual(self.begin(weigh='on', weighed_by=[self.staff.pk]).status_code, 422)          # does not see it
        self.trial.refresh_from_db()
        self.assertEqual((self.trial.status, self.tasks()), ('draft', []))
        self.begin(weighed_by=[self.lead.pk])
        self.trial.refresh_from_db()
        self.assertEqual((self.trial.status, self.tasks()), ('running', []))

    def test_the_service_takes_nobody_who_does_not_see_the_tank_and_no_one_who_may_not_make_tasks(self):
        self.book()
        self.trial.refresh_from_db()
        seen = design.assess(self.trial).fingerprint
        with self.assertRaises(ValidationError), world.as_person(self.lead):
            services.start(self.lead, self.trial, seen, self.trial.version, weighed_by=[self.staff])
        other = world.person('lead2', *world.EXPERIMENT_RIGHTS, 'farm.view_tank', 'farm.view_system', 'tasks.view_task')
        Member.objects.filter(experiment=self.trial).update(user=other)
        self.client.force_login(other)
        page = self.client.get(reverse('experiments:experiment_start', args=[self.trial.pk]))
        self.assertNotIn('weigh', page.context['form'].fields)
        with self.assertRaises(PermissionDenied), world.as_person(other):
            services.start(other, self.trial, seen, self.trial.version, weighed_by=[other])
        self.trial.refresh_from_db()
        self.assertEqual((self.trial.status, self.tasks()), ('draft', []))

    def test_an_outsider_reads_no_difference(self):
        """The trial starts ahead of its day 0, so its tank is still the farm's today: the tasks on it are not."""
        first = self.today + timedelta(days=3)
        Experiment.objects.filter(pk=self.trial.pk).update(starts_on=first)
        self.book()
        self.staff.groups.add(role('reads the tanks and the log', 'view_stockoperation', 'view_tank', 'view_auditlog'))

        def reads():
            self.client.force_login(self.staff)
            asked = [f'{reverse("tasks:task_list")}?ui={look}&view={view}' for look in ('classic', 'next')
                     for view in ('', 'open', 'done')]
            asked += [f'{reverse("farm:production_units")}?ui={look}&unit={self.open_tank.pk}' for look in ('classic', 'next')]
            asked += [f'{reverse("core:activity_log")}?ui=classic', f'{reverse("production_home")}?ui=next']
            pages = {url: self.client.get(url) for url in asked}
            self.assertEqual({page.status_code for page in pages.values()}, {200})
            return {url: world.page_text(page) for url, page in pages.items()}
        with one_moment():
            before = reads()
            self.assertTrue(all(self.open_tank.code in page for url, page in before.items() if 'unit=' in url))
            self.begin(weigh='on', weighed_by=[self.lead.pk])
            self.assertEqual([day for _title, _code, day, *_rest in self.tasks()], [first, first + timedelta(days=20)])
            after = reads()
        for url, page in before.items():
            with self.subTest(url=url):
                self.assertEqual(after[url], page)
