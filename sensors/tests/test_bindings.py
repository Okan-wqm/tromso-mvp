"""Where a channel's values belong: a binding to a sampling point, a system or a piece of equipment over a time range
(owner rule A1: a water channel to a point or to a system, a process channel to a piece of equipment or a system). The
database holds every rule: one target, an end after the start, no two bindings of one channel overlapping (an exclusion
constraint), one primary and one backup per target and quantity at a time and the right kind of target (a constraint
trigger, serialized per target so two concurrent saves cannot both pass). History is never edited: `move` closes the
open binding and opens the next in one transaction with one log entry. The water read sees a bound channel's value with
its origin, skips a channel in maintenance, hides the bindings of a deleted point and shows them again when it is
restored; a moved sensor's history stays with the unit it was in."""
import random
import threading
import uuid
from datetime import timedelta
from unittest import mock

import psycopg
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.test import TransactionTestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.models import AuditLog
from core.softdelete import execute, plan_delete, restore
from farm.models import ProductionDepartment, Site, System
from farm.tests.helpers import point_of, role
from farm.tests.test_stock import make_unit
from farm.water import read, sources

from sensors import bindings
from sensors.models import Binding, Channel, ChannelState
from sensors.provider import _bindings, _scale, _target
from sensors.quality import BAD_MASK

from . import SensorsCase, make_channel, make_connection, make_device, make_format

BINDER = ('view_binding', 'add_binding', 'change_binding', 'delete_binding', 'view_channel', 'view_samplingpoint',
          'view_system', 'view_equipment')


def value_at_as_main_asked_it(targets, code, moment):
    """`SensorSource.value_at` as main (56b7ea0) wrote it, verbatim: the bindings, then ONE query of the hypertable for
    each of them, at the one moment. The oracle of the tests of `values_at` (which asks for several moments in a few
    queries): nothing of it is shared but the bindings' own query and the value's fields."""
    newest = {}
    found_bindings = _bindings(targets).filter(channel__quantity=code, valid_from__lte=moment)
    with connection.cursor() as cursor:
        for binding in found_bindings:
            cursor.execute(
                f'SELECT ts, value FROM sensors_reading WHERE channel_no = %s AND ts >= %s AND ts <= %s '
                f'AND (%s::timestamptz IS NULL OR ts < %s) AND (quality & {BAD_MASK}) = 0 ORDER BY ts DESC LIMIT 1',
                [binding.channel.channel_no, binding.valid_from, moment, binding.valid_to, binding.valid_to])
            row = cursor.fetchone()
            key = (_target(binding), binding.channel.channel_no)
            if row is not None and (key not in newest or row[0] > newest[key].at):
                newest[key] = sources.SensorValue(code=code, value=row[1], at=row[0],
                                                  fresh_for=binding.channel.fresh_s, role=binding.role,
                                                  channel_no=binding.channel.channel_no, **_scale(binding.channel))
    found = {}
    for (target, _channel_no), value in newest.items():
        found.setdefault(target, []).append(value)
    return found


class BindingCase(SensorsCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.ras = System.objects.create(name='RAS 1', code='R1', site=cls.site, production_department=cls.hall)
        cls.t1 = make_unit('T-01', cls.hall, system=cls.ras)
        cls.t2 = make_unit('T-02', cls.hall, system=cls.ras)
        cls.mid1, cls.mid2, cls.loop = point_of(cls.t1), point_of(cls.t2), point_of(cls.ras)
        cls.ph = make_channel(cls.device, 'ph')
        cls.flow = make_channel(cls.device, 'flow_m3_h')
        cls.start = timezone.now().replace(microsecond=0) - timedelta(days=10)

    def bind(self, channel, start=None, end=None, role='primary', **target):
        return Binding.objects.create(channel=channel, role=role, valid_from=start or self.start, valid_to=end, **target)

    def state(self, channel, value, seconds=10):
        at = timezone.now() - timedelta(seconds=seconds)
        ChannelState.objects.update_or_create(channel_no=channel.channel_no, defaults={
            'last_value': value, 'last_value_ts': at, 'last_good_at': at, 'last_seen_at': at})


class RuleTests(BindingCase):
    def test_exactly_one_target(self):
        self.refused('chk_sensors_binding_one_target', lambda: self.bind(self.ph))
        self.refused('chk_sensors_binding_one_target', lambda: self.bind(self.ph, point=self.mid1, system=self.ras))

    def test_the_end_comes_after_the_start(self):
        self.refused('chk_sensors_binding_period', lambda: self.bind(self.ph, end=self.start, point=self.mid1))

    def test_a_channel_is_bound_once_at_a_time(self):
        self.bind(self.ph, end=self.start + timedelta(days=2), point=self.mid1)
        self.refused('ex_sensors_binding_channel_period',
                     lambda: self.bind(self.ph, start=self.start + timedelta(days=1), point=self.mid2))
        self.bind(self.ph, start=self.start + timedelta(days=2), point=self.mid2)        # touching ends: allowed

    def test_a_deleted_binding_does_not_count(self):
        first = self.bind(self.ph, point=self.mid1)
        first.soft_delete(self.user)
        self.bind(self.ph, point=self.mid2)

    def test_one_primary_per_target_and_quantity_at_a_time(self):
        other = make_channel(self.device, 'ph', code='PH-2')
        self.bind(self.ph, point=self.mid1)
        with self.assertRaisesMessage(IntegrityError, 'already has a primary ph channel'), transaction.atomic():
            self.bind(other, point=self.mid1)
        self.bind(other, point=self.mid1, role='backup')
        third = make_channel(self.device, 'ph', code='PH-3')
        with self.assertRaisesMessage(IntegrityError, 'already has a backup ph channel'), transaction.atomic():
            self.bind(third, point=self.mid1, role='backup')
        self.bind(third, point=self.mid2)                                     # another point: allowed

    def test_water_goes_to_a_point_or_a_system_and_process_values_to_equipment_or_a_system(self):
        from farm.models import Equipment, EquipmentType
        pump = Equipment.objects.create(name='Pump', code='P1', production_department=self.hall,
                                        equipment_type=EquipmentType.objects.order_by('code').first())
        water, process = 'A water value is bound to a sampling point or a system', \
            'A process value is bound to a piece of equipment or a system'
        with self.assertRaisesMessage(IntegrityError, water), transaction.atomic():
            self.bind(self.ph, equipment=pump)
        with self.assertRaisesMessage(IntegrityError, process), transaction.atomic():
            self.bind(self.flow, point=self.mid1)
        self.bind(self.ph, system=self.ras)
        self.bind(self.flow, equipment=pump, start=self.start)


class MoveTests(BindingCase):
    def test_moving_closes_the_open_binding_and_opens_the_next_with_one_log_entry(self):
        first = bindings.move(self.user, self.ph, point=self.mid1, at=self.start)
        moved_at = self.start + timedelta(days=3)
        second = bindings.move(self.user, self.ph, point=self.mid2, at=moved_at)
        first.refresh_from_db()
        self.assertEqual((first.valid_to, second.valid_from, second.valid_to), (moved_at, moved_at, None))
        self.assertEqual(AuditLog.objects.filter(entity_id=str(self.ph.pk), action='update').count(), 2)
        self.assertEqual(first.version, 2)

    def test_a_move_before_the_open_binding_started_is_refused(self):
        bindings.move(self.user, self.ph, point=self.mid1, at=self.start)
        with self.assertRaises(ValidationError):
            bindings.move(self.user, self.ph, point=self.mid2, at=self.start - timedelta(hours=1))

    def test_a_move_in_the_future_is_refused(self):
        with self.assertRaises(ValidationError):
            bindings.move(self.user, self.ph, point=self.mid1, at=timezone.now() + timedelta(hours=1))

    def test_unbinding_closes_the_open_binding(self):
        first = bindings.move(self.user, self.ph, point=self.mid1, at=self.start)
        bindings.unbind(self.user, self.ph, at=self.start + timedelta(days=1))
        first.refresh_from_db()
        self.assertEqual(first.valid_to, self.start + timedelta(days=1))


class WaterReadTests(BindingCase):
    def test_a_bound_fresh_channel_is_the_points_value_with_its_origin(self):
        bindings.move(self.user, self.ph, point=self.mid1, at=self.start)
        self.state(self.ph, 7.333)
        reading = read.latest([self.mid1])[self.mid1.pk].get('ph')
        self.assertEqual((str(reading.value), reading.sample.origin, reading.sample.channel_no),
                         ('7.33', read.Origin.SENSOR, self.ph.channel_no))
        self.assertEqual(reading.sample.fresh_for, self.ph.fresh_s)

    def test_the_systems_channel_is_the_units_and_its_loops(self):
        temperature = make_channel(self.device, 'temperature_c', code='TEMP-SYSTEM')
        bindings.move(self.user, temperature, system=self.ras, at=self.start)
        self.state(temperature, 9.46)
        water = read.latest([self.mid1, self.loop])
        self.assertEqual(water[self.mid1.pk].get('temperature_c').sample.origin, read.Origin.SYSTEM_SENSOR)
        self.assertEqual(str(water[self.loop.pk].get('temperature_c').value), '9.5')

    def test_a_channel_in_maintenance_or_retired_is_skipped(self):
        bindings.move(self.user, self.ph, point=self.mid1, at=self.start)
        self.state(self.ph, 7.3)
        for state in ('maintenance', 'retired'):
            Channel.objects.filter(pk=self.ph.pk).update(state=state)
            self.assertIsNone(read.latest([self.mid1])[self.mid1.pk].get('ph'), state)

    def test_an_ended_binding_or_a_deleted_channel_gives_no_value(self):
        binding = bindings.move(self.user, self.ph, point=self.mid1, at=self.start)
        self.state(self.ph, 7.3)
        bindings.unbind(self.user, self.ph, at=timezone.now() - timedelta(minutes=1))
        self.assertIsNone(read.latest([self.mid1])[self.mid1.pk].get('ph'))
        Binding.objects.filter(pk=binding.pk).update(valid_to=None)
        self.ph.soft_delete(self.user)
        self.assertIsNone(read.latest([self.mid1])[self.mid1.pk].get('ph'))

    def test_a_deleted_points_bindings_are_hidden_and_return_with_it(self):
        bindings.move(self.user, self.ph, point=self.mid1, at=self.start)
        self.state(self.ph, 7.3)
        self.t1.soft_delete(self.user)
        self.assertEqual(Binding.objects.visible().count(), 0)
        restore(type(self.t1).all_objects.get(pk=self.t1.pk), self.user)
        self.assertEqual(Binding.objects.visible().count(), 1)
        self.assertIsNotNone(read.latest([self.mid1])[self.mid1.pk].get('ph'))

    def refused_restore(self, channel):
        """What the admin's Restore answers about a channel it does not bring back."""
        self.client.force_login(get_user_model().objects.create_superuser(f'admin-{uuid.uuid4().hex[:8]}'))
        page = self.client.post(reverse('admin:sensors_channel_changelist'), {
            'action': 'restore', '_selected_action': [str(channel.pk)]}, follow=True)
        self.assertEqual(page.status_code, 200)
        self.assertTrue(Channel.all_objects.get(pk=channel.pk).is_deleted)
        return ' '.join(str(message) for message in page.context['messages'])

    def test_restoring_a_channel_whose_place_is_taken_is_refused_in_words(self):
        """MON-12: another probe was put where the deleted one stood. The database refuses a second one there; the person is
        told which one stands there, never a server error, and nothing comes back."""
        bindings.move(self.user, self.ph, point=self.mid1, at=self.start)
        execute(plan_delete(self.ph), self.user)                     # with its binding, as its page deletes it
        other = make_channel(make_device(self.connection, self.format, self.site, 'SP-02'), 'ph')
        bindings.move(self.user, other, point=self.mid1, at=self.start)
        said = self.refused_restore(self.ph)
        self.assertIn('was not restored: Channel binding “PROBE-1 › PH: T-01 › Middle”: T-01 › Middle already has a primary pH', said)
        self.assertIn(str(other), said)
        with mock.patch.object(Binding, 'restore_refusals', return_value=[]):      # one the words did not see
            self.assertIn('”: This target already has a primary ph channel', self.refused_restore(self.ph))
        bindings.unbind(self.user, other, at=self.start + timedelta(hours=1))
        self.assertIn('was not restored', self.refused_restore(self.ph))           # an hour of it is still the other's
        Binding.objects.filter(channel=other).update(is_deleted=True)
        restore(Channel.all_objects.get(pk=self.ph.pk), self.user)
        self.assertEqual(Binding.objects.visible().get(channel=self.ph).point, self.mid1)

    def test_restoring_a_channel_whose_device_went_to_another_site_is_refused_in_words(self):
        bindings.move(self.user, self.ph, point=self.mid1, at=self.start)
        execute(plan_delete(self.ph), self.user)
        elsewhere = Site.objects.create(name='Askøy', code='AS', timezone='UTC')
        type(self.device).objects.filter(pk=self.device.pk).update(site=elsewhere)
        said = self.refused_restore(self.ph)
        self.assertIn('was not restored', said)
        self.assertIn('a channel goes to another site with its whole device (Move device).', said)

    def test_a_moved_sensors_history_stays_with_the_unit_it_was_in(self):
        moved_at = timezone.now() - timedelta(days=2)
        bindings.move(self.user, self.ph, point=self.mid1, at=self.start)
        bindings.move(self.user, self.ph, point=self.mid2, at=moved_at)
        with connection.cursor() as cursor:
            cursor.execute('INSERT INTO sensors_reading (channel_no, ts, value) VALUES (%s, %s, 7.1), (%s, %s, 7.6)',
                           [self.ph.channel_no, moved_at - timedelta(hours=1), self.ph.channel_no,
                            moved_at + timedelta(hours=1)])
        before = moved_at - timedelta(minutes=30)
        after = moved_at + timedelta(hours=2)
        answer = sources.value_at([(sources.POINT, self.mid1.pk), (sources.POINT, self.mid2.pk)], 'ph', before)
        self.assertEqual([value.value for value in answer.values.get((sources.POINT, self.mid1.pk), [])], [7.1])
        self.assertEqual(answer.values.get((sources.POINT, self.mid2.pk), []), [])
        answer = sources.value_at([(sources.POINT, self.mid1.pk), (sources.POINT, self.mid2.pk)], 'ph', after)
        self.assertEqual([value.value for value in answer.values.get((sources.POINT, self.mid2.pk), [])], [7.6])
        self.assertEqual([value.value for value in answer.values.get((sources.POINT, self.mid1.pk), [])], [7.1])

    def test_a_bad_reading_is_never_the_value_at_a_moment(self):
        bindings.move(self.user, self.ph, point=self.mid1, at=self.start)
        moment = timezone.now() - timedelta(hours=1)
        with connection.cursor() as cursor:
            cursor.execute('INSERT INTO sensors_reading (channel_no, ts, value, quality) VALUES (%s, %s, 7.1, 0), '
                           '(%s, %s, 3.0, 16)', [self.ph.channel_no, moment - timedelta(minutes=5),
                                                 self.ph.channel_no, moment - timedelta(minutes=1)])
        answer = sources.value_at([(sources.POINT, self.mid1.pk)], 'ph', moment)
        self.assertEqual([value.value for value in answer.values[(sources.POINT, self.mid1.pk)]], [7.1])

    def test_the_values_at_several_moments_are_the_value_at_each_in_three_queries_at_most(self):
        """`values_at` (one ask for the moments a ration walk will look up) says at each moment what `value_at` says
        there: before a sensor came, while it was bound, after it moved on, a bad reading never; and its queries do not
        grow with the moments or the bindings."""
        from sensors.provider import PROVIDER
        moved_at = timezone.now().replace(microsecond=0) - timedelta(days=2)
        other = make_channel(self.device, 'ph', code='PH-2')
        bindings.move(self.user, self.ph, point=self.mid1, at=self.start)
        bindings.move(self.user, self.ph, point=self.mid2, at=moved_at)
        self.bind(other, start=self.start + timedelta(days=1), point=self.mid1, role='backup')
        with connection.cursor() as cursor:
            cursor.execute(
                'INSERT INTO sensors_reading (channel_no, ts, value, quality) VALUES (%s, %s, 7.0, 0), (%s, %s, 7.1, 0), '
                '(%s, %s, 3.0, 16), (%s, %s, 7.6, 0), (%s, %s, 6.9, 0)',
                [self.ph.channel_no, self.start + timedelta(hours=1), self.ph.channel_no, moved_at - timedelta(hours=1),
                 self.ph.channel_no, moved_at - timedelta(minutes=5), self.ph.channel_no, moved_at + timedelta(hours=1),
                 other.channel_no, self.start + timedelta(days=1, hours=2)])
        targets = [(sources.POINT, self.mid1.pk), (sources.POINT, self.mid2.pk)]
        moments = [self.start - timedelta(hours=1), self.start + timedelta(hours=2),
                   self.start + timedelta(days=1, hours=3), moved_at - timedelta(minutes=1),
                   moved_at + timedelta(hours=2), moved_at + timedelta(hours=2)]
        each = [value_at_as_main_asked_it(targets, 'ph', moment) for moment in moments]     # main's own, not our reading
        with CaptureQueriesContext(connection) as queries:
            together = PROVIDER.values_at(targets, 'ph', moments)
        self.assertLessEqual(len(queries), 3)         # the bindings, then the look-ups (sensors.read.newest: two at most)
        self.assertEqual(together, each)
        self.assertEqual([PROVIDER.value_at(targets, 'ph', moment) for moment in moments], each)
        self.assertEqual(each[0], {})
        self.assertEqual([value.value for value in each[1][(sources.POINT, self.mid1.pk)]], [7.0])
        self.assertEqual(sorted(value.value for value in each[2][(sources.POINT, self.mid1.pk)]), [6.9, 7.0])
        self.assertEqual(sorted(value.value for value in each[3][(sources.POINT, self.mid1.pk)]), [6.9, 7.1])
        self.assertNotIn((sources.POINT, self.mid2.pk), each[3])
        self.assertEqual([value.value for value in each[4][(sources.POINT, self.mid2.pk)]], [7.6])
        self.assertEqual([answer.values for answer in sources.values_at(targets, 'ph', moments)], each)
        self.assertEqual(PROVIDER.values_at(targets, 'ph', []), [])

    def test_values_at_is_what_main_asked_binding_by_binding_at_every_edge_of_every_binding_and_reading(self):
        """The bounds of a binding, against main's own `value_at` (the same statement per binding, copied above, nothing
        of `values_at` in it): a reading is the place's from the binding's first moment on (inclusive) up to, never
        including, its last; at, a microsecond before and a microsecond after each such edge, with bad readings and late
        ones beside them, a moved sensor, a backup channel, a channel on a system, a deleted binding, duplicate moments,
        and a seeded cloud of readings; every answer, its order and each value's fields equal."""
        from sensors.provider import PROVIDER
        micro, t0 = timedelta(microseconds=1), self.start
        moved = t0 + timedelta(days=3, hours=5, minutes=7, seconds=11)
        ph2, ph3, ph4 = (make_channel(self.device, 'ph', code=code) for code in ('PH-2', 'PH-3', 'PH-4'))
        bindings.move(self.user, self.ph, point=self.mid1, at=t0)
        bindings.move(self.user, self.ph, point=self.mid2, at=moved)
        bindings.move(self.user, self.ph, point=self.mid1, at=moved + timedelta(days=3))
        self.bind(ph2, start=t0 + timedelta(hours=7), end=t0 + timedelta(days=4), point=self.mid1, role='backup')
        self.bind(ph2, start=t0 + timedelta(days=4), system=self.ras, role='backup')
        self.bind(ph3, start=t0 + timedelta(days=1, minutes=1), system=self.ras)
        self.bind(ph4, start=t0, point=self.mid2, role='backup').soft_delete(self.user)
        # A sensor that came to the place AFTER its last reading (a probe bound there, not yet heard): what it said
        # before it came is another place's and gives this one nothing, whatever a later moment asks.
        late = make_channel(self.device, 'ph', code='PH-5')
        came = t0 + timedelta(days=5, hours=3)
        self.bind(late, start=came, point=self.mid1, role='backup')
        readings, edges, cloud = {}, {came}, []

        def put(channel, ts, quality=0):
            readings.setdefault((channel.channel_no, ts), (round(5 + len(readings) / 1000, 3), quality))

        for binding in Binding.all_objects.all():
            if binding.channel == late:
                continue
            for edge in (binding.valid_from, binding.valid_to):
                if edge is None:
                    continue
                edges.add(edge)
                for shift, quality in ((-3, 8), (-2, 16), (-1, 0), (0, 0), (1, 0), (2, 16), (3, 8)):
                    put(binding.channel, edge + shift * micro, quality)
        for ts, quality in ((came - timedelta(hours=1), 0), (came - micro, 0), (came - 2 * micro, 16),
                            (came + timedelta(days=2), 0)):                    # all before it came, one long after
            put(late, ts, quality)
        at_the_edges = {ts for _channel_no, ts in readings}
        rng = random.Random(20261122)
        for channel in (self.ph, ph2, ph3, ph4):
            for _n in range(60):
                cloud.append(t0 - timedelta(days=1) + timedelta(microseconds=rng.randrange(0, 12 * 86400 * 10 ** 6)))
                put(channel, cloud[-1], rng.choice([0, 0, 0, 1, 8, 16, 32, 64, 128]))
        with connection.cursor() as cursor:
            cursor.executemany('INSERT INTO sensors_reading (channel_no, ts, value, quality) VALUES (%s, %s, %s, %s)',
                               [(channel_no, ts, value, quality) for (channel_no, ts), (value, quality)
                                in readings.items()])
        moments = sorted({*(edge + shift * micro for edge in edges for shift in (-1, 0, 1)), *at_the_edges,
                          *rng.sample(cloud, 60), t0 - timedelta(hours=1), timezone.now(),
                          came + timedelta(minutes=30), came + timedelta(days=1)})
        moments += [moments[7], moments[7], moments[-3]]                                    # duplicates, out of order
        targets_sets = [[(sources.POINT, self.mid1.pk), (sources.POINT, self.mid2.pk), (sources.SYSTEM, self.ras.pk)],
                        [(sources.SYSTEM, self.ras.pk), (sources.POINT, self.mid2.pk)], [(sources.POINT, self.mid1.pk)]]
        answered = 0
        for targets in targets_sets:
            each = [value_at_as_main_asked_it(targets, 'ph', moment) for moment in moments]
            with CaptureQueriesContext(connection) as queries:
                together = PROVIDER.values_at(targets, 'ph', moments)
            self.assertLessEqual(len(queries), 3)
            self.assertEqual(len(together), len(moments))
            for moment, was, now in zip(moments, each, together):
                self.assertEqual(now, was, (targets, moment))
                self.assertEqual(list(now), list(was))                                         # the targets' order
                self.assertEqual([[value.channel_no for value in values] for values in now.values()],
                                 [[value.channel_no for value in values] for values in was.values()])
                answered += bool(was)
        self.assertGreater(answered, 150)                          # most moments have a value: the edges decide which
        # Two edges said out loud: the sensor that came after its last reading gives the place nothing until it is heard
        # there ...
        [soon, later] = PROVIDER.values_at([(sources.POINT, self.mid1.pk)], 'ph',
                                           [came + timedelta(minutes=30), came + timedelta(days=3)])
        self.assertEqual([each.channel_no for each in soon.get((sources.POINT, self.mid1.pk), [])
                          if each.channel_no == late.channel_no], [])
        self.assertEqual([each.value for each in later[(sources.POINT, self.mid1.pk)]
                          if each.channel_no == late.channel_no], [readings[(late.channel_no, came + timedelta(days=2))][0]])
        # ... and the reading AT the moment a sensor moved on the reading AT the moment the sensor moved is the new place's, never the old one's.
        at_edge = PROVIDER.values_at([(sources.POINT, self.mid1.pk), (sources.POINT, self.mid2.pk)], 'ph',
                                     [moved - micro, moved])

        def value(answer, point):
            return [each.value for each in answer.get((sources.POINT, point.pk), [])
                    if each.channel_no == self.ph.channel_no]
        before, at = readings[(self.ph.channel_no, moved - micro)][0], readings[(self.ph.channel_no, moved)][0]
        self.assertEqual([value(at_edge[0], self.mid1), value(at_edge[0], self.mid2)], [[before], []])
        self.assertEqual([value(at_edge[1], self.mid1), value(at_edge[1], self.mid2)], [[before], [at]])


class PageTests(BindingCase):
    def setUp(self):
        self.binder = get_user_model().objects.create_user('binder', 'binder@example.com', 'x')
        self.binder.groups.add(role('Binder', *BINDER))
        self.client.force_login(self.binder)

    def test_the_move_dialog_binds_and_the_list_shows_the_history(self):
        url = reverse('sensors:binding_create')
        response = self.client.post(url, {'channel': self.ph.pk, 'target': f'point:{self.mid1.pk}', 'role': 'primary',
                                           'valid_from': self.start.strftime('%Y-%m-%dT%H:%M'), 'note': 'probe in'})
        self.assertIn(response.status_code, (204, 302), response.context and response.context['form'].errors)
        binding = Binding.objects.get()
        self.assertEqual((binding.point, binding.role, binding.note, binding.created_by),
                         (self.mid1, 'primary', 'probe in', self.binder))
        listing = self.client.get(reverse('sensors:binding_list'))
        self.assertContains(listing, 'T-01 › Middle')
        response = self.client.post(url, {'channel': self.ph.pk, 'target': f'system:{self.ras.pk}', 'role': 'primary',
                                          'valid_from': (self.start + timedelta(days=1)).strftime('%Y-%m-%dT%H:%M')})
        self.assertIn(response.status_code, (204, 302))
        self.assertEqual(Binding.objects.count(), 2)
        binding.refresh_from_db()
        self.assertIsNotNone(binding.valid_to)

    def test_the_move_dialog_sent_twice_binds_once(self):
        # Cross review F7b: the dialog carried the form's key and ignored it.
        data = {'channel': self.ph.pk, 'target': f'point:{self.mid1.pk}', 'role': 'primary',
                'valid_from': self.start.strftime('%Y-%m-%dT%H:%M'), 'note': '', 'entry_key': str(uuid.uuid4())}
        first = self.client.post(reverse('sensors:binding_create'), data)
        second = self.client.post(reverse('sensors:binding_create'), data)
        self.assertEqual(Binding.objects.count(), 1)
        self.assertEqual((second.status_code, second['Location']), (first.status_code, first['Location']))

    def test_the_form_offers_only_targets_the_channels_kind_allows(self):
        response = self.client.post(reverse('sensors:binding_create'), {
            'channel': self.flow.pk, 'target': f'point:{self.mid1.pk}', 'role': 'primary',
            'valid_from': self.start.strftime('%Y-%m-%dT%H:%M')})
        self.assertContains(response, 'A process value is bound to a piece of equipment or a system')

    def test_an_edit_changes_only_the_end_and_the_note(self):
        binding = bindings.move(self.user, self.ph, point=self.mid1, at=self.start)
        form = self.client.get(reverse('sensors:binding_edit', args=[binding.pk])).context['form']
        self.assertEqual(set(form.fields) - {'version'}, {'valid_to', 'note'})

    def test_without_the_right_no_binding(self):
        reader = get_user_model().objects.create_user('reader', 'reader@example.com', 'x')
        reader.groups.add(role('Reader', 'view_binding'))
        self.client.force_login(reader)
        self.assertEqual(self.client.get(reverse('sensors:binding_create')).status_code, 403)


class ConcurrencyTests(TransactionTestCase):
    """Two people binding a primary pH channel to the same point at the same moment: the trigger takes a lock per target
    and quantity before it looks, so the second waits and is refused."""
    serialized_rollback = True

    def test_two_concurrent_primaries_on_one_point_one_is_refused(self):
        site = Site.objects.create(name='Bergen', code='BG')
        hall = ProductionDepartment.objects.create(site=site, name='Hall', code='H')
        point = point_of(make_unit('T-09', hall))
        device = make_device(make_connection(), make_format(), site)
        first, second = make_channel(device, 'ph', code='PH-A'), make_channel(device, 'ph', code='PH-B')
        params = connection.get_connection_params()
        dsn = {key: params[key] for key in ('dbname', 'user', 'password', 'host', 'port') if key in params}
        results, barrier = [], threading.Barrier(2)

        def insert(channel):
            with psycopg.connect(**dsn) as conn:
                try:
                    with conn.transaction():
                        barrier.wait()
                        conn.execute(
                            'INSERT INTO sensors_binding (id, created_at, updated_at, version, is_deleted, channel_id, '
                            'point_id, role, valid_from, note) VALUES (gen_random_uuid(), now(), now(), 1, false, %s, %s, '
                            "'primary', now() - interval '1 day', '')", [channel.pk, point.pk])
                    results.append('ok')
                except psycopg.Error as error:
                    results.append(type(error).__name__)

        threads = [threading.Thread(target=insert, args=(channel,)) for channel in (first, second)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(20)
        self.assertEqual(sorted(results), ['CheckViolation', 'ok'])
