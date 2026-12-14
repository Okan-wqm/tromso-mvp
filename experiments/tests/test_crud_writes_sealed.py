"""core-fixes-6a-2 B3 (REVIEW-1 of core-fixes-6a, M6) and the 6a fix-round checks.

B3: health events and planned harvests and transports are written through core/crud, past every write guard. In
PastCellWorld (X's third tank was in X's cell until yesterday; today it is open, with fish), a person outside X with
every right recorded a health event, or a plan, on that tank dated yesterday, inside the cell: a row they can never read,
written into the trial's days. Now the forms ask the guard of their day first (farm.stock.services.refuse_withheld with
`dated`), before anything else is said; X's member records them; a day the person may read is recorded as before; a day
ahead is never asked (a booking ahead is not told).

The fix-round checks of 6a (REVIEW-1, "Fix round check"):
- a health event's void counted the records naming it through the sealed managers: one hidden from the person did not
  stop the void. Now it is counted as the system and said without naming (the delete plan's rule);
- the locks a write takes were read through the sealed managers as the person: a batch hidden from them was not locked,
  so their write and a write of X's team on those fish did not take turns. Now they are taken as stored;
- the guard took a list of units as well as their ids: a list made through a sealed manager as the person leaves out the
  unit the guard is for. Now it takes ids alone."""
from datetime import timedelta

from django.test import Client, TestCase
from django.urls import reverse

from core.softdelete import reaches_hidden
from farm import withdrawal_gate as gate
from farm.models import Batch, HandlingPlanItem, HealthEvent, Treatment
from farm.stock import services as stock_services
from farm.stock.dates import local_today

from ..models import Member, ReplicateUnit
from . import world
from .test_write_paths_sealed import PastCellWorld

HEALTH = ('A unit of this record is in confidential work whose fish data is not shared with you: you cannot record or '
          'void its health records.')
STOCK = ('A unit of this record is in confidential work whose fish data is not shared with you: you cannot record or '
         'void its stock or its feeding.')


class CrudWritesTests(PastCellWorld):
    def client_of(self, user):
        client = Client(raise_request_exception=False)
        client.force_login(user)
        return client

    def event_sent(self, user, day, **fields):
        data = {'site': str(self.site.pk), 'units': [str(self.tank.pk)], 'date': day.isoformat(), 'kind': 'observation',
                'signs': [], 'diagnosis': '', 'confirmation': '', 'examined_by': '', 'vet': '', 'lab': '',
                'lab_reference': '', 'findings': f'seen by {user.username}', 'recommendations': '', 'closed_on': '',
                'outcome': '', **fields}
        return self.client_of(user).post(reverse('farm:healthevent_create'), data)

    def plan_sent(self, user, day, unit=None, batch=None):
        data = {'kind': 'harvest', 'date': day.isoformat(), 'time': '', 'unit': str((unit or self.tank).pk),
                'batch': str((batch or self.open_batch).pk), 'facility': str(self.facility.pk), 'planned_count': '10',
                'planned_kg': '', 'transport': '', 'vessel': '', 'cancelled_reason': '', 'notes': f'by {user.username}'}
        return self.client_of(user).post(reverse('farm:handlingplanitem_create'), data)

    def refused(self, response, words):
        self.assertNotEqual(response.status_code, 500)
        self.assertNotEqual(response.status_code, 302, 'saved')
        self.assertContains(response, words, status_code=response.status_code)

    def test_a_health_event_inside_the_past_cell_is_refused_to_the_outsider(self):
        self.refused(self.event_sent(self.writer, self.yesterday), HEALTH)
        self.assertFalse(HealthEvent.all_objects.filter(findings='seen by writer').exists())
        self.assertEqual(self.event_sent(self.member, self.yesterday).status_code, 302)
        self.assertTrue(HealthEvent.all_objects.filter(findings='seen by member').exists())

    def test_a_health_event_of_a_day_the_outsider_may_read_is_recorded(self):
        self.assertEqual(self.event_sent(self.writer, local_today(self.tank)).status_code, 302)
        self.assertTrue(HealthEvent.all_objects.filter(findings='seen by writer').exists())

    def test_a_health_event_moved_into_the_past_cell_is_refused_to_the_outsider(self):
        today = local_today(self.tank)
        event = HealthEvent.objects.create(site=self.site, date=today, kind='observation', findings='today')
        event.units.set([self.tank])
        client = self.client_of(self.writer)
        edit = reverse('farm:healthevent_edit', args=[event.pk])
        data = {'site': str(self.site.pk), 'units': [str(self.tank.pk)], 'date': self.yesterday.isoformat(),
                'kind': 'observation', 'signs': [], 'diagnosis': '', 'confirmation': '', 'examined_by': '', 'vet': '',
                'lab': '', 'lab_reference': '', 'findings': 'today', 'recommendations': '', 'closed_on': '',
                'outcome': '', 'version': str(HealthEvent.all_objects.get(pk=event.pk).version)}
        self.refused(client.post(edit, data), HEALTH)
        self.assertEqual(HealthEvent.all_objects.get(pk=event.pk).date, today)

    def test_a_plan_inside_the_past_cell_is_refused_to_the_outsider(self):
        self.refused(self.plan_sent(self.writer, self.yesterday), STOCK)
        self.assertFalse(HandlingPlanItem.all_objects.filter(notes='by writer').exists())
        self.assertEqual(self.plan_sent(self.member, self.yesterday).status_code, 302)
        self.assertTrue(HandlingPlanItem.all_objects.filter(notes='by member').exists())

    def test_a_plan_ahead_on_a_unit_booked_ahead_is_not_asked(self):
        """A day ahead is never asked: a cell booked from the day after tomorrow is no writer's to be told. Today is
        the site's, read when the test runs."""
        today = local_today(self.open_tank)
        ahead = today + timedelta(days=2)
        ReplicateUnit.objects.create(replicate=self.replicates[1], unit=self.open_tank, from_on=ahead,
                                     until_on=ahead + timedelta(days=7))
        sent = self.plan_sent(self.writer, ahead + timedelta(days=1), unit=self.open_tank)
        self.assertNotContains(sent, STOCK, status_code=sent.status_code)
        self.assertEqual(sent.status_code, 302)


class FixRoundChecksTests(TestCase):
    """build_sealed's world (X's cell running): an event of the open tank, yesterday, named by a course X gave inside its
    cell (the event is any person's to read; the course is X's)."""

    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls)
        rights = world.area_perms(actions=('view', 'add', 'change', 'delete'), exclude_apps=('reports',))
        cls.outsider = world.person('outsider', *rights)
        cls.member = world.person('member', *rights, *world.EXPERIMENT_RIGHTS)
        Member.objects.create(experiment=cls.experiment, user=cls.member)
        cls.open_event = HealthEvent.objects.create(site=cls.site, date=cls.today - timedelta(days=1),
                                                    kind='observation', findings='open tank, yesterday')
        cls.open_event.units.set([cls.open_tank])
        with gate.opened('test fixture: X\'s course naming the open tank\'s event, straight in the database'):
            course = Treatment.objects.create(method='bath', medicine=cls.medicine, reason='sea_lice',
                                              start_date=cls.today - timedelta(days=1),
                                              end_date=cls.today - timedelta(days=1), health_event=cls.open_event,
                                              notes='XQZ course naming the event')
            course.units.set([cls.sealed_tanks[0]])

    def voided_by(self, user):
        client = Client(raise_request_exception=False)
        client.force_login(user)
        return client.post(reverse('farm:healthevent_void', args=[self.open_event.pk]), {'reason': 'Recorded by mistake'},
                           headers={'X-Modal': '1'})

    def test_an_event_named_by_a_hidden_course_is_not_voided_and_the_course_is_not_named(self):
        refused = self.voided_by(self.outsider)
        self.assertNotEqual(refused.status_code, 500)
        self.assertFalse(HealthEvent.all_objects.get(pk=self.open_event.pk).is_deleted, 'voided past a hidden course')
        self.assertContains(refused, str(reaches_hidden()), status_code=refused.status_code)
        self.assertNotContains(refused, '1 record names this event', status_code=refused.status_code)
        told = self.voided_by(self.member)
        self.assertContains(told, '1 record names this event', status_code=told.status_code)
        self.assertFalse(HealthEvent.all_objects.get(pk=self.open_event.pk).is_deleted)

    def test_the_locks_are_taken_as_stored(self):
        """X's batch, hidden from the outsider, is locked by their write all the same."""
        with world.as_person(self.outsider):
            self.assertFalse(Batch.objects.filter(pk=self.sealed_batch.pk).exists())          # hidden from them
            locked = stock_services.locked(Batch, [self.sealed_batch.pk])
        self.assertIn(self.sealed_batch.pk, locked)

    def test_an_event_of_a_tank_hidden_today_edited_with_no_unit_is_refused(self):
        """X's event of yesterday, on X's first tank: the edit form offers the tank to no one outside X (its choices are
        read as the person), so an outsider's edit sent with no unit, or another day, was asked of no unit at all. The
        guard asks the units the event has as stored too, and the event itself (core-fixes-6a-2, B3's inputs)."""
        event = HealthEvent.objects.create(site=self.site, date=self.today - timedelta(days=world.BEGAN + 2),
                                           kind='observation', findings='before the cell')
        event.units.set([self.sealed_tanks[0]])
        data = {'site': str(self.site.pk), 'units': [], 'date': (self.today - timedelta(days=1)).isoformat(),
                'kind': 'observation', 'signs': [], 'diagnosis': '', 'confirmation': '', 'examined_by': '', 'vet': '',
                'lab': '', 'lab_reference': '', 'findings': 'moved', 'recommendations': '', 'closed_on': '', 'outcome': '',
                'version': str(HealthEvent.all_objects.get(pk=event.pk).version)}

        def edited(user):
            client = Client(raise_request_exception=False)
            client.force_login(user)
            return client.post(reverse('farm:healthevent_edit', args=[event.pk]), data)
        refused = edited(self.outsider)
        self.assertNotEqual(refused.status_code, 302, 'saved')
        self.assertContains(refused, HEALTH, status_code=refused.status_code)
        self.assertEqual(HealthEvent.all_objects.get(pk=event.pk).findings, 'before the cell')
        self.assertEqual(edited(self.member).status_code, 302)
        self.assertEqual(HealthEvent.all_objects.get(pk=event.pk).findings, 'moved')

    def test_a_batch_hidden_from_the_person_is_not_corrected_by_them(self):
        """The locks are taken as stored now, so the service asks itself whether the person may read the batch it
        corrects (its page reaches it through the sealed manager; the service did through its lock)."""
        from django.core.exceptions import ValidationError
        with world.as_person(self.outsider), self.assertRaises(ValidationError):
            stock_services.correct_batch(self.outsider, batch=self.sealed_batch, year_class=2020, provenance='farmed')
        self.assertNotEqual(Batch.all_objects.get(pk=self.sealed_batch.pk).year_class, 2020)

    def test_the_guard_takes_unit_ids_alone(self):
        stock_services.refuse_withheld(self.member, [self.open_tank.pk])
        with self.assertRaises(TypeError):
            stock_services.refuse_withheld(self.member, [self.open_tank])

    def test_a_write_named_with_its_units_still_writes(self):
        """The writes pass their units' ids to the guard (a record of the open tank by the outsider)."""
        with world.as_person(self.outsider):
            stock_services.record_mortality(self.outsider, unit=self.open_tank, batch=self.open_batch, day=self.today,
                                            count=1, cause='disease')
