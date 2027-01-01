"""REVIEW-1 of core-fixes-6a, M1 and M4: the write guard's inputs were read through sealed managers as the person
writing, so a unit, or a line, in a RUNNING confidential cell never reached the guard, and it passed. Its tests had called
the services as the system (the test runner reads as the system), which reads every unit. Each case here goes through the
test client, signed in as a person outside X with every right, and as X's member (who may), in the world of
build_sealed (X's cell running; its first tank's fish came after the cell began; 100 of the open batch moved into its
third tank two days ago):

- a course, a sea-lice count and a health event of X's first tank from two days before X's cell began (read by everyone:
  their days are before the cell), voided; the course's last day changed (every unit of it hidden today: the outsider
  got a 500 from `max()` of no units);
- a feeding protocol for the whole open batch, whose fish are in T-01 and in X's third tank;
- the void of the move of the open batch's fish from T-01 into X's third tank (its out line is T-01's, read by
  everyone), with X's feeding of yesterday in that tank, which needs those fish.

The outsider is refused with the guard's words and nothing is written; X's member voids, changes and assigns, and is
told the feeding the void would leave without fish. Now the guard takes the units' ids and reads them as stored
(farm.stock.services.refuse_withheld), and the void reads every line of its operation as stored."""
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from core import sealing
from farm import withdrawal_gate as gate
from farm.models import (FeedingProtocol, FeedingRecord, HealthEvent, LiceCount, ProtocolAssignment, StockOperation,
                         Treatment, WaterMeasurement)
from farm.stock import read as stock_read, services as stock_services
from farm.stock.unusual import Answer
from farm.tests.closed_years import close_batches
from farm.tests.helpers import may_record, stock_fish
from farm.tests.test_stock import make_unit
from farm.water.services import were_there

from ..models import Member
from . import world

HEALTH = ('A unit of this record is in confidential work whose fish data is not shared with you: you cannot record or '
          'void its health records.')
STOCK = ('A unit of this record is in confidential work whose fish data is not shared with you: you cannot record or '
         'void its stock or its feeding.')
ASSIGN = ('A unit of this row is in confidential work whose fish data is not shared with you: you cannot assign it a '
          'feeding protocol or a temperature profile.')
ASSIGNER = ('view_feedingprotocol', 'view_protocolassignment', 'add_protocolassignment', 'change_protocolassignment',
            'delete_protocolassignment')


class GuardInputsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls)
        cls.cell_tank, cls.mixed_tank = cls.sealed_tanks[0], cls.sealed_tanks[2]
        rights = world.area_perms(actions=('view', 'add', 'change', 'delete'), exclude_apps=('reports',))
        cls.outsider = may_record(world.person('outsider', *rights), *ASSIGNER)
        cls.member = may_record(world.person('member', *rights, *world.EXPERIMENT_RIGHTS), *ASSIGNER)
        Member.objects.create(experiment=cls.experiment, user=cls.member)
        cls.before = cls.today - timedelta(days=world.BEGAN + 2)          # two days before X's cell began
        with gate.opened('test fixture: a course of X\'s first tank from before its cell, and X\'s feeding of its third '
                         'tank yesterday, straight in the database'):
            cls.course = Treatment.objects.create(method='bath', medicine=cls.medicine, reason='sea_lice',
                                                  start_date=cls.before, end_date=cls.before + timedelta(days=1),
                                                  notes='before the cell')
            cls.course.units.set([cls.cell_tank])
            cls.in_cell_feeding = FeedingRecord.objects.create(unit=cls.mixed_tank, date=cls.today - timedelta(days=1),
                                                               feed=cls.feed, amount_kg=Decimal('0.5'))
        cls.count = LiceCount.objects.create(unit=cls.cell_tank, date=cls.before, fish_counted=20, adult_females=1,
                                             mobile=0, attached=0, notes='before the cell')
        cls.event = HealthEvent.objects.create(site=cls.site, date=cls.before, kind='observation',
                                               findings='before the cell')
        cls.event.units.set([cls.cell_tank])
        cls.plan = FeedingProtocol.objects.create(name='Salmon plan', species=cls.salmon, expected_fcr=Decimal('1.1'),
                                                  status='active')

    def post(self, user, route, pk, data):
        client = Client(raise_request_exception=False)          # a 500 is an answer to assert on, not an error
        client.force_login(user)
        return client.post(reverse(route, args=[pk]), data, headers={'X-Modal': '1'})

    def refused_with(self, response, words):
        self.assertNotEqual(response.status_code, 500)
        self.assertContains(response, words, status_code=response.status_code)

    def test_a_temperature_reaches_as_far_back_whoever_measured_it(self):
        """How far back a temperature counts is the tank's last measured day, as stored: to the outsider X's tank, measured a
        week ago, was one nobody ever measured, and a sample of theirs on its loop asked the withdrawal guard about every
        fish it ever held."""
        fixture = 'test fixture: a batch gone from the tank a year ago, and a temperature a week ago'
        with sealing.system(fixture), gate.opened(fixture):
            gone, = close_batches(self.boss, [self.cell_tank], self.salmon, self.feed, self.today, years=[1])
            WaterMeasurement.objects.create(point=self.sealed_point, measured_at=timezone.now() - timedelta(days=7),
                                            temperature_c=Decimal('9'), source='manual')
            stored = were_there([(self.sealed_point, None)], self.today)
        self.assertEqual(stored, {self.sealed_batch.pk})
        for user in (self.outsider, self.member):
            with sealing.as_viewer(user):
                self.assertEqual(were_there([(self.sealed_point, None)], self.today), stored)

    def test_a_figure_that_looks_typed_wrong_says_nothing_of_a_trial_tank_to_an_outsider(self):
        """The questions of farm/stock/unusual.py name the fish of the book, the estimate and who recorded the same: they are
        said only once the guard has let the person through (audit STK-12)."""
        with sealing.system('test: the fish of the trial tank'):
            share = stock_read.stock_of([self.cell_tank])[self.cell_tank.pk].shares[0]
            stock_services.record_mortality(self.member, unit=self.cell_tank, batch=share.batch, day=self.today, count=2,
                                            cause='disease')
        for count in (2, share.count - 3):                      # the same as the member's; nearly all of them
            fields = dict(unit=self.cell_tank, batch=share.batch, day=self.today, count=count, cause='disease',
                          answer=Answer())
            with self.assertRaises(ValidationError) as refused, sealing.as_viewer(self.outsider):
                stock_services.record_mortality(self.outsider, **fields)
            self.assertEqual(refused.exception.messages, [str(stock_services.GUARD)])
            with self.assertRaises(ValidationError) as asked, sealing.as_viewer(self.member):
                stock_services.record_mortality(self.member, **fields)
            self.assertEqual(list(asked.exception.message_dict), ['unusual_ack'])

    def test_the_list_of_stock_records_names_no_trial_record_to_an_outsider(self):
        """Stock records reads as the drawer does: a record made in the cell is on no row, in no filter's choice and in no
        line of the file of an outsider; one of a tank whose data is withheld offers them no void (XCK-1)."""
        with sealing.system('test: a death inside the cell'):
            share = stock_read.stock_of([self.cell_tank])[self.cell_tank.pk].shares[0]
            death = stock_services.record_mortality(self.member, unit=self.cell_tank, batch=share.batch, day=self.today,
                                                    count=2, cause='disease')
        pages = {}
        for user in (self.outsider, self.member):
            client = Client()
            client.force_login(user)
            page = client.get(reverse('farm:stock_records'), {'ui': 'classic', 'voided': '1'})
            self.assertEqual(page.status_code, 200)
            file = b''.join(client.get(reverse('farm:stock_records'), {'format': 'csv'}).streaming_content).decode()
            pages[user] = {row['operation'].pk: row for row in page.context['rows']}, file
            for row in pages[user][0].values():
                if row['unit'] == self.cell_tank and user == self.outsider:
                    self.assertEqual((row['void_url'], row['again_url']), ('', ''))
        self.assertIn(death.pk, pages[self.member][0])
        self.assertIn(str(death.pk), pages[self.member][1])
        self.assertNotIn(death.pk, pages[self.outsider][0])
        self.assertNotIn(str(death.pk), pages[self.outsider][1])

    def test_a_system_over_its_max_with_a_trials_fish_in_it_says_no_figure_to_an_outsider(self):
        """XCK-2: the fish of X's third tank count toward the loop's max, and the question to a person outside X names neither the
        system, nor the day, nor the kilos, which would give the trial's biomass away; X's member reads them."""
        from farm.models import System, Tank
        from farm.stock import loops
        own = self.open_tank
        loop = System.objects.create(site=self.site, name='Loop X', code='LX', type='ras', max_biomass_kg=1)
        Tank.objects.filter(pk__in=[own.pk, self.mixed_tank.pk]).update(system=loop)
        batch = stock_read.stock_of([own])[own.pk].shares[0].batch
        said = {}
        for user in (self.outsider, self.member):
            with sealing.as_viewer(user):
                with self.assertRaises(ValidationError) as asked:
                    stock_services.record_count_correction(user, unit=own, batch=batch, day=self.today, count_delta=1,
                                                           reason='counted again')
                said[user] = ' '.join(asked.exception.message_dict['over_capacity_ack']), loops.loads()[loop.pk]
        self.assertEqual(said[self.outsider][0], 'A system would be over its max biomass, with fish in confidential work that '
                                                 'is not shared with you. Tick the box below to go on anyway.')
        self.assertIsNone(said[self.outsider][1].kg)
        self.assertIn('System Loop X would hold', said[self.member][0])
        self.assertGreater(said[self.member][1].kg, 1)

    def test_a_site_over_its_permitted_biomass_says_no_figure_to_an_outsider(self):
        """LAW-8: the site's kilos have the trial's in them, so a person outside X is asked without the site's figures."""
        own = self.open_tank
        type(self.site).objects.filter(pk=self.site.pk).update(max_biomass_kg=1)
        batch = stock_read.stock_of([own])[own.pk].shares[0].batch
        said = {}
        for user in (self.outsider, self.member):
            with sealing.as_viewer(user), self.assertRaises(ValidationError) as asked:
                stock_services.record_count_correction(user, unit=own, batch=batch, day=self.today, count_delta=1,
                                                       reason='counted again')
            [said[user]] = asked.exception.message_dict['over_capacity_ack']
        self.assertEqual(said[self.outsider], 'A site would hold more than its permits allow at any time (MTB), with fish in '
                                              'confidential work that is not shared with you. Tick the box below to go on '
                                              'anyway.')
        self.assertIn('above the 1 kg its permits allow at any time (MTB', said[self.member])

    def test_a_sites_fallow_after_a_trials_fish_says_no_day_to_an_outsider(self):
        """LAW-10: the last production fish of a site at sea left X's tank inside the cell. The next fish put on the site by a
        person outside X are asked about without the day, which would tell of the trial's fish; X's member reads it, and so do
        the site's card and the activity log."""
        from core.models import AuditLog
        from farm.models import ProductionDepartment, Site, Tank
        from farm.stock import at_sea
        zone = self.mixed_tank.production_department.site.timezone            # the clock `self.today` is read on
        sea = Site.objects.create(name='Outer sound', code='OUT', timezone=zone, type='sea_cage', latitude=69, longitude=18)
        moorings = ProductionDepartment.objects.create(site=sea, name='Cages', code='CG')
        own = make_unit('M-01', moorings)
        Tank.objects.filter(pk=self.mixed_tank.pk).update(production_department=moorings)
        with sealing.system('test: the last fish of the cell'):
            for share in stock_read.stock_of([self.mixed_tank])[self.mixed_tank.pk].shares:
                stock_services.record_cull(self.member, unit=self.mixed_tank, batch=share.batch, day=self.today,
                                           count=share.count, reason='other', notes='the end of the trial')
        said, shown = {}, {}
        for user in (self.outsider, self.member):
            with sealing.as_viewer(user):
                with self.assertRaises(ValidationError) as asked:
                    stock_fish(user, own, 100, '100', 0)
                [said[user]] = asked.exception.message_dict['fallow_ack']
                shown[user] = at_sea.standing([sea])[sea.pk]
        self.assertEqual(said[self.outsider], 'The site has not stood fallow long enough since its last production fish left. '
                                              'The days are not shown: you may not see the fish of all its units. Tick the box '
                                              'below to put fish there anyway.')
        self.assertIsNone(shown[self.outsider])
        self.assertIn('Outer sound stands fallow until', said[self.member])
        self.assertEqual(shown[self.member].left, self.today)
        stock_fish(self.member, own, 100, '100', 0, fallow_ack=True)
        entry = AuditLog.objects.filter(entity_type='stock operation', action='create').latest('created_at')
        self.assertEqual(entry.changes['Limits gone past'][1], said[self.outsider])

    def test_a_course_from_before_the_cell_is_not_voided_by_an_outsider(self):
        self.refused_with(self.post(self.outsider, 'farm:treatment_void', self.course.pk,
                                    {'reason': 'Recorded by mistake', 'withdrawal_ack': ''}), HEALTH)
        self.assertFalse(Treatment.all_objects.get(pk=self.course.pk).is_deleted)
        self.post(self.member, 'farm:treatment_void', self.course.pk,
                  {'reason': 'Recorded by mistake', 'withdrawal_ack': ''})
        self.assertTrue(Treatment.all_objects.get(pk=self.course.pk).is_deleted)

    def test_its_last_day_is_not_changed_by_an_outsider_and_every_unit_hidden_is_no_500(self):
        day = self.before.isoformat()
        self.refused_with(self.post(self.outsider, 'farm:treatment_last_day', self.course.pk,
                                    {'end_date': day, 'withdrawal_ack': ''}), HEALTH)
        self.assertEqual(Treatment.all_objects.get(pk=self.course.pk).end_date, self.before + timedelta(days=1))
        self.post(self.member, 'farm:treatment_last_day', self.course.pk, {'end_date': day, 'withdrawal_ack': ''})
        self.assertEqual(Treatment.all_objects.get(pk=self.course.pk).end_date, self.before)

    def test_a_sea_lice_count_from_before_the_cell_is_not_voided_by_an_outsider(self):
        self.refused_with(self.post(self.outsider, 'farm:lice_void', self.count.pk, {'reason': 'Recorded by mistake'}),
                          HEALTH)
        self.assertFalse(LiceCount.all_objects.get(pk=self.count.pk).is_deleted)
        self.post(self.member, 'farm:lice_void', self.count.pk, {'reason': 'Recorded by mistake'})
        self.assertTrue(LiceCount.all_objects.get(pk=self.count.pk).is_deleted)

    def test_a_health_event_from_before_the_cell_is_not_voided_by_an_outsider(self):
        self.refused_with(self.post(self.outsider, 'farm:healthevent_void', self.event.pk,
                                    {'reason': 'Recorded by mistake'}), HEALTH)
        self.assertFalse(HealthEvent.all_objects.get(pk=self.event.pk).is_deleted)
        self.post(self.member, 'farm:healthevent_void', self.event.pk, {'reason': 'Recorded by mistake'})
        self.assertTrue(HealthEvent.all_objects.get(pk=self.event.pk).is_deleted)

    def assigned(self, user):
        client = Client(raise_request_exception=False)
        client.force_login(user)
        return client.post(reverse('farm:protocolassignment_create'), {
            'protocol': str(self.plan.pk), 'units': [], 'batch': str(self.open_batch.pk),
            'valid_from': self.today.isoformat(), 'valid_until': '', 'notes': ''}, headers={'X-Modal': '1'})

    def test_a_whole_batchs_protocol_reaching_a_trial_tank_is_refused_to_an_outsider(self):
        self.refused_with(self.assigned(self.outsider), ASSIGN)
        self.assertFalse(ProtocolAssignment.all_objects.filter(batch=self.open_batch).exists())
        response = self.assigned(self.member)
        self.assertNotEqual(response.status_code, 500)
        self.assertTrue(ProtocolAssignment.all_objects.filter(batch=self.open_batch).exists())

    def test_the_void_of_a_move_into_a_trial_tank_orphans_nothing(self):
        moved = self.mixed_transfer
        sent = {'reason': 'Recorded by mistake', 'withdrawal_ack': '', 'over_capacity_ack': '', 'size_mix_ack': ''}
        self.refused_with(self.post(self.outsider, 'farm:stock_void', moved.pk, sent), STOCK)
        self.assertFalse(StockOperation.all_objects.get(pk=moved.pk).is_deleted)
        # X's member is told what the void would leave without fish: the stock check read X's third tank
        told = self.post(self.member, 'farm:stock_void', moved.pk, sent)
        self.assertContains(told, f'in {self.mixed_tank.code} would have no fish', status_code=told.status_code)
        self.assertFalse(StockOperation.all_objects.get(pk=moved.pk).is_deleted)
        self.assertTrue(FeedingRecord.all_objects.filter(pk=self.in_cell_feeding.pk, is_deleted=False).exists())
