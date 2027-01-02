"""A weighing that cannot be true is asked about, and how few fish were weighed is said wherever the weight is used (farm/stock/
unusual.py `_too_grown` and `_few`, farm/stock/sampled.py): three fish of 150 gave "average 5,800.00 g", 1,800 g more than five days
before, on 59 kg of feed, and the ration, the density and the doses went by it."""
from decimal import Decimal

from django.test import SimpleTestCase
from django.urls import reverse

from core import platform
from core.models import PlatformSettings
from farm.feeding import read as feeding_read, services as feeding_services
from farm.models import Feed

from ..stock import read, sampled, services
from ..templatetags.stock import last_weighed_said, weighed_said
from .helpers import role
from .test_feeding import FEEDING_KEEPER
from .test_stock_unusual import UnusualCase


class OffByChanceTests(SimpleTestCase):
    def test_students_t_is_the_tables(self):
        for freedom, t in ((1, 12.706), (2, 4.303), (3, 3.182), (4, 2.776), (9, 2.262), (29, 2.045), (99, 1.984)):
            self.assertAlmostEqual(sampled.student_t(freedom), t, delta=0.005)


class WeighingCase(UnusualCase):
    def setUp(self):
        super().setUp()
        self.user.groups.add(role('Feeding keeper', *FEEDING_KEEPER))
        self.feed = Feed.objects.create(name='Grower 9', code='GR-9', feed_type='grower', pellet_size_mm=Decimal(9))

    def fed(self, kilos, days_ago, unit=None):
        return feeding_services.record_feeding(self.user, unit=unit or self.t1, day=self.day(days_ago), feed=self.feed,
                                               amount_kg=Decimal(kilos), ack=True)

    def weigh(self, days_ago=1, unit=None, **fields):
        return services.record_weighing(self.user, unit=unit or self.t1, batch=self.batch, day=self.day(days_ago), **fields)

    def share(self, unit=None):
        unit = unit or self.t1
        return read.stock_of([unit])[unit.pk].shares[0]


class TooGrownTests(WeighingCase):
    """1,000 fish of 100 g in T-01 since ten days: 100 kg."""

    def test_growth_no_feed_can_give_is_asked_about(self):
        self.fed(10, 5)                 # 20 kg of growth at the most: 120 g, and 9 % for chance
        [said], url, data = self.asked('weighing', avg_weight_g='145')
        self.assertIn(f'{self.batch.code} in T-01 averaged 100.0 g (as stocked on {services.shown_date(self.day(10))}). With the 10 kg '
                      'recorded as fed to them since, they can average 131.0 g at most on', said)
        self.assertIn('and 145.0 g was entered', said)
        self.assertGoesOn(url, data, 'they can average 131.0 g at most')
        self.assertSaved('weighing', avg_weight_g='145')        # the weight now: nothing grew since

    def test_growth_the_feed_can_give_is_not(self):
        self.fed(10, 5)
        self.assertSaved('weighing', avg_weight_g='130')

    def test_the_feed_of_the_day_counts_and_that_before_the_weight_does_not(self):
        self.fed(40, 8)
        self.weigh(5, avg_weight_g=Decimal(100))
        [said], *_rest = self.asked('weighing', avg_weight_g='140')
        self.assertIn('With the 0.00 kg recorded as fed to them since', said)
        self.fed(20, 1)
        self.assertSaved('weighing', avg_weight_g='140')

    def test_the_least_feed_is_the_farms(self):
        self.fed(10, 5)
        PlatformSettings.objects.update(least_feed_per_growth=Decimal('0.25'))
        self.assertSaved('weighing', avg_weight_g='145')

    def test_the_feed_goes_with_the_fish_it_was_given_to(self):
        """Half the fish moved on: half the feed is theirs, so what stayed cannot have grown by all of it."""
        self.fed(20, 6)
        services.record_transfer(self.user, source=self.t1, batch=self.batch, day=self.day(4), legs=[(self.t2, 500)],
                                 reason='density', ack=True)
        for unit in (self.t1, self.t2):
            [day] = feeding_read.estimated([unit.pk], [(unit.pk, self.day(1))]).days.values()
            self.assertEqual(day.shares[0].eaten_kg, 10)

    def test_a_grading_of_all_the_fish_is_asked_about_too(self):
        lots = self.rows({'unit': self.t2.pk, 'count': '500', 'avg_weight_g': '150'})
        [said], *_rest = self.asked('grading', remainder_avg_weight_g='130', **lots)
        self.assertIn('and 140.0 g was entered', said)


class FewFishTests(WeighingCase):
    def test_a_sample_of_fewer_than_the_farms_least_is_asked_about_with_how_far_it_may_be_off(self):
        [said], url, data = self.asked('weighing', sample_count='3', sample_weight_kg='0.3')
        self.assertEqual(said, f'Only 3 of the 1,000 fish of {self.batch.code} in T-01 were weighed on '
                               f'{services.shown_date(self.day(1))}. Where weights spread by 25 %, the average of so few is up to 62 % off '
                               'by chance, and their ration, density and doses of medicine go by it. Weigh at least 30.')
        self.assertGoesOn(url, data, 'Only 3 of the 1,000 fish')
        [said], *_rest = self.asked('weighing', sample_count='1', sample_weight_kg='0.1')
        self.assertIn('One fish does not say what they average', said)

    def test_the_least_number_and_the_spread_are_the_farms(self):
        PlatformSettings.objects.update(least_weighed_fish=10, weight_spread_percent=40)
        self.assertSaved('weighing', sample_count='10', sample_weight_kg='1')
        [said], *_rest = self.asked('weighing', sample_count='9', sample_weight_kg='0.9')
        self.assertIn('Where weights spread by 40 %, the average of so few is up to 31 % off', said)

    def test_every_fish_of_a_small_group_weighed_is_no_sample(self):
        small = self.stock(self.t2, count=8, weight='100', days_ago=10)
        answer = self.client.post(reverse('farm:stock_weighing', args=[self.t2.pk]),
                                  self.data(batch=str(small.pk), sample_count='8', sample_weight_kg='0.8'),
                                  headers={'X-Modal': '1'})
        self.assertEqual(answer.status_code, 204, answer.context and answer.context['form'].errors)
        self.assertIn(', 8 fish weighed', weighed_said(self.share(self.t2)))

    def test_the_settings_are_on_the_platform_page(self):
        self.user.is_superuser = self.user.is_staff = True
        self.user.save()
        page = self.client.get(reverse('core:platformsettings_edit', args=[PlatformSettings.get().pk]))
        for name in ('least_weighed_fish', 'weight_spread_percent', 'least_feed_per_growth'):
            self.assertContains(page, f'name="{name}"')
        self.assertEqual((platform.least_weighed_fish(), platform.weight_spread_percent(), platform.least_feed_per_growth()),
                         (30, 25, Decimal('0.50')))


class SaidWhereUsedTests(WeighingCase):
    def test_the_sample_stands_beside_the_weight(self):
        self.weigh(3, sample_count=50, sample_weight_kg=Decimal(5))
        on = services.shown_date(self.day(3))
        self.assertEqual(weighed_said(self.share()), f'weighed {on}, 50 fish weighed')
        self.weigh(2, sample_count=3, sample_weight_kg=Decimal('0.3'))
        on = services.shown_date(self.day(2))
        said = f'{on}, only 3 fish weighed, ±62 %'
        self.assertEqual((weighed_said(self.share()), last_weighed_said(read.stock_of([self.t1])[self.t1.pk])), (f'weighed {said}', said))
        self.assertContains(self.client.get(reverse('farm:production_units'), {'unit': self.t1.pk}), f'weighed {said}')
        self.weigh(1, avg_weight_g=Decimal(100))          # only the average is known: no number is made up
        self.assertEqual(weighed_said(self.share()), f'weighed {services.shown_date(self.day(1))}')

    def test_it_goes_with_fish_that_are_moved(self):
        self.weigh(3, sample_count=3, sample_weight_kg=Decimal('0.3'))
        services.record_transfer(self.user, source=self.t1, batch=self.batch, day=self.day(2), legs=[(self.t2, 1000)],
                                 reason='density', ack=True)
        self.assertIn('only 3 fish weighed', weighed_said(self.share(self.t2)))

    def test_a_question_that_goes_by_the_weight_says_it(self):
        self.weigh(3, sample_count=3, sample_weight_kg=Decimal('0.3'))
        on = services.shown_date(self.day(3))
        [day] = feeding_read.estimated([self.t1.pk], [(self.t1.pk, self.day(1))]).days.values()
        self.assertEqual(feeding_read.anchor_of(day.shares), f'the weighing of only 3 fish (±62 %) on {on}')
        self.weigh(2, sample_count=40, sample_weight_kg=Decimal(4))
        [day] = feeding_read.estimated([self.t1.pk], [(self.t1.pk, self.day(1))]).days.values()
        self.assertEqual(feeding_read.anchor_of(day.shares), f'the weighing of 40 fish on {services.shown_date(self.day(2))}')
