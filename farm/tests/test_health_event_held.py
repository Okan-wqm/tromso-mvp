"""A health event and the records that name it (28.12.2026): it is not closed on a day that has not come (HLT-6), an edit
does not move it after a treatment, a mortality or a cull that names it, nor away from their unit (HLT-7), and an event
being voided at that very moment is not named (HLT-V4)."""
import threading
from unittest import mock

from django.core.exceptions import ValidationError
from django.db import connections
from django.test import TransactionTestCase
from django.urls import reverse

from ..health import services as health_services
from ..models import HealthEvent, Tank
from ..stock import services as stock_services
from . import test_withdrawal_locks as locks
from .test_health import HealthTestCase, event_data


class EventEditTests(HealthTestCase):
    def event(self, days_ago=5, units=(), **fields):
        event = HealthEvent.objects.create(site=self.bergen, date=self.day(days_ago),
                                           **{'kind': 'mortality', **fields})
        event.units.set(units)
        return event

    def edit(self, event, **fields):
        event.refresh_from_db()
        data = {'units': [str(unit.pk) for unit in event.units.all()], 'date': event.date.isoformat(),
                'kind': event.kind, 'version': str(event.version), **fields}
        return self.client.post(reverse('farm:healthevent_edit', args=[event.pk]), event_data(self.bergen, **data))

    def errors(self, answer):
        return {name: [str(each) for each in said] for name, said in answer.context['form'].errors.items()}

    def test_an_event_is_not_closed_on_a_day_that_has_not_come(self):
        event = self.event()
        self.assertEqual(list(self.errors(self.edit(event, closed_on=self.day(-1).isoformat()))), ['closed_on'])
        event.refresh_from_db()
        self.assertIsNone(event.closed_on)
        self.assertEqual(self.edit(event, closed_on=self.today.isoformat()).status_code, 302)
        event.refresh_from_db()
        self.assertEqual(event.closed_on, self.today)

    def test_an_event_is_not_dated_after_a_treatment_that_names_it(self):
        event = self.event(5)
        self.treat(self.medicine(days=1), 4, 3, health_event=event)
        answer = self.edit(event, date=self.day(2).isoformat())
        self.assertEqual((answer.status_code, self.errors(answer)), (422, {'date': [
            f'A record of {self.day(4):%d.%m.%Y} names this event, so the event is not dated after it: void that record '
            'first, or keep the date.']}))
        event.refresh_from_db()
        self.assertEqual(event.date, self.day(5))
        self.assertEqual(self.edit(event, date=self.day(4).isoformat()).status_code, 302)       # its first day: allowed

    def test_an_event_keeps_the_day_and_the_unit_of_a_mortality_that_names_it(self):
        event = self.event(5, [self.t1])
        operation = self.mortality(self.batch, 10, days_ago=3, health_event=event)
        self.assertEqual(list(self.errors(self.edit(event, date=self.day(2).isoformat()))), ['date'])
        self.assertEqual(self.errors(self.edit(event, units=[str(self.t2.pk)])), {'units': [
            'A mortality or a cull of T-01 names this event: keep T-01 ticked, or void that record first.']})
        self.assertEqual(list(event.units.all()), [self.t1])
        self.assertEqual(self.edit(event, units=[str(self.t1.pk), str(self.t2.pk)]).status_code, 302)
        self.assertEqual(self.edit(event, units=[]).status_code, 302)                           # the whole site covers it
        stock_services.void(self.user, operation, 'the wrong day')
        self.assertEqual(self.edit(event, units=[str(self.t2.pk)], date=self.day(2).isoformat()).status_code, 302)

    def test_an_edit_that_leaves_the_day_and_the_units_asks_nothing_of_older_records(self):
        event = self.event(5, [self.t1])
        self.mortality(self.batch, 10, days_ago=3, health_event=event)
        HealthEvent.objects.filter(pk=event.pk).update(date=self.day(2))        # as an edit before HLT-7 left it
        self.assertEqual(self.edit(event, findings='Pale gills').status_code, 302)


class NamedWhileVoidedTests(TransactionTestCase):
    """The void of an event and a record that names it at the same moment, two real transactions: one after the other. The
    farm of the withdrawal's own lock tests, and its reading of who waits."""
    serialized_rollback = True      # the rows migrations write come back for later tests

    day, blocked, went_on = locks.TakeTurnsTests.day, locks.TakeTurnsTests.blocked, locks.TakeTurnsTests.went_on

    def setUp(self):
        locks.TakeTurnsTests.setUp(self)
        self.event = HealthEvent.objects.create(site=Tank.objects.get(pk=self.t2.pk).production_department.site,
                                                date=self.day(5), kind='mortality')

    def void_first(self, second):
        """The void stops with its lock taken; `second` starts and must wait; then the void commits."""
        reached, go, done, voided = threading.Event(), threading.Event(), {}, health_services.voided

        def paused(*args, **kwargs):
            reached.set()
            go.wait(30)
            return voided(*args, **kwargs)

        def run(name, job):
            try:
                done[name] = job()
            except Exception as error:      # noqa: BLE001 - the outcome is what the test is about
                done[name] = error
            finally:
                connections.close_all()

        with mock.patch.object(health_services, 'voided', paused):
            one = threading.Thread(target=run, args=('void', lambda: health_services.void_event(
                self.user, self.event, 'the wrong site')))
            two = threading.Thread(target=run, args=('second', second))
            one.start()
            self.assertTrue(reached.wait(30), 'the void never came to its write')
            two.start()
            waited = self.blocked(two)
            go.set()
            one.join(60)
            two.join(60)
        self.event.refresh_from_db(from_queryset=HealthEvent.all_objects)
        self.assertTrue(self.event.is_deleted)
        self.assertTrue(waited)
        self.assertIsInstance(done['second'], ValidationError)
        self.assertEqual(list(done['second'].message_dict), ['health_event'])

    def test_a_mortality_waits_for_the_void_and_is_refused(self):
        self.void_first(lambda: stock_services.record_mortality(
            self.user, unit=self.t2, batch=self.b, day=self.today, count=5, cause='disease', health_event=self.event))

    def test_a_treatment_waits_for_the_void_and_is_refused(self):
        self.void_first(lambda: health_services.record_treatment(
            self.user, units=[self.t2], method='thermal', reason='sea_lice', start_date=self.today, end_date=self.today,
            health_event=self.event))
