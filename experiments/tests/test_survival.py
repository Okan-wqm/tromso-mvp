"""A replicate's survival on the Overview (`read._survive`, EXP-2 and EXP-10): the product, day by day, of the share of the
fish there that were not lost, with fish that come in and leave alive. Every expected figure is worked out by hand here,
as a fraction, never by the code. The world is test_overview's: four tanks of 1,000 fish on day 0, 20 days ago, and 20 dead
in T-01 on day 15."""
from decimal import Decimal

from django.urls import reverse

from farm.stock import read as stock_read, services as stock_services

from .. import read
from ..models import Experiment, ReplicateUnit
from .test_deviations import DeviationCase
from .test_overview import read_batch
from .test_start import StartTestCase


def percent(top, bottom):
    return Decimal(100 * top) / Decimal(bottom)


class SurvivalOfFishThatMoveTests(DeviationCase):
    def fate(self, row):
        return row.died, row.culled, row.missing, row.came_in, row.left_alive

    def correct(self, tank, batch, change, days_ago):
        return stock_services.record_count_correction(self.user, unit=tank, batch=batch, day=self.day(days_ago),
                                                      count_delta=change, reason='Counted again')

    def test_while_no_fish_move_it_is_the_plain_share_of_the_first_days_fish(self):
        self.assertEqual((self.row().survival, self.fate(self.row())), (Decimal(98), (20, 0, 0, 0, 0)))
        self.assertEqual((self.row(2).survival, self.fate(self.row(2))), (Decimal(100), (0, 0, 0, 0, 0)))
        self.assertEqual((self.row().losses, self.row().moves, self.row(2).losses), ('20 died', '', ''))

    def test_fish_that_came_in_and_died_never_take_it_below_zero(self):
        """980 of 1,000 lived on day 15; 2,000 came in the day after; 1,500 of the 2,980 there died on day 18. It read -52 %."""
        self.stock(self.tanks[4], count=3000, weight='50', days_ago=10)
        other = read_batch(self.tanks[4])
        self.move(self.tanks[4], other, self.tanks[0], 2000, 4)
        self.mortality(other, 1500, days_ago=2, unit=self.tanks[0])
        row = self.row()
        self.assertAlmostEqual(row.survival, percent(980 * 1480, 1000 * 2980), 20)                          # 48.7 %
        self.assertEqual(self.fate(row), (1520, 0, 0, 2000, 0))
        self.assertEqual((row.losses, row.moves), ('1,520 died', '2,000 fish came in'))

    def test_fish_of_another_replicate_count_where_they_are(self):
        """900 of T-02's fish go to T-01, where 850 of the 1,880 there die: 13 % was read, of fish that were at 98 %."""
        self.move(self.tanks[1], self.batches[1], self.tanks[0], 900, 4)
        self.mortality(self.batches[1], 850, days_ago=2, unit=self.tanks[0])
        self.assertAlmostEqual(self.row().survival, percent(980 * 1030, 1000 * 1880), 20)                   # 53.7 %
        self.assertEqual((self.row(2).survival, self.fate(self.row(2))), (Decimal(100), (0, 0, 0, 0, 900)))
        self.assertEqual(self.row(2).moves, '900 fish left alive')

    def test_fish_that_left_alive_are_not_counted_as_alive_to_the_end(self):
        """900 of 1,000 leave the trial and the last 100 all die: 90 % was read of a tank whose fish are all dead."""
        self.move(self.tanks[1], self.batches[1], self.tanks[6], 900, 4)
        self.mortality(self.batches[1], 100, days_ago=2, unit=self.tanks[1])
        self.assertEqual((self.row(2).survival, self.fate(self.row(2))), (Decimal(0), (100, 0, 0, 0, 900)))

    def test_nor_are_they_counted_as_dead(self):
        self.move(self.tanks[0], self.batches[0], self.tanks[6], 980, 4)
        self.assertEqual((self.row().survival, self.fate(self.row())), (Decimal(98), (20, 0, 0, 0, 980)))

    def test_a_batch_that_came_in_and_died_on_one_day_is_not_missed(self):
        batch = self.stock(self.tanks[1], count=100, weight='60', days_ago=4)
        self.mortality(batch, 100, days_ago=4, unit=self.tanks[1])
        self.assertAlmostEqual(self.row(2).survival, percent(1000, 1100), 20)
        self.assertEqual(self.fate(self.row(2)), (100, 0, 0, 100, 0))

    def test_culled_and_missing_fish_are_losses_and_each_is_said(self):
        """D-2: a fish culled at its humane endpoint is lost to the trial, as a dead one is, and is told apart from it."""
        stock_services.record_cull(self.user, unit=self.tanks[0], batch=self.batches[0], day=self.day(3), count=30,
                                   reason='sick')
        self.correct(self.tanks[0], self.batches[0], -10, 2)
        row = self.row()
        self.assertEqual((row.survival, self.fate(row)), (Decimal(94), (20, 30, 10, 0, 0)))
        self.assertEqual(row.losses, '20 died, 30 culled, 10 missing')

    def sample(self, tank, batch, count, days_ago, reason='sampling'):
        return stock_services.record_cull(self.user, unit=tank, batch=batch, day=self.day(days_ago), count=count,
                                          reason=reason)

    def test_fish_taken_as_samples_leave_alive_and_the_stock_says_the_same(self):
        """100 fish on day 0, 10 taken as samples on day 5, 9 dead on day 10: 81 of the 90 left live, 90 %. It read 81 %
        (19 of 100 lost), and the stock's own 91 % (9 of 100). Culled for any other reason they are lost, as before."""
        tank = self.tanks[7]
        batch = self.stock(tank, count=100, weight='50', days_ago=20)
        other = self.experiment('Samples', starts_on=self.first)
        self.placement(self.replicate(self.group(other, 'A'), 1), tank, first=-20)
        self.running(other)

        def said():
            [row] = read.overview(other)
            stock = stock_read.stock_of([tank])[tank.pk]
            return (row.survival, row.losses, row.moves), (stock.survival, stock.shares[0].batch_survival, stock.losses)
        taken = self.sample(tank, batch, 10, 15)
        self.assertEqual(said(), ((100, '', '10 taken as samples'), (100, 100, 10)))
        self.mortality(batch, 9, days_ago=10, unit=tank)
        self.assertEqual(said(), ((90, '9 died', '10 taken as samples'), (90, 90, 19)))
        page = self.client.get(reverse('experiments:experiment_detail', args=[other.pk]))
        self.assertContains(page, '90.0 %<span class="row-sub">9 died</span><span class="row-sub">10 taken as samples</span>')
        stock_services.void(self.user, taken, 'Another reason')
        self.sample(tank, batch, 10, 15, reason='sick')
        self.assertEqual(said(), ((81, '9 died, 10 culled', ''), (91, 91, 19)))

    def test_a_sample_moves_nothing_whatever_died_before_it(self):
        """T-01: 20 of 1,000 dead on day 15 (98 %); 98 of the 980 taken on day 17; 9 of the 882 left dead on day 18."""
        self.sample(self.tanks[0], self.batches[0], 98, 3)
        self.assertEqual((self.row().survival, self.fate(self.row()), self.row().sampled), (98, (20, 0, 0, 0, 0), 98))
        self.mortality(self.batches[0], 9, days_ago=2, unit=self.tanks[0])
        self.assertAlmostEqual(self.row().survival, percent(980 * 873, 1000 * 882), 20)                     # 97 %
        self.assertAlmostEqual(stock_read.stock_of([self.tanks[0]])[self.tanks[0].pk].survival, self.row().survival, 20)

    def test_a_recount_that_puts_back_what_an_earlier_one_took_leaves_nothing_lost(self):
        tank, batch = self.tanks[1], self.batches[1]
        self.correct(tank, batch, -50, 8)
        self.assertEqual(self.row(2).survival, Decimal(95))
        self.correct(tank, batch, 20, 6)                                    # 30 still missing, since the first count
        self.assertEqual((self.row(2).survival, self.row(2).missing), (Decimal(97), 30))
        self.correct(tank, batch, 30, 4)
        self.assertEqual((self.row(2).survival, self.fate(self.row(2))), (Decimal(100), (0, 0, 0, 0, 0)))
        self.correct(tank, batch, 10, 3)                                    # fish nobody knew of: there from the day found
        self.mortality(batch, 101, days_ago=2, unit=tank)
        self.assertEqual((self.row(2).survival, self.row(2).came_in), (Decimal(90), 10))

    def test_the_fish_of_a_replaced_tank_neither_came_in_nor_left(self):
        for old, new, batch, number, days_ago in ((self.tanks[1], self.tanks[5], self.batches[1], 2, 4),
                                                  (self.tanks[0], self.tanks[4], self.batches[0], 1, 5)):
            # moved on the new tank's first day, and on the old one's last
            with self.subTest(days_ago=days_ago):
                placed = ReplicateUnit.objects.get(unit=old)
                ReplicateUnit.objects.filter(pk=placed.pk).update(until_on=self.day(5))
                ReplicateUnit.objects.create(replicate=placed.replicate, unit=new, from_on=self.day(4), until_on=self.end)
                self.move(old, batch, new, 1000 if number == 2 else 900, days_ago)
                self.mortality(batch, 100, days_ago=2, unit=new)
        self.assertEqual((self.row(2).survival, self.fate(self.row(2))), (Decimal(90), (100, 0, 0, 0, 0)))
        # 80 fish stayed behind in T-01, which had left: gone alive; its 20 deaths were on its last day, the trial's
        self.assertAlmostEqual(self.row().survival, percent(980 * 800, 1000 * 900), 20)
        self.assertEqual(self.fate(self.row()), (120, 0, 0, 0, 80))

    def test_a_trial_that_is_over_says_no_fish_left(self):
        ReplicateUnit.objects.filter(replicate__group__experiment=self.trial).update(until_on=self.day(3))
        self.assertEqual((self.row().survival, self.fate(self.row())), (Decimal(98), (20, 0, 0, 0, 0)))

    def test_a_replicate_whose_tank_never_had_fish_says_so(self):
        other = self.experiment('Empty', starts_on=self.first)
        self.placement(self.replicate(self.group(other, 'A'), 1), self.tanks[7], first=-20)
        [row] = read.overview(self.running(other))
        self.assertEqual((row.survival, row.no_survival),
                         (None, 'No fish of the species have been in its tanks on their days.'))

    def test_the_page_says_it_and_the_gain_in_both_looks(self):
        """EXP-11: "Biomass gain" may be the primary endpoint, and no page showed it: 50 kg to 70 kg in T-01."""
        url = reverse('experiments:experiment_detail', args=[self.trial.pk])
        self.move(self.tanks[1], self.batches[1], self.tanks[6], 1, 4)
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                page = self.client.get(url, {'ui': look})
                self.assertContains(page, '98.0 %<span class="row-sub">20 died</span>')
                self.assertContains(page, '100.0 %<span class="row-sub">1 fish left alive</span>')
                self.assertContains(page, 'Biomass gain</abbr>')
                self.assertContains(page, '<td class="num">20 kg</td>', html=True)
                self.assertContains(page, 'title="Not weighed since the fish came in.">–</td>')
        self.assertEqual((self.row().gain_kg, self.row(1, 'High feed').gain_kg), (Decimal(20), None))


class SurvivalBeforeDayZeroTests(StartTestCase):
    """EXP-10: a trial started ahead of its day 0 read 100 % while fish of its tanks died."""

    days_ago = -6

    def stock(self, unit=None, days_ago=10, **fields):
        return super().stock(unit, days_ago=max(days_ago, 0), **fields)            # stocked today, day 0 to come

    def test_there_is_none_and_the_page_says_why(self):
        self.start()
        self.mortality(self.batches[0], 400, days_ago=0, unit=self.tanks[0])
        trial = Experiment.objects.get(pk=self.trial.pk)
        self.assertEqual({(row.survival, row.no_survival, row.died) for row in read.overview(trial)},
                         {(None, 'Its first day has not come yet.', 0)})
        # on its first day it is the fish at the end of that day, all there
        self.assertEqual({row.survival for row in read.overview(trial, self.first)}, {Decimal(100)})
