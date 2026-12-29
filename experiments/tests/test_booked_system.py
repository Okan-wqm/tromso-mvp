"""A system booked whole (EXP-6): the farm's forms say until when, before the database refuses a tank that joins or leaves it
or a system put under it (each was a server error); a stored system the person is not shown is kept and said, never "Not in
a system"; and the booking ends with the last of its tanks, so the loop is the farm's again."""
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.db import IntegrityError, connection, transaction
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import translation
from django.utils.formats import date_format

from core import sealing
from core.models import AuditLog
from core.testing import StartedClock, database_now, one_moment
from farm.models import Site, System, Tank

from .. import sealing as experiment_sealing, services
from ..models import Experiment, ReplicateSystem, ReplicateUnit
from . import world

HIDDEN = 'In a system not shown to you'


class BookedSystem(TestCase):
    """The scene of the tests below: X has the system XQZ-S whole, with its two tanks."""
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls, mixed=False)
        rights = world.area_perms(actions=('view', 'change'), exclude_apps=('reports',))
        cls.worker = world.person('worker', *rights)                                                         # outside X
        cls.member = world.person('lead2', *rights, 'experiments.oversee_experiment')                    # sees the units
        cls.until = cls.booking.until_on

    def post(self, user, route, pk, **changes):
        client = Client(raise_request_exception=False)
        client.force_login(user)
        url = reverse(route, args=[pk])
        with translation.override('en'):
            form = client.get(url).context['form']
            with world.as_person(user):
                data = world.sent(form, **changes)
            return client.post(url, data)

    def stored(self, model, pk, *fields):
        with sealing.system('a test: the row as stored'):
            return model.all_objects.values_list(*fields).get(pk=pk)

    def leave(self, *tanks, last=None):
        """The tanks leave the experiment after `last`, or after yesterday as it is now (a midnight may have passed since the
        scene was made), asked and judged at one moment; returns that day."""
        with one_moment(), world.as_person(self.lead):
            last = last or experiment_sealing.today(self.site) - timedelta(days=1)
            for tank in tanks:
                services.release_unit(self.lead, ReplicateUnit.objects.get(unit=tank), last, 'XQZ the pump failed',
                                      Experiment.objects.get(pk=self.experiment.pk).version)
        return last

    def bookings(self):
        with sealing.system('a test: the bookings as stored'):
            return list(ReplicateSystem.objects.filter(replicate=self.replicates[0]).order_by('system__code')
                        .values_list('system__code', 'until_on', 'left_reason'))

    def said(self, response, field):
        return response.context['form'].errors.get(field, [])


class BookedSystemTests(BookedSystem):
    # ---- the farm's forms --------------------------------------------------------------------------------------
    def test_a_tank_into_a_booked_system_is_refused_on_the_field_with_the_day(self):
        with translation.override('en'):
            day = date_format(self.until, 'DATE_FORMAT')
        before = self.stored(Tank, self.open_tank.pk, 'system_id')
        response = self.post(self.member, 'farm:tank_edit', self.open_tank.pk, system=str(self.sealed_system.pk))
        self.assertEqual(self.said(response, 'system'), [
            f'The system is booked to an experiment until {day}: a unit joins or leaves it after that day.'])
        self.assertNotIn(self.experiment.code, str(response.context['form'].errors))
        self.assertEqual(self.stored(Tank, self.open_tank.pk, 'system_id'), before)

    def test_a_drafts_booking_counts_and_tells_an_outsider_the_day_alone(self):
        with sealing.system('a test: X as a draft'), connection.cursor() as cursor:
            cursor.execute('SET CONSTRAINTS ALL IMMEDIATE')    # a table with pending deferred checks cannot be altered
            cursor.execute('ALTER TABLE experiments DISABLE TRIGGER trg_experiments_frozen')
            cursor.execute("UPDATE experiments SET status = 'draft' WHERE id = %s", [self.experiment.pk])
            cursor.execute('ALTER TABLE experiments ENABLE TRIGGER trg_experiments_frozen')
        response = self.post(self.worker, 'farm:tank_edit', self.open_tank.pk, system=str(self.sealed_system.pk))
        self.assertEqual(len(self.said(response, 'system')), 1)
        self.assertNotIn('XQZ diet', world.page_text(response))

    def test_a_system_under_a_booked_one_is_refused_on_the_field(self):
        other = System.objects.create(site=self.site, production_department=self.hall, name='Other loop', code='OTHER-S')
        response = self.post(self.member, 'farm:system_edit', other.pk, parent=str(self.sealed_system.pk))
        self.assertIn('is booked to an experiment until', self.said(response, 'parent')[0])
        response = self.post(self.member, 'farm:system_edit', self.sealed_system.pk, parent=str(other.pk))
        self.assertIn('is booked to an experiment until', self.said(response, 'parent')[0])
        self.assertEqual(self.stored(System, self.sealed_system.pk, 'parent_id'), (None,))

    def test_a_stored_system_the_person_is_not_shown_is_said_and_kept(self):
        self.leave(self.sealed_tanks[1])                                           # the loop is still booked for its other tank
        tank = self.sealed_tanks[1]
        client = Client()
        client.force_login(self.worker)
        with translation.override('en'):
            for look in ('classic', 'next'):
                page = world.page_text(client.get(reverse('farm:tank_list'), {'ui': look}))
                self.assertIn(tank.code, page)
                self.assertNotIn('XQZ loop', page)
                self.assertIn(HIDDEN, page)
                # what the unit was in over time, on its own page, names it no more than the list does (FAC-1)
                part = next(part for part in client.get(reverse('farm:tank_detail', args=[tank.pk]),
                                                        {'ui': look}).context['parts'] if part['key'] == 'stays')
                self.assertIn(HIDDEN, str(part))
                self.assertNotIn('XQZ', str(part))
        response = self.post(self.worker, 'farm:tank_edit', tank.pk, notes='Cleaned')
        self.assertIn(response.status_code, (200, 302))
        self.assertEqual(self.stored(Tank, tank.pk, 'notes', 'system_id'), ('Cleaned', self.sealed_system.pk))

    def test_a_copy_of_a_unit_says_nothing_of_the_experiment(self):
        """C11: a unit hidden from the person is not there to copy, as one that never was; the copy of a unit left in a system
        they are not shown leaves the system empty, says so and nothing of why."""
        outsider = world.person('adds', *world.area_perms(actions=('view', 'add'), exclude_apps=('reports',)))
        self.leave(self.sealed_tanks[1])
        hidden, left = self.sealed_tanks[:2]
        shown = 'XQZ tank XQZ-2 (XQZ-2)'                                           # the name it has on the list, too
        create, client = reverse('farm:tank_create'), Client()
        client.force_login(outsider)
        with translation.override('en'):
            answers = [client.get(create, {'copy': pk}) for pk in (hidden.pk, 'c0ffee00-0000-4000-8000-000000000000')]
            self.assertEqual([answer.status_code for answer in answers], [404, 404])
            self.assertEqual(*(world.page_text(answer).replace(str(hidden.pk), 'ID')
                               .replace('c0ffee00-0000-4000-8000-000000000000', 'ID') for answer in answers))
            for look in ('classic', 'next'):
                self.assertNotIn(f'copy={hidden.pk}', world.page_text(client.get(reverse('farm:tank_list'), {'ui': look})))
                page = client.get(create, {'copy': left.pk, 'ui': look})
                form, text = page.context['form'], world.page_text(page)
                self.assertEqual((form['production_department'].value(), form['system'].value()), (self.hall.pk, None))
                self.assertIn(f'The system of {shown} is not filled in', text)
                self.assertNotIn('XQZ', text.replace(shown, ''))
                self.assertNotIn(HIDDEN, text)
                self.assertNotIn(str(self.sealed_system.pk), text)
            # who is in the experiment's team sees the system, and it is filled in for them
            member = world.person('adds2', *world.area_perms(actions=('view', 'add'), exclude_apps=('reports',)),
                                  'experiments.oversee_experiment')
            client.force_login(member)
            self.assertEqual(client.get(create, {'copy': left.pk}).context['form']['system'].value(), self.sealed_system.pk)

    # ---- the booking ends with its last tank -------------------------------------------------------------------------
    def test_the_booking_ends_with_the_last_of_its_tanks(self):
        self.leave(self.sealed_tanks[1])
        self.assertEqual(self.bookings(), [('XQZ-S', self.until, '')])
        yesterday = self.leave(self.sealed_tanks[0])
        self.assertEqual(self.bookings(), [('XQZ-S', yesterday, 'XQZ the pump failed')])
        entry = AuditLog.objects.filter(entity_id=str(self.experiment.pk), changes__has_key='Places').latest('created_at')
        self.assertIn(f'XQZ-S ({self.booking.from_on.isoformat()} to {yesterday.isoformat()})', entry.changes['Places'][1])

    def test_the_booking_ends_on_the_last_day_of_the_tank_that_stays_longest(self):
        self.leave(self.sealed_tanks[1], last=self.today + timedelta(days=3))
        self.leave(self.sealed_tanks[0])
        self.assertEqual(self.bookings()[0][1], self.today + timedelta(days=3))


class BookingGuardTests(StartedClock, BookedSystem):
    """What the database's guard says of a booking, and until when. The form reads the code's clock
    (read.system_booked_until) and the trigger the database's (system_booked_from_today), each for the day on the site's
    clock: one day in production, where both are the machine's clock, a day apart in a run whose code's clock is set ahead.
    So the class's clock starts at the database's own moment and runs on with it."""

    @classmethod
    def setUpClass(cls):
        cls.NOW = database_now()
        super().setUpClass()

    def test_the_databases_own_refusal_reaches_the_form(self):
        """A booking made between the check and the save: the trigger names itself, so the form says it (no server error)."""
        for table, sql, name in (('tanks', 'UPDATE tanks SET system_id = %s WHERE id = %s', 'trg_tanks_system_booked'),):
            with self.assertRaises(IntegrityError) as caught, transaction.atomic(), connection.cursor() as cursor:
                cursor.execute(sql, [self.sealed_system.pk, self.open_tank.pk])
            self.assertEqual(caught.exception.__cause__.diag.constraint_name, name, table)
        other = System.objects.create(site=self.site, production_department=self.hall, name='Other loop', code='OTHER-S')
        with self.assertRaises(IntegrityError) as caught, transaction.atomic(), connection.cursor() as cursor:
            cursor.execute('UPDATE systems SET parent_id = %s WHERE id = %s', [self.sealed_system.pk, other.pk])
        self.assertEqual(caught.exception.__cause__.diag.constraint_name, 'trg_systems_parent_booked')

    def test_the_loop_is_the_farms_again_after_its_last_tank_left(self):
        self.leave(*self.sealed_tanks[:2])
        # a tank joins it, and the outsider reads its name
        response = self.post(self.worker, 'farm:tank_edit', self.open_tank.pk, system=str(self.sealed_system.pk))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.stored(Tank, self.open_tank.pk, 'system_id'), (self.sealed_system.pk,))

    def test_the_form_and_the_database_free_it_at_the_sites_midnight(self):
        """Both hold the loop on the booking's last day on the site's clock, and both free it the day after. Kiritimati's day
        is ahead of UTC's from 10:00 UTC, Pago Pago's behind it until 11:00: at every hour at least one of them has another
        day than UTC, also when the one in the last hour before its midnight is left out, so that none falls in the test."""
        def now_on(zone):
            return database_now().astimezone(ZoneInfo(zone))
        for zone in [zone for zone in ('Pacific/Kiritimati', 'Pacific/Pago_Pago') if now_on(zone).hour < 23]:
            with self.subTest(zone=zone), transaction.atomic():
                Site.objects.filter(pk=self.site.pk).update(timezone=zone)
                today = now_on(zone).date()
                self.leave(*self.sealed_tanks[:2], last=today)
                response = self.post(self.member, 'farm:tank_edit', self.open_tank.pk, system=str(self.sealed_system.pk))
                self.assertIn('is booked to an experiment until', self.said(response, 'system')[0])
                move = Tank.objects.filter(pk=self.open_tank.pk)
                with self.assertRaises(IntegrityError), transaction.atomic():
                    move.update(system=self.sealed_system)
                self.leave(*self.sealed_tanks[:2], last=today - timedelta(days=1))
                response = self.post(self.member, 'farm:tank_edit', self.open_tank.pk, system=str(self.sealed_system.pk))
                self.assertEqual(response.status_code, 302)
                self.assertEqual(self.stored(Tank, self.open_tank.pk, 'system_id'), (self.sealed_system.pk,))
                transaction.set_rollback(True)
