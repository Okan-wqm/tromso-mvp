"""The vet's word reaches the keeper, and the keeper's reaches the vet (the vet review's finding 8: the ready role Fish keeper got a 403
on the health events and the treatments, nothing in the unit's drawer said the disease or "keep it apart", no task or message did, and a
keeper could report neither gasping nor wounds)."""
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.urls import reverse

from config import attention
from config.control import health as health_signs
from core import access, roles
from core.testing import delete_confirmed
from tasks import services
from tasks.models import Status, Task

from ..health.services import void_event
from ..models import HealthEvent
from .test_health import HealthTestCase, event_data
from .test_stock import make_unit

ADVICE = 'Keep T-01 apart. Own net and boots.'


class VetsWordCase(HealthTestCase):
    """The vet and the keeper hold the ready roles alone."""

    def setUp(self):
        super().setUp()
        roles.create([roles.ready_role('fish-health'), roles.ready_role('fish-keeper')])
        self.doctor, self.keeper = self.person('vet', 'Fish health'), self.person('keeper', 'Fish keeper')
        self.client.force_login(self.doctor)

    def person(self, name, *groups):
        person = get_user_model().objects.create_user(name, f'{name}@example.com', 'x', first_name=name.title(), last_name='Test')
        person.groups.set(Group.objects.filter(name__in=groups))
        return person

    def advise(self, words=ADVICE, units=None, **fields):
        """An event the vet records through the page."""
        self.client.force_login(self.doctor)
        answer = self.client.post(reverse('farm:healthevent_create'), event_data(
            self.bergen, units=[str(unit.pk) for unit in (units if units is not None else [self.t1])], date=self.today.isoformat(),
            kind='vet_visit', recommendations=words, **fields))
        self.assertEqual(answer.status_code, 302, answer.context and answer.context['form'].errors)
        return HealthEvent.objects.latest('created_at')

    def change(self, event, **fields):
        self.client.force_login(self.doctor)
        event.refresh_from_db()
        data = event_data(self.bergen, units=[str(unit.pk) for unit in event.units.all()], date=event.date.isoformat(), kind=event.kind,
                          recommendations=event.recommendations, version=event.version)
        answer = self.client.post(reverse('farm:healthevent_edit', args=[event.pk]), {**data, **fields})
        self.assertEqual(answer.status_code, 302, answer.context and answer.context['form'].errors)


class TaskTests(VetsWordCase):
    def test_a_recommendation_is_a_task_of_who_keeps_the_fish(self):
        event = self.advise(diagnosis='yersiniosis', confirmation='confirmed')
        task = Task.objects.get()
        self.assertEqual((task.health_event, task.title, task.description, task.place, task.status, task.due_date, task.priority,
                          task.category, task.created_by),
                         (event, 'Fish health recommends: T-01', ADVICE, self.t1, 'open', self.today, 'high', 'health', self.doctor))
        self.assertEqual(set(task.assignees.all()), {self.keeper})
        self.client.force_login(self.keeper)
        for look in ('classic', 'next'):
            page = self.client.get(reverse('tasks:task_list'), {'task': str(task.pk), 'ui': look})
            self.assertContains(page, ADVICE)
            self.assertContains(page, reverse('farm:healthevent_detail', args=[event.pk]))
        self.assertEqual(self.client.post(reverse('tasks:task_complete', args=[task.pk]), {'note': 'Done'}).status_code, 302)
        task.refresh_from_db()
        self.assertEqual((task.status, task.completed_by), (Status.DONE, self.keeper))

    def test_several_units_or_none_are_one_task_at_the_site(self):
        self.advise(units=[self.t1, self.t2])
        self.assertEqual([(task.place, task.title) for task in Task.objects.all()],
                         [(self.bergen, 'Fish health recommends: T-01, T-02')])
        self.advise('Feed less', units=[])
        self.assertEqual(Task.objects.latest('created_at').title, f'Fish health recommends: {self.bergen.name}')

    def test_it_follows_the_event_and_never_doubles(self):
        event = self.advise()
        self.change(event, findings='Seen again')                       # nothing of the task's
        self.assertEqual(Task.objects.get().version, 1)
        self.change(event, recommendations='Feed half', units=[str(self.t2.pk)])
        task = Task.objects.get()
        self.assertEqual((task.description, task.place, task.title), ('Feed half', self.t2, 'Fish health recommends: T-02'))
        self.change(event, recommendations='')
        task.refresh_from_db()
        self.assertEqual((task.status, task.cancel_reason), ('cancelled', 'The recommendation was taken back.'))
        self.change(event, recommendations='Feed a quarter')
        self.assertEqual([task.description for task in Task.objects.filter(status='open')], ['Feed a quarter'])

    def test_done_stays_done_until_something_else_is_recommended(self):
        event = self.advise()
        Task.objects.update(status='done', completed_by=self.keeper, completed_at='2026-01-01T10:00Z')
        self.change(event, units=[str(self.t1.pk), str(self.t2.pk)])
        self.assertEqual(Task.objects.count(), 1)
        self.change(event, recommendations='Now take the dead out twice a day')
        self.assertEqual(Task.objects.filter(status='open').count(), 1)

    def test_closed_or_voided_it_is_over(self):
        closed, voided = self.advise(), self.advise('Count the gasping ones')
        self.change(closed, closed_on=self.today.isoformat())
        void_event(self.doctor, voided, 'Entered twice')
        self.assertEqual({task.health_event_id: (task.status, task.cancel_reason, task.cancelled_by) for task in Task.objects.all()},
                         {closed.pk: ('cancelled', 'The health event was closed.', self.doctor),
                          voided.pk: ('cancelled', 'The health event was voided.', self.doctor)})

    def open_tasks(self):
        return [task.description for task in Task.objects.filter(status='open')]

    def test_an_event_opened_again_is_a_task_again(self):
        event = self.advise()
        self.change(event, closed_on=self.today.isoformat())
        self.assertEqual(self.open_tasks(), [])
        self.change(event, closed_on='')                                # closed by mistake
        self.assertEqual(self.open_tasks(), [ADVICE])
        self.change(event, recommendations='')
        self.change(event, recommendations=ADVICE)                      # the same words, written again
        self.assertEqual(self.open_tasks(), [ADVICE])
        self.assertEqual(Task.objects.filter(status='cancelled', cancelled_with_event=True).count(), 2)

    def test_what_a_person_finished_or_cancelled_does_not_come_back_with_the_event(self):
        boss = get_user_model().objects.create_superuser('boss', 'boss@example.com', 'x')
        for over in (lambda task: services.complete(self.keeper, task, ''), lambda task: services.cancel(boss, task, 'Not needed')):
            event = self.advise()
            over(Task.objects.get(health_event=event))
            self.change(event, closed_on=self.today.isoformat())
            self.change(event, closed_on='')
            self.assertEqual(self.open_tasks(), [])

    def test_reopened_by_a_person_it_is_theirs_to_end(self):
        boss = get_user_model().objects.create_superuser('boss', 'boss@example.com', 'x')
        event = self.advise()
        self.change(event, closed_on=self.today.isoformat())
        services.reopen(boss, Task.objects.get())
        self.assertFalse(Task.objects.get().cancelled_with_event)
        services.cancel(boss, Task.objects.get(), 'Not needed')
        self.change(event, closed_on='')
        self.assertEqual(self.open_tasks(), [])

    def test_without_a_recommendation_and_from_the_start_closed_there_is_none(self):
        self.advise('')
        self.advise(closed_on=self.today.isoformat())
        self.assertFalse(Task.objects.exists())

    def test_a_task_deleted_by_hand_does_not_come_back_with_an_edit_of_something_else(self):
        event = self.advise()
        boss = get_user_model().objects.create_superuser('boss', 'boss@example.com', 'x')
        self.client.force_login(boss)
        delete_confirmed(self.client, reverse('tasks:task_delete', args=[Task.objects.get().pk]))
        self.change(event, findings='Seen again')
        self.assertFalse(Task.objects.exists())


class KeeperTests(VetsWordCase):
    def test_the_drawer_says_the_disease_and_the_recommendation(self):
        self.advise(diagnosis='yersiniosis', confirmation='confirmed')
        self.treat(self.medicine(), 2, 1)
        self.client.force_login(self.keeper)
        for look in ('classic', 'next'):
            drawer = self.client.get(reverse('farm:production_units'), {'unit': str(self.t1.pk), 'ui': look})
            for words in ('Yersiniosis', ADVICE, 'Salmosan vet.'):
                self.assertContains(drawer, words)
        for page in ('farm:healthevent_list', 'farm:treatments'):
            self.assertEqual(self.client.get(reverse(page)).status_code, 200, page)

    def test_the_keeper_reports_what_is_seen_and_the_vet_is_asked_to_look(self):
        self.client.force_login(self.keeper)
        drawer = self.client.get(reverse('farm:production_units'), {'unit': str(self.t1.pk), 'ui': 'classic'})
        [link] = [action['url'] for action in drawer.context['health_actions'] if action['label'] == 'Report what you see']
        form = self.client.get(link).context['form']
        self.assertEqual([form[name].value() for name in ('site', 'units', 'kind', 'date', 'examined_by')],
                         [self.bergen.pk, [self.t1.pk], 'observation', self.today, 'Keeper Test'])
        answer = self.client.post(link, event_data(self.bergen, units=[str(self.t1.pk)], date=self.today.isoformat(),
                                                   signs=['gasping', 'wounds'], examined_by='Keeper Test'))
        self.assertEqual(answer.status_code, 302)
        event = HealthEvent.objects.get()
        self.assertEqual((event.kind, event.signs, event.created_by), ('observation', ['gasping', 'wounds'], self.keeper))
        self.assertEqual((self.client.get(reverse('farm:healthevent_edit', args=[event.pk])).status_code,
                          self.client.get(reverse('farm:healthevent_void', args=[event.pk])).status_code), (403, 403))
        self.assertEqual(attention.observations(self.keeper), [])
        [row] = attention.observations(self.doctor)
        self.assertEqual((row.title, row.head, row.url), (self.bergen.name, '1 observation to look into',
                                                         reverse('farm:healthevent_edit', args=[event.pk])))
        self.assertIn('T-01', row.text)
        self.assertIn('Gasping at the surface, Wounds or ulcers', row.text)
        self.assertIn('1 observation to look into', [sign.text for sign in health_signs(self.doctor)])
        self.change(event, recommendations='More oxygen')
        self.assertEqual(attention.observations(self.doctor), [])

    def test_a_vets_own_observation_and_a_closed_one_ask_nobody(self):
        HealthEvent.objects.create(site=self.bergen, date=self.today, kind='observation', created_by=self.doctor)
        HealthEvent.objects.create(site=self.bergen, date=self.today, kind='observation', created_by=self.keeper, closed_on=self.today)
        self.assertEqual(attention.observations(self.doctor), [])

    def test_several_of_a_site_are_one_row(self):
        other = make_unit('T-07', self.t1.production_department)
        for unit in (self.t1, other):
            HealthEvent.objects.create(site=self.bergen, date=self.today, kind='observation', created_by=self.keeper).units.add(unit)
        [row] = attention.observations(self.doctor)
        self.assertEqual(row.head, '2 observations to look into')
        self.assertIn('T-07', row.text)
        self.assertEqual(self.client.get(row.url).status_code, 200)


class OfferedTests(VetsWordCase):
    """A role a farm has is not written over: the page of the ready roles says what the ready one has more, and opens its form."""

    def test_a_role_made_before_is_offered_what_is_new_and_kept_until_it_is_saved(self):
        boss = get_user_model().objects.create_superuser('boss', 'boss@example.com', 'x')
        self.client.force_login(boss)
        role = Group.objects.get(name='Fish keeper')
        role.permissions.remove(*map(roles.permission, ('farm.view_treatment', 'farm.add_healthevent', 'farm.view_healthevent')))
        page = self.client.get(reverse('core:group_ready'))
        self.assertContains(page, 'The ready role has more than it: Treatments: read; Health events: read, create.')
        address = f"{reverse('core:group_edit', args=[role.pk])}?with=fish-keeper"
        self.assertContains(page, address)
        self.assertContains(page, 'has more than it', count=1)                  # Fish health has all of its own
        for look in ('classic', 'next'):
            form = self.client.get(f'{address}&ui={look}').context['form']
            ticked = {access.perm_name(each) for each in access.permissions() if each.pk in {
                getattr(one, 'pk', one) for one in form['permissions'].value()}}
            self.assertEqual(ticked, set(roles.ready_role('fish-keeper').permissions))
        self.assertFalse(role.permissions.filter(codename='view_treatment').exists(), 'nothing is changed by looking')
        saved = self.client.post(reverse('core:group_edit', args=[role.pk]), {
            'name': 'Fish keeper', 'permissions': [getattr(one, 'pk', one) for one in form['permissions'].value()]})
        self.assertEqual(saved.status_code, 302)
        self.assertTrue(role.permissions.filter(codename='view_treatment').exists())
        self.assertNotContains(self.client.get(reverse('core:group_ready')), 'has more than it')
