"""core-fixes-6 A1 (core-fixes-5's fix round, HIGH): a write dated inside a past confidential cell, on a unit open today,
answered from the system's book of that day before any guard. PastCellStayTests' world: X's third tank was in X's cell
until yesterday; 100 of the open batch's fish moved in two days ago, inside the cell, and 5 died there yesterday; today
the tank is open with 95 fish. Its fish were fed there yesterday at 09:00 (X's lead's feeding), and a transport of them
tomorrow under a 36-hour rule starts its fast at 12:00 yesterday.

A person outside X with every right to record was told, of yesterday or the day before (inside the cell): "Only 95 fish
of … are in …" (a harvest), "85 fish stay in …" (a grading), the box of the fast ("Tick the box…": fed on the day of the
handling), "… holds no fish on …" (a feeding, a sea-lice count, a treatment of the day before the fish came in), "Record
the time of the last meal: feeding must stop at 12:00" (a feeding of the fast's first day), and the dialogs printed the
fast, the weighing's estimate and the split of that day. Now every one of them is refused with the guard's sentence,
nothing of the day, before anything of it is read (farm.stock.services.refuse_withheld with the write's day:
core.sealing.hidden_places), and X's team is answered as before. A message about ANOTHER record lying inside a cell (a
later operation left without its fish, a capacity question on a later day) is said without its unit, day or figures.
farm/tests/test_write_guard.py holds every write path to asking the guard first."""
import uuid
from datetime import time, timedelta
from decimal import Decimal

from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from core import sealing
from farm.feeding import services as feeding_services
from farm.health import services as health_services
from farm.models import FeedingRecord, HandlingPlanItem, HandlingRule, LiceCount, StockMovement, Treatment
from farm.stock import read as stock_read, services as stock_services
from farm.stock.dates import local_today
from farm.tests.test_stock import make_unit
from farm.tests.helpers import stock_fish

from ..models import ExperimentShare, Member, ReplicateUnit
from . import world
from .test_batch_survival_sealed import GUARD, build_past_cell, page
from .test_confidential import in_look

D = Decimal
HEALTH = ('A unit of this record is in confidential work whose fish data is not shared with you: you cannot record or '
          'void its health records.')
HIDDEN_OPERATION = ('A later operation in confidential work that is not shared with you needs these fish: this cannot be '
                    'recorded as it is.')
HIDDEN_CAPACITY = ('A unit would be over its max biomass on a day in confidential work that is not shared with you. Tick '
                   'the box below to go on anyway.')


def refused(user, write):
    """The refusal of `write`, made as `user` makes it in a request: inside their reading context (world.as_person),
    never as the system the test runner reads as."""
    try:
        with world.as_person(user):
            write()
    except ValidationError as error:
        return error.message_dict
    raise AssertionError('not refused')


class PastCellWorld(TestCase):
    @classmethod
    def setUpTestData(cls):
        build_past_cell(cls)
        rights = world.area_perms(actions=('view', 'add', 'change', 'delete'), exclude_apps=('reports',))
        cls.writer = world.person('writer', *rights)                                  # outside X
        cls.member = world.person('member', *rights, *world.EXPERIMENT_RIGHTS)
        Member.objects.create(experiment=cls.experiment, user=cls.member)
        cls.yesterday, cls.before = cls.today - timedelta(days=1), cls.today - timedelta(days=3)
        feeding_services.record_feeding(cls.boss, unit=cls.tank, day=cls.yesterday, feed=cls.feed, amount_kg=D('1'),
                                        time=time(9, 0), meals=1, ack=True)
        HandlingRule.objects.filter(kind='transport', species__isnull=True).update(min_fasting_hours=36)
        HandlingPlanItem.objects.create(kind='transport', date=cls.today + timedelta(days=1), unit=cls.tank,
                                        batch=cls.open_batch, destination_unit=cls.open_tank)
        # a line of today, so the person outside X reads the tank's fish in its dialogs (else they are withheld: EXP-17)
        stock_services.record_weighing(cls.boss, unit=cls.tank, batch=cls.open_batch, day=cls.today,
                                       avg_weight_g=D('55'))

    def unchanged(self):
        return (StockMovement.objects.count(), FeedingRecord.objects.count(), LiceCount.objects.count(),
                Treatment.objects.count())


class PastCellWritesTests(PastCellWorld):
    def harvested_by(self, user, count, **fields):
        return refused(user, lambda: stock_services.record_harvest(
            user, unit=self.tank, batch=self.open_batch, day=self.yesterday, count=count, measured_weight_kg=D('1'),
            facility=self.facility, **fields))

    def test_a_harvest_is_refused_before_its_book(self):
        before = self.unchanged()
        self.assertEqual(self.harvested_by(self.writer, 1_000_000), {NON_FIELD_ERRORS: [GUARD]})
        self.assertEqual(self.unchanged(), before)
        [said] = self.harvested_by(self.member, 1_000_000)['count']
        self.assertIn('Only 95 fish of', said)

    def test_a_harvest_is_refused_before_its_handling_check(self):
        """`_handling`: the fast of a day inside the cell (fed on the day of the handling) is the cell's."""
        self.assertEqual(self.harvested_by(self.writer, 1), {NON_FIELD_ERRORS: [GUARD]})
        self.assertEqual(set(self.harvested_by(self.member, 1)), {'handling_ack'})

    def test_a_grading_is_refused_before_it_counts_the_fish_that_stay(self):
        def graded(user):
            try:
                return refused(user, lambda: stock_services.record_grading(
                    user, source=self.tank, batch=self.open_batch, day=self.yesterday,
                    outputs=[(self.open_tank, 10, D('60'), 'large')]))
            except AssertionError:
                return {}                                       # recorded
        self.assertEqual(graded(self.writer), {NON_FIELD_ERRORS: [GUARD]})
        self.assertNotEqual(graded(self.member), {NON_FIELD_ERRORS: [GUARD]})      # X's team is answered as before

    def test_a_feeding_of_a_day_before_the_fish_came_is_refused_without_holds_no_fish(self):
        found = refused(self.writer, lambda: feeding_services.record_feeding(self.writer, unit=self.tank, day=self.before,
                                                               feed=self.feed, amount_kg=D('1')))
        self.assertEqual(found, {NON_FIELD_ERRORS: [GUARD]})

    def test_a_feeding_of_the_fasts_first_day_is_refused_without_its_time(self):
        """fasting.time_needed: the moment the fast starts on a day inside the cell is the cell's."""
        def fed(user):
            return refused(user, lambda: feeding_services.record_feeding(user, unit=self.tank, day=self.yesterday,
                                                                  feed=self.feed, amount_kg=D('1')))
        self.assertEqual(fed(self.writer), {NON_FIELD_ERRORS: [GUARD]})
        self.assertEqual(fed(self.member), {'time': ['Record the time of the last meal: feeding must stop at 12:00.']})

    def test_a_sea_lice_count_and_a_treatment_are_refused_without_holds_no_fish(self):
        before = self.unchanged()
        counted = refused(self.writer, lambda: health_services.record_lice_count(
            self.writer, unit=self.tank, day=self.before, fish_counted=20, adult_females=1, mobile=0, attached=0))
        self.assertEqual(counted, {NON_FIELD_ERRORS: [HEALTH]})
        treated = refused(self.writer, lambda: health_services.record_treatment(
            self.writer, units=[self.tank], method='bath', reason='sea_lice', medicine=self.medicine,
            start_date=self.before, end_date=self.before))
        self.assertEqual(treated, {NON_FIELD_ERRORS: [HEALTH]})
        self.assertEqual(self.unchanged(), before)

    def test_xs_team_is_told_of_the_day(self):
        counted = refused(self.member, lambda: health_services.record_lice_count(
            self.member, unit=self.tank, day=self.before, fish_counted=20, adult_females=1, mobile=0, attached=0))
        self.assertIn('holds no fish on', counted['date'][0])

    def test_a_day_ahead_is_refused_as_in_the_future_never_as_a_booking(self):
        """A booking of the open tank from tomorrow: a feeding dated tomorrow is refused because the day is in the
        future, as for any tank, never with the guard's sentence, which would tell the booking; its dialog the same.
        Tomorrow is the site's, read when the test runs: the class's data were made before it (the midnight check's
        company leg put a midnight between them, and the class's "tomorrow" was today)."""
        tomorrow = local_today(self.open_tank) + timedelta(days=1)
        ReplicateUnit.objects.create(replicate=self.replicates[1], unit=self.open_tank, from_on=tomorrow,
                                     until_on=tomorrow + timedelta(days=7))
        found = refused(self.writer, lambda: feeding_services.record_feeding(self.writer, unit=self.open_tank, day=tomorrow,
                                                               feed=self.feed, amount_kg=D('1')))
        self.assertEqual(found, {'date': ['The date cannot be in the future.']})
        with sealing.as_viewer(self.writer):
            self.assertEqual(stock_read.day_shown([self.open_tank], tomorrow, FeedingRecord), tomorrow)

    def test_a_span_is_asked_up_to_today_so_a_booking_ahead_is_not_told(self):
        """A treatment from today over five days, on a unit booked to X from the day after tomorrow: the guard asks the
        days up to today, so the person is not refused for (and told of) a booking ahead. The seal hides the record
        once it lies in the cell, as it hides every record over a cell's days. Today is the site's, read when the test
        runs (the class's data were made before a midnight in the midnight check)."""
        today = local_today(self.open_tank)
        ahead = today + timedelta(days=2)
        ReplicateUnit.objects.create(replicate=self.replicates[1], unit=self.open_tank, from_on=ahead,
                                     until_on=ahead + timedelta(days=7))
        span = (today, today + timedelta(days=5))
        stock_services.refuse_withheld(self.writer, [self.open_tank.pk], dated=(Treatment, span),
                                       own=True)                                                    # not refused
        with sealing.as_viewer(self.writer):
            self.assertEqual(sealing.hidden_places(Treatment, [(self.open_tank.pk, span)], own=True),
                             {(self.open_tank.pk, span)})


class PastCellDialogsTests(PastCellWorld):
    """The dialogs read nothing of a day the person may not read: the date is refused with the guard's sentence, and the
    panel, the estimate and the split are not drawn for it. Each test asks first that nothing of the day is drawn, then
    the guard's sentence, then that X's team is shown it (core-fixes-6a-2 B4, REVIEW-1 of core-fixes-6a L3: the negatives
    were asked after the guard's sentence, so a red run without the guard never reached them). The harvest's is asked of
    the withdrawal of that day, worked out as the system (HiddenCourseHarvestTests): the fast of the treatment's dialog is
    read as the person (plan S7), so its negative is the person's own reading and cannot be shown red."""

    def post(self, user, route, data, look=''):
        client = in_look(Client(), look)
        client.force_login(user)
        return client.post(route, data, headers={'X-Modal': '1'})

    def operation(self, kind, **fields):
        return {'token': str(uuid.uuid4()), 'batch': str(self.open_batch.pk), 'date': self.yesterday.isoformat(),
                'notes': '', **fields}

    def test_the_weighing_dialog_draws_no_estimate_of_the_day(self):
        route = reverse('farm:stock_weighing', args=[self.tank.pk])
        data = self.operation('weighing', sample_count='', sample_weight_kg='', avg_weight_g='')
        sent = self.post(self.writer, route, data)
        self.assertNotContains(sent, 'Estimated', status_code=sent.status_code)
        self.assertContains(sent, GUARD, status_code=422)
        self.assertContains(self.post(self.member, route, data), 'Estimated', status_code=422)

    def test_the_feeding_dialog_is_refused_on_the_date_with_nothing_of_the_day(self):
        data = {'token': str(uuid.uuid4()), 'date': self.before.isoformat(), 'feed': str(self.feed.pk),
                'amount_kg': '1', 'meals': '1', 'time': '', 'feeder': '', 'notes': ''}
        route = reverse('farm:feeding_record', args=[self.tank.pk])
        sent = self.post(self.writer, route, data)
        self.assertNotContains(sent, 'holds no fish', status_code=sent.status_code)
        self.assertContains(sent, GUARD, status_code=422)
        self.assertContains(self.post(self.member, route, {**data, 'token': str(uuid.uuid4())}), 'holds no fish',
                            status_code=422)

    def test_the_treatment_dialog_draws_no_fast_of_the_day(self):
        """Dated the day before the fish came into the tank, inside the cell: nothing of that day ("… holds no fish on
        …"), the guard's sentence; X's member is told it. (Its fast reads as the person, plan S7: a negative about the
        fast would be the person's own reading, never red.)"""
        from farm.tests.test_health import treatment_data
        data = treatment_data([self.tank], method='bath', medicine=str(self.medicine.pk),
                              start_date=self.before.isoformat(), end_date=self.before.isoformat())
        route = f"{reverse('farm:treatment_record')}?unit={self.tank.pk}"
        sent = self.post(self.writer, route, data)
        self.assertNotContains(sent, 'holds no fish', status_code=sent.status_code)
        self.assertContains(sent, HEALTH, status_code=422)
        self.assertContains(self.post(self.member, route, {**data, 'token': str(uuid.uuid4())}), 'holds no fish',
                            status_code=422)


class HiddenCourseHarvestTests(PastCellWorld):
    """11-G4 with a course the person may not read: X bathed the third tank's fish yesterday, inside its cell, with a
    medicine that has no withdrawal row for salmon (held until the end can be worked out). Today the tank is open. The
    withdrawal holds the fish for everyone (worked out as the system), so a person outside X is refused a harvest for
    food with the batch held and its end, and asked the box for a destruction; nothing names the course: not its
    medicine, not its notes, on the dialog's panel, its refusal or the drawer. X's lead reads the course's reason."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from farm import withdrawal_gate as gate
        with gate.opened('test fixture: a course inside the cell, straight in the database'):
            course = Treatment.objects.create(method='bath', medicine=cls.medicine, reason='sea_lice',
                                              start_date=cls.yesterday, end_date=cls.yesterday,
                                              notes='XQZ course inside the cell')
            course.units.set([cls.tank])

    def harvested_as(self, user, **fields):
        client = Client()
        client.force_login(user)
        url = reverse('farm:stock_harvest', args=[self.tank.pk])
        seen = client.get(url).context['form'].handling.fingerprint
        data = {'token': str(uuid.uuid4()), 'batch': str(self.open_batch.pk), 'date': self.today.isoformat(),
                'count': '1', 'measured_weight_kg': '1', 'facility': str(self.facility.pk), 'transport': '',
                'vessel': '', 'notes': '', 'handling_ack': seen, 'purpose': 'food', **fields}
        return client.post(url, data, headers={'X-Modal': '1'})

    def test_the_outsider_is_refused_food_and_told_nothing_of_the_course(self):
        refused = self.harvested_as(self.writer)
        self.assertEqual(refused.status_code, 422)
        errors = refused.context['form'].errors
        self.assertIn('purpose', errors, 'a harvest for food inside a withdrawal is refused')
        self.assertIn(f'medicine withdrawal of {self.open_batch.code}', errors['purpose'][0])
        for hidden in (self.medicine.name, 'XQZ course'):
            self.assertNotContains(refused, hidden, status_code=422)
        asked = self.harvested_as(self.writer, purpose='destruction', loss_reason='sick', handling_ack='')
        self.assertEqual(asked.status_code, 422)
        self.assertIn('handling_ack', asked.context['form'].errors)
        drawer = page(self, self.writer, 'farm:production_units', unit=self.tank.pk, ui='classic')
        self.assertIn(f'medicine withdrawal of {self.open_batch.code}', drawer)
        self.assertNotIn(self.medicine.name, drawer)

    def test_the_harvest_dialog_of_a_day_inside_the_cell_draws_no_withdrawal_of_it(self):
        """The dialog's panel of yesterday (inside the cell) would say the withdrawal of that day, worked out as the
        system: refused, it draws nothing of it; X's member is shown it (core-fixes-6a-2 B4)."""
        def sent(user, **fields):
            client = Client()
            client.force_login(user)
            data = {'token': str(uuid.uuid4()), 'batch': str(self.open_batch.pk), 'date': self.yesterday.isoformat(),
                    'count': '1', 'measured_weight_kg': '1', 'facility': str(self.facility.pk), 'transport': '',
                    'vessel': '', 'notes': '', 'handling_ack': '', 'purpose': 'destruction',
                    'loss_reason': 'sick', **fields}
            return client.post(reverse('farm:stock_harvest', args=[self.tank.pk]), data, headers={'X-Modal': '1'})
        outside = sent(self.writer)
        self.assertNotContains(outside, f'medicine withdrawal of {self.open_batch.code}', status_code=outside.status_code)
        self.assertContains(outside, GUARD, status_code=422)
        self.assertContains(sent(self.member), f'medicine withdrawal of {self.open_batch.code}', status_code=422)
        # drawn again when where the fish go changes (a draft, nothing saved: HRV-LATE-1), the same
        outside, inside = sent(self.writer, _draft='purpose'), sent(self.member, _draft='purpose')
        self.assertEqual((outside.status_code, inside.status_code), (200, 200))
        self.assertNotContains(outside, f'medicine withdrawal of {self.open_batch.code}')
        self.assertContains(inside, f'medicine withdrawal of {self.open_batch.code}')

    def test_xs_lead_reads_the_courses_reason(self):
        drawer = page(self, self.lead, 'farm:production_units', unit=self.tank.pk, ui='classic')
        self.assertIn(self.medicine.name, drawer)


class HiddenPlacesTests(PastCellWorld):
    """The primitive is the seal's own rule: asked of the place of every stored stock line, feeding, sea-lice count and
    treatment of the world (X's sealed tanks inside the cell, the third tank's past cell, the open tank), as every kind
    of person, it answers what `hidden_among` answers of the row itself."""

    def test_it_answers_what_the_seal_answers_of_every_stored_row(self):
        overseer = world.person('overseer', 'experiments.oversee_experiment', *world.area_perms())
        water = world.person('water-share', *world.area_perms(), *world.EXPERIMENT_RIGHTS)
        ExperimentShare.objects.create(experiment=self.experiment, user=water, part='water', reason='Audit',
                                       valid_until=timezone.now() + timedelta(days=5))
        with sealing.system('a test: every row and its place'):
            rows = {
                StockMovement: [(row.pk, [(row.unit_id, row.operation.date)])
                                for row in StockMovement.objects.select_related('operation')],
                FeedingRecord: [(row.pk, [(row.unit_id, row.date)]) for row in FeedingRecord.objects.all()],
                LiceCount: [(row.pk, [(row.unit_id, row.date)]) for row in LiceCount.objects.all()],
                Treatment: [(row.pk, [(unit.pk, (row.start_date, row.end_date)) for unit in row.units.all()])
                            for row in Treatment.objects.prefetch_related('units')],
            }
        self.assertTrue(all(rows.values()))
        people = {'outsider': self.writer, 'staff': self.staff, 'team': self.member, 'lead': self.lead,
                  'platform admin': self.boss, 'overseer': overseer, 'water share': water,
                  'anonymous': AnonymousUser()}
        hidden_somewhere = False
        for name, person in people.items():
            for model, found in rows.items():
                with self.subTest(person=name, model=model.__name__), sealing.as_viewer(person):
                    seal = sealing.hidden_among(model, [pk for pk, _places in found])
                    # the treatments' seal has a second parent, the batch a medicine came with (HLT-2): none here has one
                    places = sealing.hidden_places(model, [place for _pk, each in found for place in each],
                                                   own=model is Treatment)
                    asked = {pk for pk, each in found if any(place in places for place in each)}
                    self.assertEqual(asked, seal)
                    hidden_somewhere |= bool(seal)
        self.assertTrue(hidden_somewhere)

    def test_a_seal_it_cannot_answer_raises_never_answers_shown(self):
        from farm.models import ProtocolAssignment, WaterMeasurement
        for model in (WaterMeasurement, ProtocolAssignment):
            with self.subTest(model=model.__name__), sealing.as_viewer(self.writer), self.assertRaises(ValueError):
                sealing.hidden_places(model, [(self.tank.pk, self.yesterday)])
        with sealing.as_viewer(self.writer), self.assertRaises(ValueError):
            sealing.hidden_places(Treatment, [(self.tank.pk, self.yesterday)], own=True)          # a span is asked as one


def build_pre_cell(cls):
    """X's fourth tank held fish before X: 1,000 of 100 g stocked ten days ago, 200 of them moved to T-05 nine days ago,
    both open days; then the tank was in X's cell from five days ago until yesterday. Today it is open again."""
    world.build_open(cls)
    world.build_sealed(cls, mixed=False)
    cls.held = make_unit('XQZ-4', cls.hall, max_density_kg_m3=D('1.5'))                 # 100 m³: 150 kg at most
    cls.spare = make_unit('T-05', cls.hall)
    cls.held_batch = stock_fish(cls.boss, cls.held, 1000, '100', days_ago=10, species=cls.salmon)
    stock_services.record_transfer(cls.boss, source=cls.held, batch=cls.held_batch,
                                   day=cls.today - timedelta(days=9), legs=[(cls.spare, 200)], reason='density')
    ReplicateUnit.objects.create(replicate=cls.replicates[1], unit=cls.held, from_on=cls.today - timedelta(days=5),
                                 until_on=cls.today - timedelta(days=1))
    rights = world.area_perms(actions=('view', 'add'), exclude_apps=('reports',))
    cls.writer = world.person('writer', *rights)
    cls.member = world.person('member', *rights, *world.EXPERIMENT_RIGHTS)
    Member.objects.create(experiment=cls.experiment, user=cls.member)


class LaterOperationInsideACellTests(TestCase):
    """`_explain`: a death found on an open day, seven days ago, leaves a death recorded inside the cell (three days ago)
    without its fish. The person outside X is refused without that death's day, unit or fish; X's team is told which."""

    @classmethod
    def setUpTestData(cls):
        build_pre_cell(cls)
        stock_services.record_mortality(cls.boss, unit=cls.held, batch=cls.held_batch,
                                        day=cls.today - timedelta(days=3), count=50, cause='disease')

    def died(self, user):
        return refused(user, lambda: stock_services.record_mortality(
            user, unit=self.held, batch=self.held_batch, day=self.today - timedelta(days=7), count=780,
            cause='disease'))

    def test_the_outsider_is_refused_with_nothing_of_the_later_death(self):
        self.assertEqual(self.died(self.writer), {NON_FIELD_ERRORS: [HIDDEN_OPERATION]})
        [said] = self.died(self.member)[NON_FIELD_ERRORS]
        self.assertIn('would be left without its fish: only 20 fish', said)


class LaterCapacityInsideACellTests(TestCase):
    """Step 5's questions: 100 fish moved back into the fourth tank seven days ago (an open day) leave it over its 150 kg
    three days ago, inside the cell, where X weighed them at 170 g (900 fish: 153 kg). The person outside X is asked
    without that day, the tank or the kilos, and may go on; X's team is asked with them."""

    @classmethod
    def setUpTestData(cls):
        build_pre_cell(cls)
        stock_services.record_weighing(cls.boss, unit=cls.held, batch=cls.held_batch,
                                       day=cls.today - timedelta(days=3), avg_weight_g=D('170'))

    def moved(self, user, **fields):
        return stock_services.record_transfer(user, source=self.spare, batch=self.held_batch,
                                              day=self.today - timedelta(days=7), legs=[(self.held, 100)],
                                              reason='density', **fields)

    def test_the_outsider_is_asked_with_nothing_of_the_day(self):
        self.assertEqual(refused(self.writer, lambda: self.moved(self.writer)), {'over_capacity_ack': [HIDDEN_CAPACITY]})
        [said] = refused(self.member, lambda: self.moved(self.member))['over_capacity_ack']
        self.assertIn('XQZ-4 would hold', said)
        self.assertTrue(self.moved(self.writer, ack=True).over_capacity_ack)

