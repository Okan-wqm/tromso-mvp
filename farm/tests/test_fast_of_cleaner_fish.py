"""Whose feedings a fast is counted from, and a unit's figures are of (FED-3, FED-V1): the cleaner fish's own when the
handling names a batch of them or when they are alone in the unit, the production fish's otherwise
(farm.feeding.fold.Day.target_of). Before, lumpfish alone in a tank were handled without a word of when they were fed, and
lumpfish moved out of a salmon cage were said to have fasted as long as the salmon beside them."""
from datetime import datetime, time, timedelta, timezone as dt_timezone
from decimal import Decimal
from pathlib import Path

from django.test import override_settings
from django.urls import reverse

from core.testing import StartedClock

from ..feeding import read, services
from ..handling import check, fasting
from ..models import FeedingRecord, HandlingPlanItem, HandlingRule
from ..models.feeding import FeedTarget
from ..stock import read as stock_read
from ..stock.dates import shown_date
from .test_cleaner_fish import CleanerFishTestCase
from .test_harvest import HARVEST_KEEPER
from .helpers import make_facility, role

D = Decimal
CLEANER = FeedTarget.CLEANER_FISH
MANIFEST = str(Path(__file__).resolve().parents[2] / 'core' / 'testdata' / 'islands-prodrest-manifest.json')


class CleanerFastTestCase(StartedClock, CleanerFishTestCase):
    """C-01: salmon and lumpfish; C-02: 1,000 lumpfish of 30 g alone. The seeded transport rule: 24 h, every species."""
    NOW = datetime(2026, 12, 2, 12, 0, tzinfo=dt_timezone.utc)

    def setUp(self):
        super().setUp()
        self.user.groups.add(role('Harvest keeper', *HARVEST_KEEPER))
        self.alone = self.stock(self.cage2, count=1000, weight='30', days_ago=10, species=self.lump)

    def feed_lump(self, days_ago, unit=None, kilos='0.4', at=time(0, 1), **fields):
        return self.record(kilos=kilos, days_ago=days_ago, unit=unit or self.cage2, feed=self.block, target=CLEANER, time=at,
                           **fields)

    def feed_salmon(self, days_ago, at=time(0, 1), kilos='2'):
        return self.record(kilos=kilos, days_ago=days_ago, unit=self.cage, time=at)


class TheHandlingCheckTests(CleanerFastTestCase):
    def test_lumpfish_alone_fed_today_are_not_ready_for_any_handling(self):
        self.feed_lump(0)
        for kind in ('transport', 'grading', 'treatment'):
            for batch in (None, self.alone):
                with self.subTest(kind=kind, batch=batch):
                    [warning] = check.assess(kind, self.cage2, self.today, batch).warnings
                    self.assertEqual((warning.warning, warning.fasted_hours), ('fasting', D(0)))
                    self.assertIn('Fed on the day of the handling itself (00:01)', warning.message())

    def test_lumpfish_moved_out_of_a_salmon_cage_are_checked_with_their_own_feedings(self):
        self.feed_salmon(5)
        self.feed_lump(0, self.cage)
        [warning] = check.assess('transport', self.cage, self.today, self.lump_batch).warnings
        self.assertIn('Fed on the day of the handling itself', warning.message())
        ready = check.assess('transport', self.cage, self.today, self.salmon_batch)         # the salmon have fasted
        self.assertEqual(ready.warnings, [])
        self.assertIn('The transport rule for Atlantic salmon asks for 24 h.', ready.notes)
        self.assertEqual(check.assess('transport', self.cage, self.today).warnings, [])     # the cage: its production fish

    def test_the_other_way_round_the_salmons_meal_does_not_hold_the_lumpfish(self):
        self.feed_lump(6, self.cage)
        self.feed_salmon(0)
        ready = check.assess('transport', self.cage, self.today, self.lump_batch)
        self.assertEqual(ready.warnings, [])
        self.assertTrue([note for note in ready.notes if shown_date(self.day(6)) in note], ready.notes)
        self.assertIn('The transport rule for Lumpfish asks for 24 h.', ready.notes)
        [warning] = check.assess('transport', self.cage, self.today, self.salmon_batch).warnings
        self.assertIn('Fed on the day of the handling itself', warning.message())

    def test_the_transfer_dialog_asks_and_the_answer_is_of_the_batch_chosen(self):
        self.feed_salmon(5)
        self.feed_lump(0, self.cage)
        url = reverse('farm:stock_transfer', args=[self.cage.pk])
        for batch, warned in ((self.lump_batch, True), (self.salmon_batch, False)):
            with self.subTest(batch=batch.species.common_name):
                page = self.client.get(url, {'batch': str(batch.pk), 'date': self.today.isoformat()}, headers={'X-Modal': '1'})
                self.assertEqual('Fed on the day of the handling itself' in page.content.decode(), warned)

    def test_the_earliest_day_of_each_batch_of_a_cage_is_from_its_own_feedings(self):
        self.feed_salmon(5)
        self.feed_lump(0, self.cage)
        self.feed_lump(1)
        pairs = [(self.cage, self.salmon_batch), (self.cage, self.lump_batch), (self.cage2, self.alone)]
        found = check.earliest_of(pairs, kind='transport')
        self.assertEqual([found[(unit.pk, batch.pk)].day for unit, batch in pairs],
                         [self.today, self.today + timedelta(days=2), self.today + timedelta(days=1)])
        self.assertEqual(found, {(unit.pk, batch.pk): check.earliest(unit, batch, kind='transport') for unit, batch in pairs})


class NoFeedingOnRecordTests(CleanerFastTestCase):
    """The salmon of C-01 fed this morning, its lumpfish and those of C-02 with no feeding on record: nobody knows how long
    they have fasted, so no page says that nothing holds them."""
    SAID = 'No feeding of these fish is recorded'

    def setUp(self):
        super().setUp()
        self.feed_salmon(0)

    def test_it_is_said_wherever_the_earliest_day_is_never_that_they_have_fasted(self):
        found = check.earliest(self.cage, self.lump_batch, kind='transport')
        self.assertEqual((found.decides, str(found.text())), (
            '', f'{self.SAID} in the 31 days before {shown_date(self.today)}: the fast is not checked.'))
        self.assertNotIn(self.SAID, str(check.earliest(self.cage, self.salmon_batch, kind='transport').text()))
        self.feed_lump(0, self.cage)
        self.assertNotIn(self.SAID, str(check.earliest(self.cage, self.lump_batch, kind='transport').text()))

    def test_the_handling_dialog_says_it_once(self):
        notes = [str(note) for note in check.assess('transport', self.cage2, self.today, self.alone, operation='delivery').notes]
        self.assertEqual(len([note for note in notes if self.SAID in note]), 1, notes)

    @override_settings(ISLANDS_MANIFEST=MANIFEST)
    def test_a_planned_harvest_and_its_dialog_say_it(self):
        """The salmon of T-01, never fed either: a planned harvest is of production fish (cleaner fish are culled, and the
        dialog does not offer them)."""
        HandlingPlanItem.objects.create(kind='harvest', date=self.today + timedelta(days=9), unit=self.t1, batch=self.batch,
                                        facility=make_facility())

        def said():
            """How the plan's page, in both looks, and the dialog Plan harvest opens (no day in its address) say it."""
            form = self.client.get(reverse('farm:handlingplanitem_create'), {
                'kind': 'harvest', 'unit': self.t1.pk, 'batch': self.batch.pk}).context['form']
            pages = [self.client.get(reverse('farm:handlingplanitem_list'), {'ui': look}).content.decode()
                     for look in ('classic', 'next')]
            return [self.SAID in text for text in (*pages, form.fields['date'].help_text)]
        self.assertEqual(said(), [True, True, True])
        self.record(kilos='2', days_ago=5)
        self.assertEqual(said(), [False, False, False])


class TheFirstDayOfAFastTests(CleanerFastTestCase):
    """A transport in two days under 36 h: its fast starts at 12:00 today."""

    def setUp(self):
        super().setUp()
        HandlingRule.objects.filter(kind='transport').update(min_fasting_hours=36, max_fasting_hours=None)

    def plan(self, unit, batch):
        return HandlingPlanItem.objects.create(kind='transport', date=self.today + timedelta(days=2), unit=unit, batch=batch,
                                               destination_unit=self.t2)

    def test_a_meal_of_the_fish_the_plan_is_of_needs_its_time_and_no_other(self):
        self.plan(self.cage2, self.alone)
        self.assertIn('Record the time of the last meal', self.refused(self.feed_lump, 0, at=None)['time'][0])
        self.plan(self.cage, self.lump_batch)
        self.assertIn('time', self.refused(self.feed_lump, 0, self.cage, at=None))
        self.feed_salmon(0, at=None)                                             # the salmon stay where they are
        self.assertEqual(FeedingRecord.objects.count(), 1)

    def test_an_untimed_meal_the_plan_found_there_is_said_of_its_own_fish(self):
        self.feed_lump(0, self.cage, at=None)
        self.feed_salmon(0, at=None)
        for batch, record in ((self.lump_batch, 'lumpfish'), (self.salmon_batch, 'salmon')):
            fast = fasting.fast_of(self.plan(self.cage, batch))
            with self.subTest(plan=record):
                self.assertEqual([each.target for each in fast.untimed], [fast.target])
        fasts = [fasting.fast_of(item) for item in HandlingPlanItem.objects.all()]
        fasting.read_untimed(fasts)                                              # the plans list's one read says the same
        self.assertEqual({fast.target: [each.target for each in fast.untimed] for fast in fasts},
                         {CLEANER: [CLEANER], FeedTarget.PRODUCTION: [FeedTarget.PRODUCTION]})

    def test_a_late_meal_breaks_the_fast_of_its_own_fish_only(self):
        self.plan(self.cage, self.lump_batch)
        at = services.read.fed_moment(self.feed_lump(0, self.cage))
        self.assertIsNone(fasting.fast_broken(self.cage, self.today, at, CLEANER))            # before it began, at 12:00
        late = at + timedelta(hours=15)
        self.assertIsNotNone(fasting.fast_broken(self.cage, self.today, late, CLEANER))
        self.assertIsNone(fasting.fast_broken(self.cage, self.today, late))


class TheUnitsOwnFiguresTests(CleanerFastTestCase):
    def test_a_tank_of_lumpfish_alone_says_when_and_what_it_was_fed(self):
        """1,000 lumpfish of 30 g (30 kg) fed 0.4 kg yesterday and 0.5 kg today: 0.9 kg over 7 × 30 kg, 0.43 % a day."""
        self.feed_lump(1)
        self.feed_lump(0, kilos='0.5', meals=2)
        stock = stock_read.stock_of([self.cage, self.cage2])
        found = read.figures(stock, details=(self.cage2, self.cage))
        week = found[self.cage2.pk].week
        self.assertEqual((found[self.cage2.pk].last_fed, week.today_kg, week.today_meals, week.kg, week.biomass_days_kg,
                          week.feed), (self.today, D('0.5'), 2, D('0.9'), D(210), self.block))
        self.assertEqual(found[self.cage2.pk].unweighed, [self.alone])
        # beside the salmon the lumpfish's feed stays out of the cage's figures
        self.feed_lump(0, self.cage)
        beside = read.figures(stock, details=(self.cage,))[self.cage.pk]
        self.assertEqual((beside.last_fed, beside.week.today_kg, beside.week.kg, beside.unweighed),
                         (None, 0, 0, [self.salmon_batch]))
        drawer = self.client.get(reverse('farm:production_units'), {'unit': self.cage2.pk, 'ui': 'classic'})
        self.assertContains(drawer, 'Feed rate 0.43 % of the biomass a day over the last 7 days')

    def test_records_by_unit_and_day_give_the_tank_its_own_feed(self):
        self.feed_lump(1)
        self.feed_lump(1, self.cage)
        self.feed_salmon(1)
        page = self.client.get(reverse('farm:feeding_records'), {'view': 'days'})
        rows = {row['unit'].code: (row['given_kg'], row['cleaner_kg']) for row in page.context['day_rows']
                if row['day'] == self.day(1) and row['unit'] in (self.cage, self.cage2)}
        self.assertEqual(rows, {'C-01': (D(2), D('0.4')), 'C-02': (D('0.4'), 0)})
