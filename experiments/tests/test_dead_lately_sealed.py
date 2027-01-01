"""The dead of the last 7 days beside each unit (A3, farm.stock.read.deaths_lately) of a tank that was in a confidential cell inside
them: whoever may not read the trial is told today's dead and, in words, that part of the days is confidential, never a sum of
the other days as if it were the week's. Fish that came after the cell are whole for everyone."""
from datetime import timedelta

from core import sealing
from farm.handling import check
from farm.stock import read as stock_read, said, services as stock_services
from farm.tests.helpers import stock_fish
from farm.tests.test_stock import make_unit

from .test_feed_figures_sealed import WEEK_HIDDEN, PastCell

SHUT = f'7 days: {WEEK_HIDDEN}'


class DeadOfACellTests(PastCell):
    until = 2

    def dead(self, user):
        with sealing.as_viewer(user):
            return stock_read.deaths_lately([self.tank], stock_read.stock_of([self.tank])).get(self.tank.pk)

    def test_the_week_is_withheld_and_today_is_said(self):
        for days_ago, count in ((4, 30), (1, 2), (0, 5)):
            self.died(days_ago, count)
        for user in self.insiders:
            with self.subTest(user=user.username):
                self.assertEqual(self.dead(user).days, (None, None, 30, None, None, 2, 5))
        for user in self.outsiders:
            with self.subTest(user=user.username):
                found = self.dead(user)
                self.assertEqual((found.days, found.withheld), ((5,), True))
                self.assertEqual(said.dead_said(found), ('5 today, 0.52 %', [SHUT]))
        for look in ('', 'next'):
            for user in (*self.outsiders, *self.insiders):
                with self.subTest(look=look or 'classic', user=user.username):
                    cell = self.cell(user, look, 'dead')
                    self.assertEqual((SHUT in cell, '37 in 7 days' in cell), (True, False) if user in self.outsiders else (False, True))
                    self.assertIn('5 today', cell)

    def test_a_cell_in_which_nothing_was_written_makes_no_difference(self):
        """Nothing is hidden from them then, and the words would tell that there was a trial (test_confidential,
        NonInterferenceTests): they read what everyone reads."""
        for user in (*self.outsiders, self.lead):
            with self.subTest(user=user.username):
                self.assertEqual(said.dead_said(self.dead(user)), ('none recorded in 7 days', []))

    def test_it_is_withheld_whatever_was_written_in_the_cell(self):
        """Else the words themselves would tell that fish died in the trial."""
        stock_services.record_cull(self.boss, unit=self.tank, batch=self.batch, day=self.ago(4), count=3, reason='grading')
        for user in self.outsiders:
            with self.subTest(user=user.username):
                self.assertEqual(said.dead_said(self.dead(user)), ('none recorded today', [SHUT]))
        self.assertEqual(said.dead_said(self.dead(self.lead)), ('none recorded in 7 days', []))

    def test_fish_that_came_after_the_cell_are_whole_for_everyone(self):
        stock_services.record_transfer(self.boss, source=self.tank, batch=self.batch, day=self.ago(1), reason='density',
                                       legs=[(make_unit('T-06', self.hall), 1000)],
                                       handling_ack=check.assess('transport', self.tank, self.ago(1), self.batch).fingerprint)
        batch = stock_fish(self.boss, self.tank, 800, '20', days_ago=1, species=self.salmon, name='F')
        stock_services.record_mortality(self.boss, unit=self.tank, batch=batch, day=self.today, count=8, cause='disease')
        for user in (*self.outsiders, *self.insiders):
            with self.subTest(user=user.username):
                found = self.dead(user)
                self.assertEqual((found.days, found.fish, found.withheld), ((None, 8), 800, False))


class DeadAWeekAfterTests(PastCell):
    until = 7

    def test_a_week_after_the_cell_is_everyones(self):
        stock_services.record_mortality(self.boss, unit=self.tank, batch=self.batch, day=self.today - timedelta(days=6), count=4,
                                        cause='disease')
        for user in (*self.outsiders, *self.insiders):
            with self.subTest(user=user.username), sealing.as_viewer(user):
                found = stock_read.deaths_lately([self.tank], stock_read.stock_of([self.tank]))[self.tank.pk]
                self.assertEqual((found.days, found.withheld), ((4, *[None] * 6), False))
