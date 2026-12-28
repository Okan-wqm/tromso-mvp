"""A system's max biomass is compared with the fish in its units (the cross check's XCK-2; farm/stock/loops.py): it was typed
on System › Details and read by nothing, so 40 kg went into a loop of 1 kg without a word. Asked on the capacity's tick,
never refused; said on the Systems list, in the unit's drawer and on the system's water page.

The farm: T-01 and T-02 (5,000 kg each) are in the loop RAS-1, T-03 in LINE-1 nested in it, T-04 in no system. T-01 holds
1,000 salmon of 100 g: 100 kg."""
import re
import uuid
from decimal import Decimal

from django.contrib.auth.models import Permission
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core.models import AuditLog

from ..models import System, Tank
from ..stock import services
from .test_stock import StockTestCase, make_unit

MODAL = {'X-Modal': '1'}
LABEL = 'More fish than the unit, its system or its site may hold, accepted'


class LoopCase(StockTestCase):
    def setUp(self):
        super().setUp()
        self.loop = System.objects.create(site=self.bergen, name='Loop one', code='RAS-1', type='ras', max_biomass_kg=150)
        self.line = System.objects.create(site=self.bergen, name='Line one', code='LINE-1', type='ras', parent=self.loop)
        self.t3, self.t4 = make_unit('T-03', self.hall), make_unit('T-04', self.hall)
        Tank.objects.filter(pk__in=[self.t1.pk, self.t2.pk]).update(system=self.loop)
        Tank.objects.filter(pk=self.t3.pk).update(system=self.line)
        for unit in (self.t1, self.t2, self.t3, self.t4):
            unit.refresh_from_db()
        self.batch = self.stock(count=1000, weight='100', days_ago=10)

    def asks(self, call, *args, **kwargs):
        """The question a write asks, and the operation written once it is ticked."""
        said = self.refused(call, *args, **kwargs)
        self.assertEqual(list(said), ['over_capacity_ack'])
        return said['over_capacity_ack'], call(*args, **kwargs, ack=True)


class SystemOverTests(LoopCase):
    def test_an_arrival_that_takes_the_loop_over_is_asked_about_stored_and_logged(self):
        def stocked(**fields):
            return services.record_input(
                self.user, species=self.salmon, input_stage='smolt', origin='own_hatchery', provenance='farmed',
                day=self.day(2), lines=[(self.t2, 600, Decimal(100))], **fields)
        [said], _batch = self.asks(stocked)
        self.assertEqual(said, f'System Loop one would hold 160 kg on {services.shown_date(self.day(2))}, above its max '
                               'biomass of 150 kg. Tick the box below to go on anyway.')
        entry = AuditLog.objects.filter(entity_type='stock operation', action='create').latest('created_at')
        self.assertEqual((entry.changes[LABEL], entry.severity), ([None, {'msgid': 'Yes'}], 'critical'))

    def test_the_fish_of_a_system_nested_in_the_loop_count_too(self):
        said, _done = self.asks(self.stock, unit=self.t3, count=501, weight='100', days_ago=2)
        self.assertIn('System Loop one would hold 150.1 kg', said[0])

    def test_at_its_max_and_out_of_it_nothing_is_asked(self):
        self.stock(unit=self.t2, count=500, weight='100', days_ago=2)                  # 150 kg: at the max
        self.stock(unit=self.t4, count=5000, weight='100', days_ago=2)                 # in no system
        System.objects.filter(pk=self.loop.pk).update(max_biomass_kg=None)
        self.stock(unit=self.t3, count=5000, weight='100', days_ago=2)                 # no limit set

    def test_a_move_inside_the_loop_or_out_of_it_is_never_asked_and_one_into_it_is_while_it_is_over(self):
        System.objects.filter(pk=self.loop.pk).update(max_biomass_kg=50)
        move = dict(batch=self.batch, day=self.day(3), reason='density')
        services.record_transfer(self.user, source=self.t1, legs=[(self.t2, 100), (self.t3, 100)], **move)
        services.record_transfer(self.user, source=self.t1, legs=[(self.t4, 100)], **move)
        [said], _done = self.asks(services.record_transfer, self.user, source=self.t4, legs=[(self.t1, 10)], **move)
        self.assertIn('System Loop one would hold 91 kg', said)

    def test_a_backdated_arrival_is_asked_about_the_later_day_it_puts_the_loop_over(self):
        services.record_weighing(self.user, unit=self.t1, batch=self.batch, day=self.day(3), avg_weight_g=Decimal(140))
        [said], _batch = self.asks(self.stock, unit=self.t2, count=200, weight='100', days_ago=5)     # 120 kg, then 160
        self.assertIn(f'would hold 160 kg on {services.shown_date(self.day(3))}', said)

    def test_a_void_that_brings_the_fish_back_is_asked_too(self):
        dead = self.mortality(self.batch, 900, days_ago=4)
        self.stock(unit=self.t2, count=1000, weight='100', days_ago=2)
        [said], _none = self.asks(services.void, self.user, dead, 'typed wrong')
        self.assertIn('System Loop one would hold 200 kg', said)

    def test_the_dialog_shows_the_question_with_its_box(self):
        data = {'token': str(uuid.uuid4()), 'batch': str(self.batch.pk), 'date': self.day(1).isoformat(), 'reason': 'density',
                'rows-TOTAL_FORMS': 1, 'rows-INITIAL_FORMS': 0, 'rows-0-unit': str(self.t2.pk), 'rows-0-count': '100'}
        Tank.objects.filter(pk=self.t1.pk).update(system=None)
        System.objects.filter(pk=self.loop.pk).update(max_biomass_kg=9)
        url = reverse('farm:stock_transfer', args=[self.t1.pk])
        answer = self.client.post(url, data, headers=MODAL)
        self.assertContains(answer, 'System Loop one would hold 10 kg', status_code=422)
        self.assertEqual(self.client.post(url, {**data, 'over_capacity_ack': 'on'}, headers=MODAL).status_code, 204)


class SystemLoadSaidTests(LoopCase):
    def test_the_list_the_drawer_and_the_water_page_say_what_it_holds(self):
        System.objects.filter(pk=self.loop.pk).update(max_biomass_kg=40)
        self.user.user_permissions.add(*Permission.objects.filter(codename__in=[
            'view_system', 'view_stockoperation', 'view_watermeasurement', 'view_tank']))
        for look in ('classic', 'next'):
            page = self.client.get(reverse('farm:system_list'), {'ui': look})
            self.assertContains(page, '100 kg of max 40 kg')
            self.assertContains(page, 'Above its max')
            self.assertContains(page, 'No limit set')                       # the nested line's
            drawer = self.client.get(reverse('farm:production_units'), {'unit': str(self.t2.pk), 'ui': look})
            self.assertIn('System Loop one: 100 kg of max 40 kg', re.sub(r'\s+', ' ', drawer.content.decode()))
        self.assertContains(self.client.get(reverse('farm:system_water', args=[self.loop.pk]), {'ui': 'next'}),
                            '100 kg of max 40 kg')

    def test_no_figure_of_the_fish_without_the_right_to_the_stock(self):
        self.user.groups.clear()
        self.user.user_permissions.set(Permission.objects.filter(codename='view_system'))
        page = self.client.get(reverse('farm:system_list'), {'ui': 'classic'})
        self.assertNotContains(page, 'of max')
        self.assertContains(page, '150')

    def test_a_system_with_no_fish_holds_nothing(self):
        services.record_cull(self.user, unit=self.t1, batch=self.batch, day=self.day(1), count=1000, reason='poor_growth')
        from ..stock import loops
        load = loops.loads()[self.loop.pk]
        self.assertEqual((load.kg, load.is_over, load.share), (0, False, 0))

    def test_two_arrivals_in_two_units_of_one_loop_take_turns(self):
        """Each alone is under the max, together over: the second waits for the loop's row, taken after the units and before
        the places (the lock order of core.softdelete), and is asked with the first one's fish counted."""
        with CaptureQueriesContext(connection) as queries:
            self.stock(unit=self.t2, count=400, weight='100', days_ago=1)
        locks = [re.search(r'FROM "(\w+)"', query['sql'])[1] for query in queries
                 if re.search(r'FOR (NO KEY )?UPDATE', query['sql'])]
        self.assertIn('systems', locks)
        self.assertLess(locks.index('systems'), locks.index('production_departments'))
        self.assertGreater(locks.index('systems'), locks.index('tanks'))
        said, _done = self.asks(self.stock, unit=self.t3, count=400, weight='100', days_ago=1)
        self.assertIn('would hold 180 kg', said[0])
