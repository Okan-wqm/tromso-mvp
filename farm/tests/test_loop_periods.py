"""A unit's move to another system, a system's to another parent and a replaced sampling point change no day before them
(FAC-1, FAC-V1, FAC-V2; farm/loops.py, migration 0081): the medicine withdrawals, the rations, the water and the growth of
the days gone by stay what they were. A move said for an earlier moment, and one entered wrongly, change them, and ask."""
from datetime import datetime, time, timedelta
from decimal import Decimal as D
from io import StringIO

from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.urls import reverse
from django.utils import timezone

from core import sealing, softdelete
from core.models import AuditLog
from core.testing import delete_confirmed
from farm import loops, withdrawal_gate as gate
from farm.feeding import read as feeding_read, temperature
from farm.handling import check
from farm.models import (SamplingPoint, Species, System, SystemParentPeriod, Tank, UnitSystemPeriod, WaterMeasurement)
from farm.models.handling import KIND_OF_OPERATION
from farm.models.site import zone_of
from farm.stock import services as stock_services
from farm.water import read as water_read, services as water_services, sources
from farm.water.degree_days import Temperatures
from sensors import read as sensors_read

from .helpers import always_in, point_of, role
from .test_harvest_inside_withdrawal import HarvestInsideTestCase
from .test_protocols import ProtocolTestCase
from .test_stock import StockTestCase, make_unit
from .test_withdrawal_gate import edit_data


def stays(record):
    """[(its system's or parent's code or None, whether it began always, whether it goes on)], oldest first."""
    return [(System.all_objects.get(pk=stay.within).code if stay.within else None, stay.since is None, stay.until is None)
            for stay in loops.stays_of(type(record), [record.pk])[record.pk]]


def typed(moment, record):
    """A moment as the form takes it, on the clock of the record's site."""
    site = record.site if isinstance(record, System) else record.production_department.site
    return timezone.localtime(moment, zone_of(site)).strftime('%d.%m.%Y %H:%M')


class MovesTestCase(HarvestInsideTestCase):
    """T-01, without a sample of its own, in the loop RAS A; RAS B beside it."""

    def world(self, a, b, days=9):
        self.a = System.objects.create(name='RAS A', code='RA', site=self.bergen, production_department=self.hall)
        self.b = System.objects.create(name='RAS B', code='RB', site=self.bergen, production_department=self.hall)
        always_in(self.a, self.t1)
        with gate.opened('test fixture: the assumed temperature'):
            Species.objects.filter(pk=self.salmon.pk).update(withdrawal_temperature_c=D(10))
        for ago in range(days, 0, -1):
            for system, celsius in ((self.a, a), (self.b, b)):
                if celsius is not None:
                    self.temperature(system, ago, celsius)
        self.user.groups.add(role('Unit keeper', 'view_tank', 'change_tank', 'view_system', 'change_system'))
        self.url = reverse('farm:tank_edit', args=[self.t1.pk])

    def post(self, system, **said):
        data = edit_data(self.client.get(self.url).context['form'], system=str(system.pk) if system else '', **said)
        return data, self.client.post(self.url, data)

    def move(self, system, **said):
        """The move through the unit's page; the withdrawal change it asked about first, or None."""
        data, answer = self.post(system, **said)
        change = None
        if answer.status_code == 422 and answer.context.get('withdrawal_change'):
            change = answer.context['withdrawal_change']
            answer = self.client.post(self.url, {**data, 'withdrawal_ack': change.fingerprint})
        self.assertEqual(answer.status_code, 302, answer.context and answer.context['form'].errors)
        return change

    def unit(self):
        return Tank.objects.get(pk=self.t1.pk)

    def days_left(self):
        return [(held.until - self.today).days for held in self.held()]


class MoveNowTests(MovesTestCase):
    def test_a_move_from_a_cold_loop_to_a_warm_one_frees_no_fish(self):
        """A bath 8 days ago, 100 degree-days, 4 °C a day: 28 counted by yesterday. Read by the warm loop, the past days were
        112 and the fish free at once."""
        self.world('4', '16')
        self.treat(self.medicine(degree_days=100), 8, 8)
        [before] = self.held()
        self.assertEqual((before.accrual.counted, self.days_left()), (D(28), [18]))
        change = self.move(self.b)
        self.assertEqual(self.unit().system, self.b)
        [after] = self.held()
        self.assertEqual(after.accrual.counted, D(28))
        self.assertGreater(after.until, self.today)
        self.assertEqual([each.batch for each in change.released] if change else [], [])

    def test_a_move_from_a_warm_loop_to_a_cold_one_holds_no_day_gone_by(self):
        """80 degree-days at 16 °C were reached after 5 days and the fish harvested yesterday, rightly: read by the cold
        loop, yesterday was inside the withdrawal."""
        self.world('16', '4')
        self.treat(self.medicine(degree_days=80), 8, 8)
        self.assertEqual(self.held(day=self.day(1)), [])
        self.harvest(1)
        self.assertIsNone(self.move(self.b))
        self.assertEqual(self.held(day=self.day(1)), [])
        self.assertEqual(self.held(), [])

    def test_the_water_of_a_day_before_the_move_stays(self):
        self.world('4', '16')
        at = timezone.now() - timedelta(days=3)

        def then():
            [found] = water_read.latest([], at=at, units=[self.unit()]).values()
            return found.readings['temperature_c'].value
        self.assertEqual(then(), D(4))
        self.move(self.b)
        self.assertEqual(then(), D(4))
        self.assertEqual(water_read.unit_water([self.unit()], timezone.now())[self.t1.pk].readings['temperature_c'].value,
                         D(16))                                       # now it is the new loop's

    def test_the_day_of_a_move_counts_the_lower_of_the_two_loops(self):
        self.world('4', '16')
        for ago in (4, 3, 2):
            moment = timezone.now() - timedelta(days=ago)
            with self.subTest(ago=ago), transaction.atomic(), gate.opened('test: a move that day'):
                unit = self.unit()
                loops.move(unit, self.b.pk, zone_of(self.bergen), at=moment)
                Tank.all_objects.filter(pk=unit.pk).update(system=self.b)
                read = Temperatures([self.unit()], self.day(6), self.today, D(10))
                values = [read.of(self.t1.pk, self.day(day)).value for day in (ago + 1, ago, ago - 1)]
                self.assertEqual(values, [D(4), D(4), D(16)])
                transaction.set_rollback(True)

    def test_the_first_measurement_of_the_new_loop_says_nothing_of_the_unmeasured_days_before_the_move(self):
        """Seven days nobody measured, at the species' 10 °C, freed the fish. A gap's days count no more than the first
        day measured after it, which the cold loop's now would be: another water."""
        self.world(None, '4')
        self.treat(self.medicine(degree_days=60), 8, 8)
        with gate.opened('test fixture: the cold loop measured today'):
            WaterMeasurement.objects.create(point=point_of(self.b), measured_at=timezone.now(), source='manual',
                                            temperature_c=D(4), created_by=self.user)
        self.assertEqual((self.held(day=self.day(1)), self.held()), ([], []))
        self.assertIsNone(self.move(self.b))
        self.assertEqual((self.held(day=self.day(1)), self.held()), ([], []))

    def test_what_was_measured_before_a_move_still_caps_the_unmeasured_days_after_it(self):
        self.world('4', None)
        self.treat(self.medicine(degree_days=100), 8, 8)
        with gate.opened('test: a move four days ago'):
            unit = self.unit()
            loops.move(unit, self.b.pk, zone_of(self.bergen), at=timezone.now() - timedelta(days=4))
            Tank.all_objects.filter(pk=unit.pk).update(system=self.b)
        self.assertEqual(self.held()[0].accrual.counted, D(28))                 # 7 days at 4 °C, never at the 10 assumed

    def test_the_unmeasured_days_after_a_move_count_no_more_than_the_new_loop_last_measured(self):
        """Fish moved out of a warm loop into a cold one that was measured until the day before and never since: the water
        they left said nothing of how cold theirs is now, so the days counted the 10 °C assumed, more than twice what the
        program knew of the loop, and the fish were free too early."""
        self.world('16', None)
        for ago in (9, 8, 7, 6, 5):
            self.temperature(self.b, ago, '4')
        self.treat(self.medicine(degree_days=100), 8, 8)
        with gate.opened('test: a move four days ago'):
            unit = self.unit()
            loops.move(unit, self.b.pk, zone_of(self.bergen), at=timezone.now() - timedelta(days=4))
            Tank.all_objects.filter(pk=unit.pk).update(system=self.b)
        # days 7, 6 and 5 at 16 °C, then the day of the move and the three after it at 4 °C
        [held] = self.held()
        self.assertEqual((held.accrual.counted, held.accrual.days['capped']), (D(3 * 16 + 4 * 4), 4))

    def test_what_is_measured_in_a_loop_after_the_unit_left_it_says_nothing_of_its_days_there(self):
        """Three days in a loop nobody measured, then back: a cold sample taken there since would hold fish the past days
        had freed, and the guard of the sample does not ask about a unit that had left."""
        self.world('8', None)
        self.treat(self.medicine(degree_days=100), 8, 8)
        with gate.opened('test: into the other loop six days ago, back three days ago'):
            for system, ago in ((self.b, 6), (self.a, 3)):
                unit = self.unit()
                loops.move(unit, system.pk, zone_of(self.bergen), at=timezone.now() - timedelta(days=ago))
                Tank.all_objects.filter(pk=unit.pk).update(system=system)
        before = self.held()[0].accrual.counted
        self.temperature(self.b, 1, '1')
        self.assertEqual((before, self.held()[0].accrual.counted), (D(7 * 8), D(7 * 8)))

    def came_between(self, *moves):
        """30 degree-days from 10 days ago at the 10 °C assumed are over 6 days ago. The fish went to T-02 the day after, which
        was moved on the days of `moves` ([('a' or 'b', days ago)]), and RAS B is measured at 1 °C yesterday: (what held them
        4 days ago, read before that sample; read after it)."""
        self.world(None, None)
        self.treat(self.medicine(degree_days=30), 10, 10)
        asked = check.assess(KIND_OF_OPERATION['transfer'], self.t1, self.day(5), self.batch, operation='transfer')
        stock_services.record_transfer(self.user, source=self.t1, batch=self.batch, day=self.day(5), legs=[(self.t2, 2000)],
                                       reason='split', handling_ack=asked.fingerprint)
        with gate.opened('test: moves of days gone by'):
            for loop, ago in moves:
                unit, system = Tank.objects.get(pk=self.t2.pk), getattr(self, loop)
                loops.move(unit, system.pk, zone_of(self.bergen), at=timezone.now() - timedelta(days=ago))
                Tank.all_objects.filter(pk=unit.pk).update(system=system)
        before = self.held(self.t2, self.day(4))
        self.temperature(self.b, 1, '1')
        return before, self.held(self.t2, self.day(4))

    def test_fish_that_came_between_two_moves_of_their_unit_are_not_held_again_by_its_last_loop(self):
        """The unit's first move after the unmeasured days was before the fish came, so it ends nothing of theirs; the next one,
        with them in it, does. Only the first was looked at: the cold loop counted for the days before the move after all."""
        self.assertEqual(self.came_between(('a', 6), ('b', 3)), ([], []))

    def test_a_move_before_the_fish_came_ends_none_of_their_unmeasured_days(self):
        """Their water since is the one measured: what it says caps the days before, as in any unit they are moved to."""
        before, after = self.came_between(('b', 6))
        self.assertEqual((before, [held.accrual.counted for held in after]), ([], [D(9)]))

    def test_a_sample_of_the_old_loop_asks_about_the_fish_that_were_in_it_that_day(self):
        self.world('4', '16')
        self.treat(self.medicine(degree_days=33), 8, 8)
        self.move(self.b)
        old, new = ([(point_of(system), None)] for system in (self.a, self.b))
        self.assertIn(self.t1.pk, water_services.units_reached(old, self.day(4)))
        self.assertIn(self.t1.pk, water_services.units_reached(new, self.today))
        # one of the new loop before the unit came is not its water, but caps its unmeasured days there: asked about too
        self.assertIn(self.t1.pk, water_services.units_reached(new, self.day(4)))
        # and one of the old loop after it left is nothing to it
        Tank.objects.filter(pk=self.t2.pk).update(system=self.a)
        with sealing.system('test: a move eight days ago'), gate.opened('test: a move eight days ago'):
            UnitSystemPeriod.objects.filter(unit=self.t1, system=self.a).update(valid_to=timezone.now() - timedelta(days=8))
            UnitSystemPeriod.objects.filter(unit=self.t1, system=self.b).update(valid_from=timezone.now() - timedelta(days=8))
        self.assertEqual(water_services.units_reached(old, self.day(4)), {self.t2.pk})

    def test_a_system_fish_lived_in_is_not_deleted_after_their_unit_left_it(self):
        self.world('4', '16')
        self.move(self.b)
        self.assertIn('lived in units of this system', ' '.join(self.a.delete_blockers()))
        empty = System.objects.create(name='RAS E', code='RE', site=self.bergen, production_department=self.hall)
        other = make_unit('T-77', self.hall, system=empty)
        Tank.objects.filter(pk=other.pk).update(system=self.b)
        self.assertEqual(empty.delete_blockers(), [])                           # no fish were ever in its unit

    def test_nothing_measured_in_the_new_loop_says_so_and_never_the_old_loops_value(self):
        self.world('4', None)
        self.move(self.b)
        found = temperature.temperature_for([self.unit()], timezone.now())[self.t1.pk]
        self.assertIsNone(found and found.value_c)
        self.assertNotIn('temperature_c', water_read.unit_water([self.unit()], timezone.now())[self.t1.pk].readings)

    def test_the_chart_of_a_unit_draws_each_loop_while_the_unit_was_in_it(self):
        self.world('4', '16', days=5)
        with gate.opened('test: a move three days ago'):
            unit = self.unit()
            loops.move(unit, self.b.pk, zone_of(self.bergen), at=timezone.now() - timedelta(days=3))
            Tank.all_objects.filter(pk=unit.pk).update(system=self.b)
        chart = sensors_read.series(self.unit(), 'temperature_c', timezone.now() - timedelta(days=8), timezone.now())
        self.assertEqual({(sample.value, sample.point_id) for sample in chart.samples},
                         {(D(4), point_of(self.a).pk), (D(16), point_of(self.b).pk)})
        self.assertLess(max(sample.at for sample in chart.samples if sample.value == D(4)),
                        min(sample.at for sample in chart.samples if sample.value == D(16)))


class SaidMoveTests(MovesTestCase):
    def test_the_form_asks_when_only_as_another_system_is_chosen(self):
        self.world('4', '16')
        page = self.client.get(self.url)
        self.assertNotIn('loop_moved_at', page.context['form'].fields)
        data = edit_data(page.context['form'], system=str(self.b.pk), _draft='system')
        drafted = self.client.post(self.url, data).context['form']
        self.assertEqual([name for name in ('loop_moved_at', 'loop_corrected') if name in drafted.fields],
                         ['loop_moved_at', 'loop_corrected'])
        self.assertIn('RAS A', str(drafted.fields['loop_corrected'].help_text))
        self.assertEqual(self.unit().system, self.a)

    def test_a_backdated_move_asks_through_the_withdrawal_guard_and_counts_the_new_loop_from_then(self):
        self.world('4', '16')
        self.treat(self.medicine(degree_days=100), 8, 8)
        moment = datetime.combine(self.day(5), time(12), tzinfo=zone_of(self.bergen))     # a move at 00:00 has no day at 4
        change = self.move(self.b, loop_moved_at=typed(moment, self.t1))
        self.assertTrue(change)
        [held] = self.held()
        # days 7, 6 and the day of the move at 4 °C, then days 4 to 1 at 16 °C
        self.assertEqual(held.accrual.counted, D(3 * 4 + 4 * 16))
        self.assertEqual(stays(self.unit()), [('RA', True, False), ('RB', False, True)])
        [entry] = AuditLog.objects.filter(entity_id=str(self.t1.pk), changes__has_key='System')
        self.assertEqual(entry.changes['Moved on'], [None, typed(moment, self.t1)])

    def test_a_correction_from_the_start_asks_and_rereads_every_day_since(self):
        self.world('4', '16')
        self.treat(self.medicine(degree_days=100), 8, 8)
        change = self.move(self.b, loop_corrected='on')
        self.assertEqual([each.batch for each in change.released], [self.batch])
        self.assertEqual(self.held(), [])                                       # 7 days at 16 °C: over
        self.assertEqual(stays(self.unit()), [('RB', True, True)])
        [entry] = AuditLog.objects.filter(entity_id=str(self.t1.pk), changes__has_key='System')
        self.assertEqual(entry.changes['It was entered wrongly'], [None, 'Yes'])

    def test_a_correction_back_to_the_loop_before_makes_one_stay_again(self):
        self.world('4', '16')
        self.move(self.b)
        self.move(self.a, loop_corrected='on')
        self.assertEqual(stays(self.unit()), [('RA', True, True)])

    def test_the_moments_a_move_cannot_be_at_are_refused_on_the_field(self):
        self.world('4', '16')
        ahead = typed(timezone.now() + timedelta(days=1), self.t1)
        earlier = typed(timezone.now() - timedelta(days=2), self.t1)
        for said, words in (({'loop_moved_at': ahead}, 'future'),
                            ({'loop_moved_at': earlier, 'loop_corrected': 'on'}, 'not both')):
            with self.subTest(said=said):
                _data, answer = self.post(self.b, **said)
                self.assertIn(words, str(answer.context['form'].errors['loop_moved_at']))
        self.move(self.b)
        _data, answer = self.post(self.a, loop_moved_at=earlier)
        self.assertIn('entered wrongly', str(answer.context['form'].errors['loop_moved_at']))
        self.assertEqual(self.unit().system, self.b)

    def test_outside_the_guard_a_backdated_move_of_fish_under_treatment_is_refused(self):
        self.world('4', '16')
        self.treat(self.medicine(degree_days=100), 8, 8)
        unit = self.unit()
        with self.assertRaises(gate.UnguardedWithdrawalWrite), transaction.atomic():
            loops.move(unit, self.b.pk, zone_of(self.bergen), at=timezone.now() - timedelta(days=5))


class ShownTests(MovesTestCase):
    """What a unit was in, and a system nested in, stands on its read page, in both looks, and the History says the day a move
    was entered for as every page says a day."""

    def shown(self, name, record, look):
        part = next(part for part in self.client.get(reverse(name, args=[record.pk]), {'ui': look}).context['parts']
                    if part['key'] == 'stays')
        [table] = [block['table'] for block in part['blocks'] if block.get('table')]
        return ([column['label'] for column in table['columns']],
                [[cell['value']['text'] for cell in row] for row in table['rows']])

    def test_a_units_page_lists_the_systems_it_was_in_and_its_history_the_day_it_moved(self):
        self.world('4', '16')
        moment = timezone.now() - timedelta(days=5)
        self.move(self.b, loop_moved_at=typed(moment, self.t1))
        moved = typed(moment, self.t1)
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                self.assertEqual(self.shown('farm:tank_detail', self.t1, look), (['From', 'Until', 'System'], [
                    [moved, 'Now', str(self.b)], ['From the start', moved, str(self.a)]]))
                page = self.client.get(reverse('farm:tank_detail', args=[self.t1.pk]), {'ui': look})
                self.assertContains(page, 'Systems over time')
                self.assertRegex(page.content.decode(), rf'(?s)Moved on.{{1,400}}?{moved}')

    def test_a_systems_page_lists_the_systems_it_was_nested_in_a_deleted_one_too(self):
        self.world('4', '16')
        with sealing.system('test fixture'):
            SystemParentPeriod.objects.filter(system=self.a).update(parent=self.b)
            System.all_objects.filter(pk=self.a.pk).update(parent=self.b)
            System.all_objects.filter(pk=self.a.pk).update(parent=None)
            System.all_objects.filter(pk=self.b.pk).update(is_deleted=True, deleted_at=timezone.now())
        columns, [now, before] = self.shown('farm:system_detail', self.a, 'classic')
        self.assertEqual((columns[2], now[1:], before[0], before[2]), (
            'Parent system', ['Now', 'No parent (top-level system)'], 'From the start', f'{self.b} (deleted)'))


class RationTests(ProtocolTestCase):
    """The ration of a past day, by the water of that day."""

    def setUp(self):
        super().setUp()
        site = self.t1.production_department.site
        self.a, self.b, self.c = (System.objects.create(name=f'RAS {code}', code=code, site=site)
                                  for code in ('RA', 'RB', 'RC'))
        self.user.groups.add(role('Keeper', 'view_tank', 'change_tank', 'view_system', 'change_system',
                                  'view_samplingpoint', 'change_samplingpoint'))
        self.client.force_login(self.user)
        always_in(self.a, self.t1)

    def page(self, name, record, **changes):
        url = reverse(name, args=[record.pk])
        answer = self.client.post(url, edit_data(self.client.get(url).context['form'], **changes))
        self.assertEqual(answer.status_code, 302, answer.context and answer.context['form'].errors)

    def then(self, days=2, hours=20):
        at = timezone.now() - timedelta(days=days, hours=hours)
        found = temperature.temperature_for([Tank.objects.get(pk=self.t1.pk)], at)[self.t1.pk]
        return found and found.value_c

    def test_the_ration_of_a_past_day_stays_and_todays_is_the_new_loops(self):
        protocol = self.make_protocol(bands=((0, None, None),), columns=('4', '16'), sfr=(('0.40', '2.40'),))
        self.assign(protocol, unit=self.t1)
        for ago in range(19, 0, -1):
            self.water('16', system=self.a, hours=24 * ago)
            self.water('4', system=self.b, hours=24 * ago)
            self.record(kilos='10', days_ago=ago, unit=self.t1)
        past = self.day(3)

        def rations():
            days = feeding_read.project([self.t1.pk], [(self.t1.pk, past), (self.t1.pk, self.today)]).days
            return [days[(self.t1.pk, day)].production[0] for day in (past, self.today)]
        before, _today = rations()
        self.page('farm:tank_edit', self.t1, system=str(self.b.pk))
        after, today = rations()
        self.assertEqual((after.ration_kg, after.end.temperature.value_c, after.end_g),
                         (before.ration_kg, D(16), before.end_g))
        self.assertEqual((today.end.temperature.value_c, today.end.sfr.value), (D(4), D('0.40')))
        self.assertEqual(today.ration_kg.quantize(D('0.01')), (today.biomass_kg * D('0.40') / 100).quantize(D('0.01')))

    def test_another_parent_changes_no_past_ration(self):
        """The unit's loop measures nothing itself and reads the one it is nested in."""
        with sealing.system('test fixture'):
            SystemParentPeriod.objects.filter(system=self.a).update(parent=self.b)
            System.all_objects.filter(pk=self.a.pk).update(parent=self.b)
        self.water('15', system=self.b, hours=72)
        self.water('4', system=self.c, hours=72)
        self.assertEqual(self.then(), D(15))
        self.page('farm:system_edit', self.a, parent=str(self.c.pk))
        self.assertEqual((self.then(), stays(self.a)), (D(15), [('RB', True, False), ('RC', False, True)]))
        self.assertEqual(self.then(days=0, hours=0), D(4))
        self.page('farm:system_edit', self.a, parent=str(self.b.pk), loop_corrected='on')
        self.assertEqual(stays(self.a), [('RB', True, True)])

    def test_a_middle_point_made_inactive_still_gives_the_days_it_was_read(self):
        self.water('15', system=self.a, hours=72)
        point = SamplingPoint.objects.get(system=self.a)
        self.assertEqual(self.then(), D(15))
        self.page('farm:samplingpoint_edit', point, is_active='')
        point.refresh_from_db()
        self.assertFalse(point.is_active)
        self.assertEqual(self.then(), D(15))
        self.assertIsNone(self.then(days=0, hours=0))
        place = (sources.POINT, point.pk)                       # a day of before it, not closed yet, still counts on it
        self.assertIn(place, [each[0] for each in water_services.probe_places(self.day(2))])
        self.assertNotIn(place, [each[0] for each in water_services.probe_places()])
        stamped = point.inactive_since
        with gate.opened('test: past the pages'):
            SamplingPoint.objects.filter(pk=point.pk).update(is_active=False, name='Old loop')
            point.refresh_from_db()
            self.assertEqual(point.inactive_since, stamped)                     # kept while it stays inactive
            point.is_active = True
            point.save()
        point.refresh_from_db()
        self.assertIsNone(point.inactive_since)


class KeptByTheDatabaseTests(StockTestCase):
    """The rows follow the links whoever writes them; the readers of now cost one query more."""

    def setUp(self):
        super().setUp()
        self.a, self.b = (System.objects.create(name=code, code=code, site=self.bergen) for code in ('LA', 'LB'))
        self.unit = make_unit('K-01', self.hall)

    def database_now(self):
        """The clock the database writes a move by, never the tests' stopped one."""
        with connection.cursor() as cursor:
            cursor.execute('SELECT clock_timestamp()')
            return cursor.fetchone()[0]

    def test_a_new_unit_and_a_new_system_have_a_row_since_always(self):
        other = make_unit('K-02', self.hall, system=self.a)
        self.assertEqual((stays(self.unit), stays(other), stays(self.a)),
                         ([(None, True, True)], [('LA', True, True)], [(None, True, True)]))

    def test_a_queryset_update_is_a_move_now(self):
        moment = self.database_now()
        Tank.objects.filter(pk=self.unit.pk).update(system=self.a)
        Tank.objects.filter(pk=self.unit.pk).update(system=self.b)
        self.assertEqual(stays(self.unit), [(None, True, False), ('LA', False, False), ('LB', False, True)])
        found = loops.stays_of(Tank, [self.unit.pk])[self.unit.pk]
        self.assertEqual([stay.until for stay in found[:-1]], [stay.since for stay in found[1:]])
        self.assertGreaterEqual(found[1].since, moment)
        with connection.cursor() as cursor:
            cursor.execute('UPDATE tanks SET system_id = NULL WHERE id = %s', [str(self.unit.pk)])
        self.assertEqual(stays(self.unit)[-1], (None, False, True))

    def test_two_stays_of_a_unit_never_overlap(self):
        with sealing.system('test'), self.assertRaises(IntegrityError), transaction.atomic(), gate.opened('test'):
            UnitSystemPeriod.objects.create(unit=self.unit, system=self.a, valid_from=timezone.now() - timedelta(days=1))

    def test_a_deleted_system_lets_its_unit_go_and_its_restore_puts_the_stay_back_whole(self):
        Tank.objects.filter(pk=self.unit.pk).update(system=self.a)
        self.user.groups.add(role('System keeper', 'view_system', 'delete_system', 'change_tank', 'view_tank'))
        self.client.force_login(self.user)
        delete_confirmed(self.client, reverse('farm:system_delete', args=[self.a.pk]))
        self.assertEqual(stays(self.unit), [(None, True, False), ('LA', False, False), (None, False, True)])
        softdelete.restore(System.all_objects.get(pk=self.a.pk), self.user)
        self.unit.refresh_from_db()
        self.assertEqual((self.unit.system, stays(self.unit)), (self.a, [(None, True, False), ('LA', False, True)]))

    def test_the_moves_the_log_has_from_before_they_were_kept_are_listed(self):
        self.stock(self.unit)
        Tank.objects.filter(pk=self.unit.pk).update(system=self.a)
        with sealing.system('test fixture'), gate.opened('test fixture: as the migration left it'):
            UnitSystemPeriod.objects.filter(unit=self.unit, valid_to__isnull=False).delete()
            UnitSystemPeriod.objects.filter(unit=self.unit).update(valid_from=None)

        def said():
            out = StringIO()
            call_command('loop_changes', stdout=out)
            return out.getvalue()
        self.assertIn('0 change(s)', said())
        AuditLog.objects.create(entity_type='unit', entity_id=str(self.unit.pk), action=AuditLog.Action.UPDATE,
                                entity_label='K-01', changes={'System': ['LB', 'LA']})
        self.assertIn('unit K-01', said())
        self.assertIn('LB -> LA', said())
        with sealing.system('test fixture'), gate.opened('test fixture: put right'):
            loops.move(Tank.objects.get(pk=self.unit.pk), self.b.pk, zone_of(self.bergen), correct=True)
            Tank.objects.filter(pk=self.unit.pk).update(system=self.b)
            loops.move(Tank.objects.get(pk=self.unit.pk), self.a.pk, zone_of(self.bergen),
                       at=timezone.now() - timedelta(hours=1))
            Tank.objects.filter(pk=self.unit.pk).update(system=self.a)
        self.assertIn('0 change(s)', said())

    def test_while_nothing_moved_a_read_of_the_past_is_the_read_of_now_and_one_query_more(self):
        Tank.objects.filter(pk=self.unit.pk).update(system=self.a)
        unit, since = Tank.objects.get(pk=self.unit.pk), self.database_now()
        with self.assertNumQueries(2):
            now = water_read.tiers([unit], nested=False, sites=False)
        with self.assertNumQueries(3):
            found = water_read.tiers_over([unit], since, nested=False, sites=False)
        self.assertEqual([list(span.tiers) for span in found[unit.pk].spans], [now[unit.pk]])
