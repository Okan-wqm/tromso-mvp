"""core-fixes-6a-2 B2 (REVIEW-1 of core-fixes-6a, M3): the withdrawal guard's sentences about other records were not judged
by the seal. Its facts are worked out as the system (they hold fish for everyone), and then:

- a harvest already recorded that a write brings inside a withdrawal (HarvestInside, and `through`: how a withdrawal of
  another batch holds the fish harvested) was said with its day, unit, batch, fish and facility, also a harvest inside
  a cell the person may not read;
- the lots a change frees (Released) or holds again (HeldAgain) were looked up through the sealed managers as the
  person: a lot in a tank hidden today raised KeyError, a 500 (a person outside X changing a medicine's withdrawal
  that frees X's fish in its running cell), and said, the tank's code.

Now a harvest the person may not read is said without its day, unit, batch or fish ("A harvest in confidential work
that is not shared with you lies inside this withdrawal …"), a unit or a batch they may not see is not named (`_shown`),
and the lots are read as stored. Each sentence kind is asked as the person outside X and as X's member (who is told
everything), in the person's reading context (world.as_person) or through the pages."""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

from django.urls import reverse

from core import sealing
from farm.handling import check
from farm.health import services as health_services, withdrawal
from farm.models import StockMovement
from farm.stock import services as stock_services
from farm.tests.helpers import rows_data

from . import world
from .test_withdrawal_words_stored import COURSE, StoredWordsWorld

D = Decimal
HIDDEN_HARVEST = 'A harvest in confidential work that is not shared with you lies inside this withdrawal'


class ReleasedTests(StoredWordsWorld):
    """A person outside X gives Salmosan vet. a withdrawal of 1 day (it had none): the held fish are freed sooner,
    among them X's own fish in its running cell's first tank."""

    def asked(self, user):
        response = self.client_of(user).post(reverse('farm:medicine_withdrawals', args=[self.medicine.pk]), rows_data(
            'withdrawals', [{'species': '', 'degree_days': '', 'days': '1', 'basis': 'label', 'safety_margin_pct': '', 'note': ''}],
            record=self.medicine))
        self.assertNotEqual(response.status_code, 500, 'a lot in a tank hidden today is looked up as stored')
        self.assertEqual(response.status_code, 422)
        return response.content.decode()

    def test_the_outsider_is_asked_without_a_500_and_without_the_hidden_tank(self):
        said = self.asked(self.outsider)
        self.assertIn(f'{self.sealed_batch.code} in a restricted unit is held', said)
        for hidden in (self.cell_tank.code, COURSE):
            self.assertNotIn(hidden, said)
        inside = self.asked(self.member)
        self.assertIn(f'{self.sealed_batch.code} in {self.cell_tank.code} is held', inside)
        self.assertIn(COURSE, inside)


class HarvestInsideTests(StoredWordsWorld):
    """X harvested 10 of the open batch's fish yesterday from its third tank, inside the cell (100 of them were moved in
    two days ago). Today a course is entered on T-01 dated three days ago, where those fish were before: its withdrawal
    holds them where they went, so X's harvest lies inside it, and the guard asks about it."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.third = cls.sealed_tanks[2]
        cls.yesterday = cls.today - timedelta(days=1)
        cls.inside_harvest = stock_services.record_harvest(
            cls.boss, unit=cls.third, batch=cls.open_batch, day=cls.yesterday, count=10, measured_weight_kg=D('1'),
            facility=cls.facility,
            handling_ack=check.assess('harvest', cls.third, cls.yesterday, cls.open_batch).fingerprint)

    def asked(self, user):
        day = self.today - timedelta(days=3)
        with world.as_person(user):
            seen = health_services.handling([self.open_tank], day, 'bath', self.medicine, 'sea_lice').fingerprint
            with self.assertRaises(withdrawal.WithdrawalChanged) as caught:
                health_services.record_treatment(user, units=[self.open_tank], method='bath', reason='sea_lice',
                                                 start_date=day, end_date=day, medicine=self.medicine,
                                                 handling_ack=seen)
            return ' '.join(caught.exception.change.messages())

    def test_a_harvest_the_outsider_may_not_read_is_said_without_its_day_unit_or_fish(self):
        said = self.asked(self.outsider)
        self.assertIn(HIDDEN_HARVEST, said)
        for hidden in (self.third.code, 'Harvest of', '10 fish'):
            self.assertNotIn(hidden, said)
        inside = self.asked(self.member)
        self.assertIn(f'from {self.third.code} ({self.open_batch.code}, 10 fish', inside)
        self.assertNotIn(HIDDEN_HARVEST, inside)

    def test_whether_a_hidden_harvest_went_to_food_is_not_told_apart(self):
        """Recorded as destroyed, it says to who may not read it what one for food says, and who can tell them which."""
        stock_services.record_harvest(
            self.boss, unit=self.third, batch=self.open_batch, day=self.yesterday, count=10, measured_weight_kg=D('1'),
            purpose='destruction', loss_reason='sick',
            handling_ack=check.assess('harvest', self.third, self.yesterday, self.open_batch).fingerprint)
        said = self.asked(self.outsider)
        ending = ('medicated fish may have gone to food. Those who may read that work can see whether they did.')
        self.assertEqual((said.count(HIDDEN_HARVEST), said.count(ending)), (2, 2))
        self.assertNotIn('not for food', said)
        inside = self.asked(self.member)
        self.assertEqual([inside.count(each) for each in (ending, 'medicated fish may have gone to food.',
                                                          'It is recorded as “Destroyed, not for food”.')], [0, 1, 1])

    def test_how_another_batchs_withdrawal_holds_the_fish_names_no_unit_it_may_not_see(self):
        """`through`: the fish harvested shared a unit with X's held fish before; that unit is X's first tank."""
        with sealing.system('a test: a harvest line of the open tank, X\'s hold'):
            line = StockMovement.objects.select_related('operation', 'unit', 'batch').filter(
                unit=self.open_tank, batch=self.open_batch).order_by('pk').first()
            hold = next(each for each in withdrawal.of_units([self.cell_tank])[self.cell_tank.pk]
                        if each.batch_id == self.sealed_batch.pk)
        shared = replace(hold, via_unit=self.cell_tank.code, via_batch=self.sealed_batch.code)
        inside = withdrawal.HarvestInside(line, hold.withdrawal, self.sealed_batch, shared)
        with world.as_person(self.outsider):
            said = inside.message()
        self.assertIn(self.sealed_batch.code, said)
        self.assertNotIn(self.cell_tank.code, said)
        with world.as_person(self.member):
            self.assertIn(self.cell_tank.code, inside.message())


class HeldAgainTests(StoredWordsWorld):
    def test_a_lot_held_again_in_a_tank_hidden_today_is_read_as_stored_and_not_named(self):
        with sealing.system('a test: X\'s hold in its first tank'):
            hold = next(each for each in withdrawal.of_units([self.cell_tank])[self.cell_tank.pk]
                        if each.batch_id == self.sealed_batch.pk)
        lot = (self.cell_tank.pk, self.sealed_batch.pk)
        before = withdrawal.Snapshot({}, {})
        after = withdrawal.Snapshot({}, {lot: [hold]}, stocked=frozenset({lot}))

        def said(user):
            with world.as_person(user):
                try:
                    found = withdrawal._held_again(before, after)
                except KeyError as error:
                    self.fail(f'the lot was looked up through the sealed manager, as the person: KeyError {error}')
                return ' '.join(each.message() for each in found)
        outside = said(self.outsider)
        self.assertIn(f'{self.sealed_batch.code} in a restricted unit is not held today', outside)
        for hidden in (self.cell_tank.code, COURSE):
            self.assertNotIn(hidden, outside)
        self.assertIn(f'{self.sealed_batch.code} in {self.cell_tank.code} is not held today', said(self.member))
