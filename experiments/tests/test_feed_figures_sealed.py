"""FED-LATE-2: a figure that rests on feed or fish hidden from the person is not said as if it were whole. T-05 was a cell
of trial X from 15 to 8 days ago (test_estimate_past_cell.build) and is open again, with the same fish. Whoever may not read
X read a feed conversion made of the feed of the other days alone over the whole growth (0.60 where the fish's is 1.40), a
week's feed and a feed rate that left the cell's days out, an older feed as the one in use, and a last feeding from before
the cell, so a harvest the day after it was let through as fasted for days. The stock's own figure gives the trial's feed
away (less the feed they may read, it is the cell's), so it is withheld, in words, as the survival of such a stay is; a
figure no hidden row is in stays what it was. When the fish last ate counts for the fast of everyone, without its day."""
import csv
import io
from datetime import timedelta
from decimal import Decimal

from django.test import Client, TestCase, override_settings
from django.urls import reverse

from core import sealing
from core.island_props import props_of
from core.testing import NoMidnightInside
from farm import withdrawal_gate
from farm.feeding import read as feeding_read
from farm.handling import check
from farm.models import FeedingRecord, HandlingRule
from farm.models.handling import AcknowledgedWarning
from farm.stock import read as stock_read, services as stock_services
from farm.stock.views import state_now
from farm.templatetags.feeding import fcr
from farm.templatetags.stock import grams, kilos, percent

from . import world
from .test_batch_survival_sealed import STAY_HIDDEN, monitoring_card, page
from .test_confidential import in_look
from .test_estimate_past_cell import CELL_UNTIL, build
from .test_filters_named import MANIFEST

D = Decimal
WEEK_HIDDEN, FED_HIDDEN = 'part of these days is in confidential work', 'in confidential work'
LAST_FED = 'The fish were last fed inside confidential work that is not shared with you'


@override_settings(ISLANDS_MANIFEST=MANIFEST)
class PastCell(NoMidnightInside, TestCase):
    """The world, its readers and what they are told of T-05, a cell of X's until `until` days ago: counted from the day the
    class is made on, so no midnight of the company's passes inside it."""
    until = CELL_UNTIL

    @classmethod
    def setUpTestData(cls):
        build(cls, cls.until)
        everything = world.area_perms(exclude_apps=('reports',))
        cls.keeper = world.person('keeper', *everything, 'experiments.oversee_experiment')
        cls.writer = world.person('writer', *everything, *world.area_perms(actions=('add',), exclude_apps=('reports',)))
        cls.outsiders, cls.insiders = (cls.staff, cls.researcher), (cls.keeper, cls.lead, cls.boss)

    def ago(self, days):
        return self.today - timedelta(days=days)

    def weighed(self, days, weight):
        stock_services.record_weighing(self.boss, unit=self.tank, batch=self.batch, day=self.ago(days), avg_weight_g=D(weight))

    def died(self, days, count):
        stock_services.record_mortality(self.boss, unit=self.tank, batch=self.batch, day=self.ago(days), count=count,
                                        cause='disease')

    def unfed(self, first, last):
        """Nothing was fed from `first` to `last` days ago."""
        with withdrawal_gate.opened('test fixture: feedings taken out straight in the database'):
            FeedingRecord.objects.filter(unit=self.tank, date__range=(self.ago(first), self.ago(last))).delete()

    def figures(self, user=None, **kwargs):
        def read():
            return feeding_read.figures(stock_read.stock_of([self.tank]), **kwargs)[self.tank.pk]
        if user is None:
            return read()
        with sealing.as_viewer(user):
            return read()

    def cell(self, user, look, key):
        """What T-05's row of Production units says under `key`."""
        if look == 'next':
            rows = props_of(page(self, user, 'farm:production_units', look), 'list-page')['table']['rows']
            found = next(row for row in rows if row['cells']['unit']['text'] == 'T-05')['cells'][key]
            return ' '.join([found['text'], *(found.get('sub') or [])])
        html = page(self, user, 'farm:production_units', look)
        row = html[html.index('T-05'):]
        return row[:row.index('</tr>')]

    def drawer(self, user, look):
        return page(self, user, 'farm:production_units', look, unit=self.tank.pk)


class ConversionTests(PastCell):
    def test_a_window_the_cell_lies_in_is_not_said_outside_it(self):
        self.died(12, 3)
        self.weighed(5, '54')
        true = self.figures().conversion
        self.assertEqual((true.feed_kg, fcr(true.biological)), (D('5.6'), '1.40'))
        gained = true.gain_kg
        for user in self.outsiders:
            with self.subTest(user=user.username):
                found = self.figures(user)
                self.assertEqual((found.conversion.biological, found.conversion.economic), (None, None))
                self.assertEqual(str(found.conversion.why_no_biological), STAY_HIDDEN)
                self.assertEqual((found.shares[0].fed_kg, found.shares[0].window), (None, None))
        for user in self.insiders:
            with self.subTest(user=user.username):
                found = self.figures(user)
                self.assertEqual((found.conversion.biological, found.conversion.economic), (true.biological, true.economic))
                self.assertEqual(found.shares[0].fed_kg, D('7.6'))
        # the sum of the days outside the cell, over the whole growth: what was said
        wrong = {fcr(D('2.4') / gained), fcr(D('2.4') / true.economic_gain_kg)}
        for look in ('', 'next'):
            for user in (*self.outsiders, *self.insiders):
                told = user in self.insiders
                places = {'the row': self.cell(user, look, 'fed'), 'the drawer': self.drawer(user, look),
                          'the card': monitoring_card(self, user, self.tank, look)}
                for name, html in places.items():
                    with self.subTest(place=name, look=look or 'classic', user=user.username):
                        self.assertEqual(STAY_HIDDEN in html, not told)
                        self.assertEqual('1.40' in html, told)
                        for figure in wrong:
                            self.assertNotIn(f'>{figure}<', html)
                            self.assertNotIn(f'bFCR: {figure}', html)
                with self.subTest(place='the feed of the drawer', look=look or 'classic', user=user.username):
                    html = places['the drawer']
                    self.assertEqual(f'{kilos(D("5.6"))} fed' in html, told)
                    self.assertEqual(f'>{kilos(D("7.6"))}<' in html, told)
                    self.assertNotIn(f'{kilos(D("2.4"))} fed', html)
                    self.assertEqual('the feed, the growth and the FCR are not shown' in html, not told)

    def test_a_window_before_the_cell_is_everyones(self):
        """Weighed three days after they came, before the cell: no hidden row is in that window. The feed of the whole stay is
        not said all the same."""
        self.weighed(17, '51')
        true = self.figures().conversion
        self.assertIsNotNone(true.biological)
        for user in (*self.outsiders, *self.insiders):
            with self.subTest(user=user.username):
                found = self.figures(user)
                self.assertEqual(found.conversion.biological, true.biological)
                self.assertEqual(found.shares[0].fed_kg, None if user in self.outsiders else D('7.6'))

    def test_fish_hidden_in_the_window_withhold_it_too(self):
        """Nothing was fed in the cell, and three fish died there: their biomass is in the growth."""
        self.unfed(15, 8)
        self.weighed(5, '54')
        whole = self.figures().conversion.biological
        for user in self.outsiders:                   # a cell in which nothing was fed, and nothing happened: nothing hidden
            with self.subTest(user=user.username):
                self.assertEqual(self.figures(user).conversion.biological, whole)
                self.assertEqual(self.figures(user).shares[0].fed_kg, D('4.4'))
        self.died(12, 3)
        for user in (*self.outsiders, *self.insiders):
            with self.subTest(user=user.username, died=3):
                self.assertEqual(self.figures(user).conversion.biological is None, user in self.outsiders)

    def test_a_unit_says_nothing_of_one_batch_for_both(self):
        """A second batch stocked after the cell, weighed since: its own FCR is said, the unit's is not made of it alone."""
        other = stock_services.record_input(
            self.boss, species=self.salmon, day=self.ago(6), lines=[(self.tank, 100, D(50))], input_stage='fry',
            origin='own_hatchery', medicine_before='none').movements.get().batch
        for batch, weight in ((self.batch, '54'), (other, '52')):
            stock_services.record_weighing(self.boss, unit=self.tank, batch=batch, day=self.ago(1), avg_weight_g=D(weight))
        found = self.figures(self.staff)
        own = {share.batch.pk: share.conversion.biological for share in found.shares}
        self.assertIsNone(own[self.batch.pk])
        self.assertIsNotNone(own[other.pk])
        self.assertIsNone(found.conversion.biological)
        self.assertIsNotNone(self.figures(self.lead).conversion.biological)

    def test_a_weighing_of_the_cell_is_no_point_of_the_growth_plan(self):
        self.died(12, 3)
        self.weighed(10, '52.37')
        self.weighed(5, '54')
        for look in ('', 'next'):
            for user in (*self.outsiders, *self.insiders):
                with self.subTest(look=look or 'classic', user=user.username):
                    client = in_look(Client(), look)
                    client.force_login(user)
                    sent = client.get(reverse('farm:production_plan', args=[self.tank.pk, self.batch.pk]))
                    self.assertEqual(sent.status_code, 200)
                    html = sent.content.decode()
                    self.assertIn(grams(D(54)), html)
                    self.assertEqual(grams(D('52.37')) in html, user in self.insiders)


class WeekTests(PastCell):
    """The cell ended two days ago: five of the week's days are its."""
    until = 2

    def test_the_weeks_feed_and_rate_are_not_the_open_days_alone(self):
        week = self.figures(details=[self.tank]).week
        self.assertEqual(week.kg, D('2.4'))
        rate = percent(week.sfr, 2)
        for user in self.outsiders:
            with self.subTest(user=user.username):
                found = self.figures(user, details=[self.tank])
                self.assertEqual((found.week.kg, found.week.sfr), (None, None))
                self.assertEqual((found.last_fed, found.week.feed), (self.ago(1), self.feed))    # of yesterday: theirs to read
        for look in ('', 'next'):
            for user in (*self.outsiders, *self.insiders):
                told = user in self.insiders
                for name, html in (('the drawer', self.drawer(user, look)),
                                   ('the card', monitoring_card(self, user, self.tank, look))):
                    with self.subTest(place=name, look=look or 'classic', user=user.username):
                        self.assertEqual(WEEK_HIDDEN in html, not told)
                        self.assertEqual(rate in html, told)
                with self.subTest(place='the last 7 days', look=look or 'classic', user=user.username):
                    self.assertEqual(f'>{kilos(D("2.4"))}<' in self.drawer(user, look), told)
                    self.assertNotIn(f'>{kilos(D("0.4"))}<', self.drawer(user, look))


class WeekAfterTests(PastCell):
    until = 7

    def test_a_week_after_the_cell_is_everyones(self):
        for user in (*self.outsiders, *self.insiders):
            with self.subTest(user=user.username):
                week = self.figures(user, details=[self.tank]).week
                self.assertEqual((week.kg, week.withheld), (D('2.4'), False))


class LastFedTests(PastCell):
    """The cell ended yesterday, and the fish ate in it every day: nothing was fed since."""
    until = 1

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        HandlingRule.objects.filter(kind='harvest').update(min_fasting_hours=72, min_fasting_degree_days=None,
                                                           max_fasting_hours=None)

    def harvest(self, user):
        with sealing.as_viewer(user):
            return check.assess('harvest', self.tank, self.today, self.batch)

    def test_a_harvest_the_day_after_is_asked_about_whoever_records_it(self):
        for user in (*self.outsiders, *self.insiders):
            with self.subTest(user=user.username):
                found = self.harvest(user)
                self.assertEqual([warning.warning for warning in found.warnings], [AcknowledgedWarning.FASTING])
                with sealing.as_viewer(user):
                    [said] = found.messages()
                self.assertEqual(LAST_FED in said, user in self.outsiders)
                if user in self.outsiders:
                    self.assertNotIn(self.ago(1).strftime('%d.%m.%Y'), ' '.join([said, *found.notes]))
                self.assertEqual(found.earliest.day, self.harvest(self.boss).earliest.day)     # as a withdrawal's end is
        drawer = self.drawer(self.writer, '')
        self.assertNotIn(self.ago(1).strftime('%d.%m.%Y'), drawer[drawer.index('drawer-body'):])
        client = Client()
        client.force_login(self.writer)
        shown = client.get(reverse('farm:stock_harvest', args=[self.tank.pk]))
        self.assertContains(shown, LAST_FED)
        self.assertNotContains(shown, self.ago(1).strftime('%d.%m.%Y'))

    def test_gone_past_it_is_read_back_without_its_moment(self):
        """Warnings gone past and its file: the moment of the last feeding and the hours since stood in the file for everyone."""
        with sealing.as_viewer(self.writer):
            stock_services.record_harvest(self.writer, unit=self.tank, batch=self.batch, day=self.today, count=1,
                                          measured_weight_kg=D('0.05'), purpose='destruction', loss_reason='sick',
                                          handling_ack=self.harvest(self.writer).fingerprint)
        for user in (*self.outsiders, *self.insiders):
            told = user in self.insiders
            with self.subTest(user=user.username):
                text = page(self, user, 'farm:warnings_gone_past', 'classic', format='csv')
                [row] = [row for row in csv.DictReader(io.StringIO(text)) if row['warning'] == 'fasting']
                self.assertEqual((bool(row['last_fed_at_utc']), bool(row['fasted_hours']), row['required_hours']),
                                 (told, told, '72'))
                for look in ('classic', 'next'):
                    self.assertEqual(LAST_FED in page(self, user, 'farm:warnings_gone_past', look), not told)

    def test_a_fast_long_enough_is_said_without_its_day(self):
        self.unfed(7, 1)
        for user in self.outsiders:
            with self.subTest(user=user.username):
                found = self.harvest(user)
                self.assertEqual(found.warnings, [])
                [said] = [note for note in found.notes if LAST_FED in note]
                self.assertIn('their fast is as long as the harvest rule asks, 72 h', said)
                self.assertNotIn('Last fed', ' '.join(found.notes))
        self.assertIn('Last fed', ' '.join(self.harvest(self.lead).notes))
        HandlingRule.objects.filter(kind='harvest').update(max_fasting_hours=96)
        self.assertIn('The fish have fasted longer than the harvest rule’s maximum of 96 h.', self.harvest(self.staff).notes)
        self.assertTrue(any('The fish have fasted 1' in note for note in self.harvest(self.lead).notes))

    def test_every_page_says_the_last_feeding_is_not_shared(self):
        """Before: the day before the cell, 16 days ago, as the last they were fed."""
        before = self.ago(16).strftime('%d.%m.%Y')
        for look in ('', 'next'):
            for user in (*self.outsiders, *self.insiders):
                told = user in self.insiders
                places = {'the row': self.cell(user, look, 'fed'), 'the drawer': self.drawer(user, look),
                          'the card': monitoring_card(self, user, self.tank, look),
                          'production plans': page(self, user, 'farm:productionplan_list', look, unit=self.tank.pk),
                          'the meal board': page(self, user, 'farm:meal_board', look)}
                for name, html in places.items():
                    with self.subTest(place=name, look=look or 'classic', user=user.username):
                        self.assertEqual(FED_HIDDEN in html, not told)
                        if name != 'the drawer':                       # (its list of feedings has that day's own)
                            self.assertNotIn(before, html)
        for user in (self.staff, self.lead):
            with self.subTest(place='after a save', user=user.username), sealing.as_viewer(user):
                self.assertEqual('last fed in confidential work' in state_now(user, self.tank), user == self.staff)

    def test_an_older_feed_is_not_called_the_one_in_use(self):
        for user in (*self.outsiders, *self.insiders):
            with self.subTest(user=user.username):
                found = self.figures(user, details=[self.tank])
                hidden = user in self.outsiders
                self.assertEqual((found.week.feed, found.week.feed_hidden), (None, True) if hidden else (self.feed, False))
                self.assertEqual((found.last_fed, found.last_fed_hidden), (None, True) if hidden else (self.ago(1), False))

    def test_a_feeding_since_is_everyones(self):
        with withdrawal_gate.opened('test fixture: a feeding written straight in the database'):
            FeedingRecord.objects.create(unit=self.tank, date=self.today, feed=self.feed, amount_kg=D('0.4'))
        for user in (*self.outsiders, *self.insiders):
            with self.subTest(user=user.username):
                found = self.figures(user, details=[self.tank])
                self.assertEqual((found.last_fed, found.last_fed_hidden, found.week.feed), (self.today, False, self.feed))
                self.assertIn('Fed on the day of the handling itself', self.harvest(user).messages()[0])
