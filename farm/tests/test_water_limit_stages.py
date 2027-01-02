"""Water limits by life stage (farm/water/evaluate.py `Limits.judging`; the science audit of 2027-01-01, finding 3: eggs at 10 °C read
"OK" by the limits of the grown fish, which die of it). A row for a stage wins over the species' own row for the fish of that stage: eggs
and alevins by what the batch was stocked as, until its first feeding; fry and older by their weight. Where several stages can be in a
unit every one counts, the strictest decides; a stage without a row is judged by the species' own, and for eggs and alevins that is said."""
from datetime import timedelta
from decimal import Decimal as D

from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.test import SimpleTestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from alarms import engine
from alarms.tests import farm_alarms, ran_clean
from core import platform
from config import company, company_props, control
from core.models import AuditLog
from sensors.read import bands_of

from ..feeding import services as feeding
from ..models import Feed, WaterLimit
from ..stock import services as stock
from ..water import effect, parameters, read, starts
from ..water.evaluate import EGGS_ALEVINS, Exposure, Limits, Status
from .helpers import role, stock_fish
from .test_stock import make_unit
from .test_water import WaterTestCase

TEMP, O2, O2_PCT, CO2 = 'temperature_c', 'oxygen_mg_l', 'oxygen_saturation_pct', 'co2_mg_l'


def row(species=1, parameter=TEMP, water_type='any', stage='', low=None, high=None, **bounds):
    return WaterLimit(species_id=species, parameter=parameter, water_type=water_type, stage=stage,
                      min_weight_g=None if low is None else D(low), max_weight_g=None if high is None else D(high),
                      **{name: D(str(value)) for name, value in bounds.items()})


class WhichRowTests(SimpleTestCase):
    """The rule alone: which rows judge which fish."""

    def setUp(self):
        self.own = row(critical_high=18)
        self.eggs, self.alevins = row(stage='eggs', critical_high=8), row(stage='alevins', critical_high=10)
        self.fry = row(stage='fry', low='0.2', high=5, critical_high=14)
        self.parr = row(stage='parr', low=5, high=50, critical_high=16)
        self.limits = Limits([self.own, self.eggs, self.alevins, self.fry, self.parr])

    def rows(self, *args, limits=None, water='freshwater', **kwargs):
        return (limits or self.limits).judging(TEMP, Exposure(1, water, *args, **kwargs))

    def test_eggs_and_alevins_have_their_own(self):
        self.assertEqual(self.rows(young=('eggs', 'alevins')), [self.eggs, self.alevins])    # stocked as eggs: hatched or not, not known
        self.assertEqual(self.rows(young=('alevins',)), [self.alevins])

    def test_the_weight_decides_from_the_lower_up_to_the_upper(self):
        for grams, expected in (('0.2', self.fry), ('4.99', self.fry), ('5', self.parr), ('50', self.own), ('0.1', self.own)):
            with self.subTest(grams):
                self.assertEqual(self.rows(least=D(grams), most=D(grams)), [expected])

    def test_an_unknown_weight_is_judged_by_every_row(self):
        self.assertEqual(self.rows(), [self.fry, self.parr, self.own])

    def test_an_old_weight_is_a_least_one(self):
        """Fish grow: weighed at 20 g long ago, they may be past the parr's 50 g."""
        self.assertEqual(self.rows(least=D(20)), [self.parr, self.own])
        ongrowing = row(stage='ongrowing', low=50, critical_high=17)
        whole = Limits([self.own, self.fry, self.parr, ongrowing])
        self.assertEqual(self.rows(least=D(20), limits=whole), [self.parr, ongrowing])       # the rows cover every weight from 20 g on

    def test_overlapping_ranges_all_count(self):
        smolt = row(stage='smolt', low=40, high=1000, critical_high=15)
        self.assertEqual(self.rows(least=D(45), most=D(45), limits=Limits([self.own, self.parr, smolt])), [self.parr, smolt])

    def test_the_water_type_wins_within_a_stage(self):
        fresh = row(stage='eggs', water_type='freshwater', critical_high=7)
        limits = Limits([self.own, self.eggs, self.alevins, fresh])
        self.assertEqual(self.rows(young=('eggs', 'alevins'), limits=limits), [fresh, self.alevins])
        self.assertEqual(self.rows(young=('eggs', 'alevins'), limits=limits, water='brackish'), [self.eggs, self.alevins])

    def test_a_stage_without_a_row_has_the_species_own(self):
        limits = Limits([self.own, self.eggs])
        young = Exposure(1, 'freshwater', young=EGGS_ALEVINS)
        self.assertEqual(limits.judging(TEMP, young), [self.eggs, self.own])
        self.assertEqual(limits.borrowed(TEMP, [young]), ('alevins',))
        self.assertFalse(self.limits.borrowed(TEMP, [young]))
        self.assertFalse(limits.borrowed(TEMP, [Exposure(1, 'freshwater', least=D(3), most=D(3))]))      # grown fish: nothing to say
        self.assertEqual(Limits([self.parr]).uncovered(TEMP, [young]), (1,))

    def test_the_row_for_any_water_judges_the_weights_the_water_types_row_is_not_for(self):
        """The check of 2027-01-02, 6: fry up to 2 g have a row for fresh water, fish of 3 g were judged by the species' own 18."""
        fresh = row(stage='fry', water_type='freshwater', high=2, critical_high=13)
        limits = Limits([self.own, self.fry, self.parr, fresh])
        for least, most, expected in (('3', '3', [self.fry]), ('1', '1', [fresh]), ('2', '2', [self.fry]), ('1', '4', [self.fry, fresh]),
                                      ('1', None, [self.fry, fresh, self.parr, self.own]), ('0.1', '0.1', [fresh])):
            with self.subTest(least, most=most):
                found = self.rows(least=D(least), most=None if most is None else D(most), limits=limits)
                self.assertCountEqual(found, expected)
        whole = row(stage='fry', water_type='freshwater', low='0.2', high=5, critical_high=15)
        self.assertEqual(self.rows(least=D(1), limits=Limits([self.fry, whole])), [whole])              # it is for each of its weights

    def test_a_row_of_the_stage_in_the_other_oxygen_unit_leaves_the_species_own_out(self):
        own, eggs = row(parameter=O2, critical_low=9), row(parameter=O2_PCT, stage='eggs', critical_low=60)
        fry = row(parameter=O2_PCT, stage='fry', high=5, critical_low=70)
        limits = Limits([own, eggs, fry])
        young = Exposure(1, 'freshwater', young=EGGS_ALEVINS)
        self.assertEqual((limits.judging(O2, young), limits.judging(O2_PCT, young)), ([own], [eggs]))   # the alevins have none
        self.assertEqual(limits.borrowed(O2, [young]), ('alevins',))
        for fish, expected in ((Exposure(1, 'freshwater', young=('eggs',)), []), (Exposure(1, 'freshwater', least=D(3), most=D(3)), []),
                               (Exposure(1, 'freshwater', least=D(6), most=D(6)), [own])):
            with self.subTest(fish):
                self.assertEqual(limits.judging(O2, fish), expected)


class StageCase(WaterTestCase):
    def setUp(self):
        super().setUp()
        self.own = self.limit(TEMP, warning_high=16, critical_high=18)

    def staged(self, stage, parameter=TEMP, low=None, high=None, **bounds):
        return WaterLimit.objects.create(**{name: getattr(row(stage=stage, parameter=parameter, low=low, high=high, **bounds), name)
                                            for name in ('parameter', 'water_type', 'stage', 'min_weight_g', 'max_weight_g',
                                                         'critical_low', 'warning_low', 'warning_high', 'critical_high')},
                                         species=self.salmon)

    def eggs(self, unit=None, days_ago=10, **fields):
        return stock_fish(self.user, unit or self.t1, 20000, '0.15', days_ago, species=self.salmon,
                          **{'input_stage': 'eggs', **fields})

    def move(self, batch, source, target, count, days_ago):
        stock.record_transfer(self.user, source=source, batch=batch, day=self.now.date() - timedelta(days=days_ago),
                              legs=[(target, count)], reason='density')

    def feed(self, unit=None, days_ago=0):
        if not self.user.groups.filter(name='Feeder').exists():
            self.user.groups.add(role('Feeder', 'add_feedingrecord'))
        feed = Feed.objects.first() or Feed.objects.create(name='Starter 1', code='ST-1', feed_type='starter')
        day = self.now.date() - timedelta(days=days_ago)
        return feeding.record_feeding(self.user, unit=unit or self.t1, day=day, feed=feed, amount_kg=D('0.05'), ack=True)

    def status(self, code=TEMP, unit=None):
        return self.unit_water(unit).get(code).judged


class EggsTests(StageCase):
    def test_eggs_are_judged_by_their_own_limit(self):
        """The finding: eggs at 10 °C read OK, by a limit of 18 °C."""
        self.eggs()
        self.sample(temperature_c=10)
        self.assertEqual(self.status(), Status.OK)
        self.staged('eggs', warning_high=8, critical_high='9.5')
        water = self.unit_water()
        self.assertEqual((water.status, self.status()), (Status.CRITICAL, Status.CRITICAL))

    def test_that_the_species_limit_stands_in_is_said(self):
        self.eggs()
        for stage in ('', 'eggs', 'alevins'):
            self.staged(stage, O2, critical_low=6)
        self.sample(temperature_c=10, oxygen_mg_l=9)
        said = ('Eggs or alevins in the unit: Temperature (°C) judged by the limits of grown fish. No limit is set for: Eggs, Alevins (yolk sac). '
                'They need limits of their own: ask your vet.')
        self.assertEqual(self.unit_water().why_borrowed, [said])
        self.assertEqual(self.unit_water().said, 'OK, by the limits of grown fish')
        for look in ('classic', 'next'):
            for name, asked in (('farm:water', {}), ('farm:production_units', {'unit': self.t1.pk})):
                with self.subTest(name, look=look):
                    self.assertContains(self.client.get(reverse(name), {**asked, 'ui': look}), 'judged by the limits of grown fish')
        self.staged('eggs', critical_high=12)
        # hatched or not is not known: the alevins have none, and only they are named
        self.assertEqual(self.unit_water().why_borrowed, [said.replace('Eggs, Alevins', 'Alevins')])
        self.staged('alevins', critical_high=12)
        self.assertEqual((self.unit_water().why_borrowed, self.unit_water().said), ([], 'OK'))

    def test_grown_fish_say_nothing_of_it(self):
        self.stock()
        self.limit(O2, critical_low=6)
        self.sample(temperature_c=10, oxygen_mg_l=9)
        self.assertEqual((self.unit_water().why_borrowed, self.unit_water().said), ([], 'OK'))

    def test_the_first_feeding_ends_it_and_the_weight_decides_from_then(self):
        self.eggs(days_ago=30)
        self.staged('eggs', critical_high=8)
        self.staged('alevins', critical_high=8)
        self.staged('fry', low='0.1', high=5, critical_high=13)
        self.sample(temperature_c=10)
        self.assertEqual(self.status(), Status.CRITICAL)
        self.feed()
        self.assertEqual(self.status(), Status.OK)
        self.sample(hours=0.5, temperature_c=14)
        self.assertEqual(self.status(), Status.CRITICAL)                        # the fry's, never the species' 18
        # a sample of a day before the first feeding keeps the judgement of eggs
        self.sample(hours=72, temperature_c=10)
        self.assertEqual([entry.status for entry in read.history(list(read.samples_of(owner=self.t1)))],
                         [Status.CRITICAL, Status.OK, Status.CRITICAL])

    def test_a_feeding_of_the_fish_there_before_them_is_not_theirs(self):
        before = stock_fish(self.user, self.t1, 1000, '50', days_ago=20, species=self.salmon)
        self.feed(days_ago=18)
        stock.record_transfer(self.user, source=self.t1, batch=before, day=self.now.date() - timedelta(days=15),
                              legs=[(self.t2, 1000)], reason='density')
        self.eggs()
        self.feed(self.t2, days_ago=5)
        self.staged('eggs', critical_high=8)
        self.sample(temperature_c=10)
        self.assertEqual(self.status(), Status.CRITICAL)

    def young_limits(self, **bounds):
        for stage in ('eggs', 'alevins'):
            self.staged(stage, **(bounds or {'critical_high': '9.5'}))

    def test_a_feeding_in_one_unit_says_nothing_of_the_fish_still_in_another(self):
        """The check of 2027-01-02, 1: half the batch moved to a start-feeding tank and fed there, the eggs left in the trays at 12 °C read OK."""
        batch = self.eggs(days_ago=30)
        self.move(batch, self.t1, self.t2, 10000, days_ago=20)
        self.young_limits()
        for unit in (self.t1, self.t2):
            self.sample(unit, temperature_c=12)
        self.assertEqual((self.status(), self.status(unit=self.t2)), (Status.CRITICAL, Status.CRITICAL))
        self.feed(self.t2, days_ago=1)
        self.assertEqual((self.status(), self.status(unit=self.t2)), (Status.CRITICAL, Status.OK))

    def test_fish_take_with_them_whether_they_were_fed(self):
        """Fed in the tank they leave: not young in the next, which has no feeding of its own yet. Unfed: young there, whatever its fish ate
        before they came, and until they are fed there."""
        t3 = make_unit('T-03', self.hall, system=self.ras)
        fed, unfed = self.eggs(days_ago=30), self.eggs(self.t2, days_ago=30)
        self.young_limits()
        self.feed(days_ago=12)
        self.move(fed, self.t1, t3, 20000, days_ago=10)
        self.sample(t3, temperature_c=12)
        self.assertEqual(self.status(unit=t3), Status.OK)
        self.move(unfed, self.t2, self.t1, 20000, days_ago=8)
        self.sample(temperature_c=12)
        self.assertEqual(self.status(), Status.CRITICAL)
        self.feed(days_ago=3)
        self.assertEqual(self.status(), Status.OK)

    def test_fed_and_unfed_fish_of_one_batch_together_are_judged_as_both(self):
        batch = self.eggs(days_ago=30)
        self.move(batch, self.t1, self.t2, 10000, days_ago=20)
        self.young_limits()
        self.staged('fry', low='0.1', high=5, critical_low=7)
        self.feed(days_ago=10)
        self.move(batch, self.t2, self.t1, 10000, days_ago=5)            # those of T-02 were never fed
        for hours, celsius, expected in ((3, 12, Status.CRITICAL), (2, 6, Status.CRITICAL), (1, 8, Status.OK)):
            with self.subTest(celsius):
                self.sample(hours=hours, temperature_c=celsius)
                self.assertEqual(self.status(), expected)

    def test_fish_moved_on_the_day_of_the_first_feeding_may_have_left_before_it(self):
        batch = self.eggs(days_ago=30)
        self.young_limits()
        self.move(batch, self.t1, self.t2, 10000, days_ago=10)
        self.feed(days_ago=10)
        for unit in (self.t1, self.t2):
            self.sample(unit, temperature_c=12)
        self.assertEqual((self.status(), self.status(unit=self.t2)), (Status.OK, Status.CRITICAL))

    def test_a_voided_feeding_makes_them_young_again(self):
        self.eggs(days_ago=30)
        self.young_limits()
        record = self.feed(days_ago=2)
        self.sample(temperature_c=12)
        self.assertEqual(self.status(), Status.OK)
        self.user.groups.add(role('Feeding keeper', 'delete_feedingrecord'))
        feeding.void_feeding(self.user, record, 'the wrong tank')
        self.assertEqual(self.status(), Status.CRITICAL)

    def test_as_many_statements_for_many_units_of_eggs_as_for_one(self):
        units = [make_unit(f'T-1{number}', self.hall, system=self.ras) for number in range(5)]
        for unit in units:
            self.move(self.eggs(unit, days_ago=30), unit, self.t2, 5000, days_ago=20)
            self.sample(unit, temperature_c=10)

        def asked(units):
            with CaptureQueriesContext(connection) as queries:
                read.unit_water(units)
            return len(queries)
        self.young_limits()
        self.assertEqual(asked(units), asked(units[:1]))

    def test_fish_of_a_gram_are_past_the_yolk_whatever_was_recorded(self):
        """An opening balance of fish stocked as eggs years ago, or a farm that weighs its fish and records no feed."""
        batch = self.eggs(days_ago=30)
        self.staged('eggs', critical_high=8)
        self.sample(temperature_c=10)
        self.assertEqual(self.status(), Status.CRITICAL)
        stock.record_weighing(self.user, unit=self.t1, batch=batch, day=self.now.date(), avg_weight_g=D('1.2'))
        self.assertEqual((self.status(), self.unit_water().why_borrowed), (Status.OK, []))

    def test_alevins_stocked_as_larvae(self):
        self.eggs(input_stage='larvae')
        self.staged('eggs', critical_high=8)
        self.staged('alevins', critical_high=12)
        self.sample(temperature_c=10)
        self.assertEqual(self.status(), Status.OK)                              # hatched: the eggs' limit is not theirs


class WeightTests(StageCase):
    def setUp(self):
        super().setUp()
        self.oxygen = self.limit(O2, critical_low=5)

    def test_the_row_of_the_weight_decides_and_the_strictest_of_two_batches(self):
        self.staged('fry', O2, high=5, critical_low=8)
        self.staged('parr', O2, low=5, high=100, critical_low=6)
        stock_fish(self.user, self.t1, 1000, '50', species=self.salmon)
        self.sample(oxygen_mg_l=7)
        self.assertEqual(self.status(O2), Status.OK)
        self.assertEqual([limit.stage for limit in self.unit_water().get(O2).limits], ['parr'])
        stock_fish(self.user, self.t1, 1000, '3', species=self.salmon)
        self.assertEqual(self.status(O2), Status.CRITICAL)
        self.assertEqual({limit.stage for limit in self.unit_water().get(O2).limits}, {'fry', 'parr'})
        # the curves' band is the strictest, and the calculator's start
        self.assertEqual(bands_of(read.limits_now(self.t1))[O2], {'critical_low': 8.0})

    def test_a_weight_measured_long_ago_counts_as_a_least_one(self):
        """Weighed so long ago that the pages say "Weigh soon" (the check of 2027-01-02, 9: 28 days counted as today): the fish may have
        grown past the row, so what comes after it counts too."""
        self.staged('parr', O2, low=5, high=100, critical_low=5)
        self.staged('smolt', O2, low=100, high=1000, critical_low=7)
        days, _now = platform.weigh_days()
        stock_fish(self.user, self.t1, 1000, '50', days_ago=days, species=self.salmon)
        stock_fish(self.user, self.t2, 1000, '50', days_ago=days + 1, species=self.salmon)
        self.sample(self.t1, oxygen_mg_l=6)
        self.sample(self.t2, oxygen_mg_l=6)
        self.assertEqual((self.status(O2), self.status(O2, self.t2)), (Status.OK, Status.CRITICAL))

    def test_a_weighing_moves_them_from_its_day(self):
        batch = stock_fish(self.user, self.t1, 1000, '50', days_ago=10, species=self.salmon)
        self.staged('parr', O2, low=5, high=100, critical_low=5)
        self.staged('smolt', O2, low=100, high=1000, critical_low=7)
        self.sample(hours=100, oxygen_mg_l=6)
        self.sample(oxygen_mg_l=6)
        stock.record_weighing(self.user, unit=self.t1, batch=batch, day=self.now.date() - timedelta(days=2), avg_weight_g=D(150))
        self.assertEqual([entry.status for entry in read.history(list(read.samples_of(owner=self.t1)))],
                         [Status.CRITICAL, Status.OK])

    def test_the_oxygen_of_a_stage_in_the_other_unit_is_judged_too(self):
        """A row for the fry in % beside the species' own in mg/L: both are of the one quantity."""
        self.staged('fry', O2_PCT, high=5, critical_low=90)
        stock_fish(self.user, self.t1, 1000, '3', species=self.salmon)
        self.sample(oxygen_mg_l=8, temperature_c=12, salinity_ppt=0)                          # 74 %
        self.assertEqual(self.status(O2), Status.CRITICAL)

    def test_it_raises_the_alarm_of_the_stage(self):
        self.staged('fry', O2, high=5, critical_low=8)
        stock_fish(self.user, self.t1, 1000, '3', species=self.salmon)
        self.sample(oxygen_mg_l=7)
        for minute in (0, 1, 2):
            ran_clean(self, engine.run_once(self.now + timedelta(minutes=minute)))
        self.assertIn((O2, 'critical'), set(farm_alarms().filter(source='water_limit').values_list('parameter', 'severity')))

    def test_as_many_statements_for_many_units_as_for_one_and_none_more_without_a_stage(self):
        units = [make_unit(f'T-1{number}', self.hall, system=self.ras) for number in range(5)]
        for unit in units:
            stock_fish(self.user, unit, 1000, '50', species=self.salmon)
            self.sample(unit, oxygen_mg_l=7)

        def asked(units):
            with CaptureQueriesContext(connection) as queries:
                read.unit_water(units)
            return len(queries)
        without = asked(units)
        self.assertEqual(asked(units[:1]), without)
        self.staged('fry', O2, high=5, critical_low=8)
        self.assertEqual(asked(units), asked(units[:1]))
        self.assertLessEqual(asked(units), without + 2)                                     # the ledger of the fish, "Weigh soon"


class RowTests(StageCase):
    def test_one_live_row_per_stage(self):
        self.staged('eggs', critical_high=8)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.staged('eggs', critical_high=9)

    def test_the_weights_belong_to_fry_and_older_and_go_up(self):
        def errors(**fields):
            with self.assertRaises(ValidationError) as caught:
                WaterLimit(**{'species': self.salmon, 'parameter': O2, 'critical_low': D(8), **fields}).full_clean()
            return set(caught.exception.message_dict)
        self.assertEqual(errors(stage='eggs', max_weight_g=D(1)), {'max_weight_g'})
        self.assertEqual(errors(stage='', min_weight_g=D(1)), {'min_weight_g'})
        self.assertEqual(errors(stage='fry'), {'min_weight_g'})
        self.assertEqual(errors(stage='fry', min_weight_g=D(5), max_weight_g=D(5)), {'max_weight_g'})
        for fields in ({'stage': 'eggs', 'max_weight_g': D(1)}, {'stage': 'fry'}, {'stage': 'old'},
                       {'stage': 'fry', 'min_weight_g': D(5), 'max_weight_g': D(4)}):
            with self.subTest(fields), self.assertRaises(IntegrityError), transaction.atomic():
                WaterLimit.objects.create(species=self.salmon, parameter=TEMP, critical_high=D(8), **fields)

    def test_its_name_says_the_stage(self):
        self.assertEqual(str(self.staged('eggs', critical_high=8)), f'{self.salmon} · Temperature (°C) · Any water · Eggs')
        self.assertEqual(str(self.staged('fry', low='0.2', high=5, critical_high=14)),
                         f'{self.salmon} · Temperature (°C) · Any water · Fry · 0.2–5 g')
        self.assertEqual(str(self.own), f'{self.salmon} · Temperature (°C) · Any water')

    def test_it_is_made_changed_and_deleted_through_the_page(self):
        self.user.groups.add(role('Limits keeper', *(f'{verb}_waterlimit' for verb in ('view', 'add', 'change', 'delete'))))
        self.user.groups.add(role('Species reader', 'view_species'))
        data = {'species': self.salmon.pk, 'parameter': TEMP, 'water_type': 'any', 'stage': 'fry', 'min_weight_g': '0.2',
                'max_weight_g': '5', 'critical_high': '14', 'reference': 'the vet'}
        self.assertEqual(self.client.post(reverse('farm:waterlimit_create'), data).status_code, 302)
        made = WaterLimit.objects.get(stage='fry')
        self.assertEqual((made.min_weight_g, made.max_weight_g, made.critical_high), (D('0.2'), D(5), D(14)))
        edit = reverse('farm:waterlimit_edit', args=[made.pk])
        self.assertEqual(self.client.post(edit, {**data, 'version': made.version, 'max_weight_g': '6'}).status_code, 302)
        made.refresh_from_db()
        self.assertEqual(made.max_weight_g, D(6))
        [shown] = [limit for limit in self.client.get(reverse('farm:waterlimit_list')).context['objects'] if limit.pk == made.pk]
        self.assertEqual(shown.stage_said, 'Fry · 0.2–6 g')
        self.assertContains(self.client.get(reverse('farm:waterlimit_list'), {'ui': 'classic'}), 'Fry · 0.2–6 g')
        self.assertIn('Up to weight (g)', AuditLog.objects.filter(entity_type='water limit').first().changes)

    def test_what_it_would_change_is_said_before_it_is_saved(self):
        self.eggs()
        self.stock(self.t2)
        for unit in (self.t1, self.t2):
            self.sample(unit, temperature_c=10)
        found = effect.of(WaterLimit(species=self.salmon, parameter=TEMP, water_type='any', stage='eggs', critical_high=D(8)))
        self.assertEqual({str(status): [unit.code for unit in units] for status, units in found.after.items()},
                         {'critical': ['T-01']})                                            # the fish of T-02 are not eggs


class SetupTests(StageCase):
    def setUp(self):
        super().setUp()
        self.user.groups.add(role('Limits keeper', *(f'{verb}_waterlimit' for verb in ('view', 'add', 'change', 'delete'))))

    def test_eggs_judged_by_the_grown_fish_are_named_where_limits_are_set_with_a_start(self):
        self.eggs()
        [entry] = read.borrowed_limits()
        self.assertEqual((entry.species, [each.code for each in entry.parameters]), (self.salmon, [TEMP]))
        for look in ('', '?ui=next'):
            page = self.client.get(reverse('farm:waterlimit_list') + look)
            self.assertContains(page, 'Eggs and alevins judged by the limits of grown fish')
        offers = {(offer.start.stage, offer.start.parameter) for offer in starts.offered()}
        self.assertTrue({('eggs', TEMP), ('alevins', TEMP)} <= offers)
        offer = next(offer for offer in starts.offered() if offer.start.stage == 'eggs')
        form = self.client.get(offer.url).context['form']
        self.assertEqual((form['stage'].value(), str(form['warning_high'].value())), ('eggs', '8'))
        self.assertEqual(WaterLimit.objects.filter(stage='eggs').count(), 0)                 # offered, never set
        self.staged('eggs', critical_high=8)
        self.staged('alevins', critical_high=8)
        self.assertEqual(read.borrowed_limits(), [])

    def test_eggs_by_the_limits_of_grown_fish_are_a_sign_on_every_overview(self):
        """The check of 2027-01-02, 4: Water limits warned of it, and the Control centre was in order, the production overview said "Nothing
        needs attention" and the company overview a plain OK."""
        for parameter in parameters.LIMITED:
            if parameter.code != TEMP:
                self.limit(parameter.code, critical_high=parameter.high)
        self.eggs()
        self.sample(temperature_c=10, oxygen_mg_l=9)
        self.assertEqual((self.unit_water().status, read.missing_limits()), (Status.OK, []))
        self.user.groups.add(role('Site reader', 'view_site', 'view_stockoperation', 'view_watermeasurement', 'view_waterlimit'))
        reader = type(self.user).objects.get(pk=self.user.pk)                                  # without the rights it had before

        def said():
            pages = {look: self.client.get(reverse('production_home'), {'ui': look}) for look in ('classic', 'next')}
            site = next(row for row in company.overview(reader)['sites']['rows'] if row['site'].pk == self.bergen.pk)
            return ([(sign.status, sign.text) for sign in control.water(reader)], pages, company_props._water_chip(site['water'], self.now))
        signs, pages, chip = said()
        self.assertEqual(signs, [('warning', '1 kind of fish whose eggs or alevins are judged by the limits of grown fish')])
        for look, page in pages.items():
            with self.subTest(look=look):
                self.assertContains(page, 'Eggs or alevins judged by the limits of grown fish: ')
                self.assertNotContains(page, 'Nothing needs attention')
        self.assertEqual(chip, {'kind': 'neutral', 'text': 'OK, by the limits of grown fish'})
        for stage in ('eggs', 'alevins'):
            for parameter in parameters.LIMITED:
                self.staged(stage, parameter.code, critical_high=parameter.high)
        signs, pages, chip = said()
        self.assertEqual((signs, chip), ([], {'kind': 'ok', 'text': 'OK'}))
        for page in pages.values():
            self.assertNotContains(page, 'limits of grown fish')

    def test_no_eggs_no_word_of_them(self):
        self.stock()
        self.assertEqual(read.borrowed_limits(), [])
        self.assertNotIn('eggs', {offer.start.stage for offer in starts.offered()})
        self.assertNotContains(self.client.get(reverse('farm:waterlimit_list')), 'Eggs and alevins judged')

    def test_a_row_for_another_stage_leaves_the_fish_without_a_limit(self):
        """A row for the eggs alone judges no fish of 50 g: the page that lists the missing limits still names them."""
        self.own.delete()
        self.staged('eggs', critical_high=8)
        self.stock()
        self.sample(temperature_c=20)
        self.assertEqual(self.status(), Status.NO_LIMIT)
        self.assertIn(TEMP, [parameter.code for entry in read.missing_limits() for parameter in entry.parameters])
