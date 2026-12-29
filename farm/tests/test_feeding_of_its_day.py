"""A feeding is of the fish of its own day, never of those there now: whose feed it is and which feeds suit them (FED-4), what
"Enter again" shows (FED-10), a time still to come (8-G5), and which units and days Records by unit and day has (FED-11, and
each site's own today)."""
import re
from datetime import datetime, time, timedelta, timezone as dt_timezone
from decimal import Decimal
from pathlib import Path
from unittest import mock

from django.test import override_settings
from django.urls import reverse

from ..feeding.services import record_feeding
from ..models import Feed, FeedingRecord, FeedSuitability, Site, Tank
from ..models.feeding import FeedTarget
from ..stock import services as stock_services
from ..stock.dates import local_today
from .helpers import role
from .test_cleaner_fish import CleanerFishTestCase
from .test_feeding import FeedingTestCase

D, UTC = Decimal, dt_timezone.utc
CLEANER, PRODUCTION = FeedTarget.CLEANER_FISH, FeedTarget.PRODUCTION
MANIFEST = str(Path(__file__).resolve().parents[2] / 'core' / 'testdata' / 'islands-prodrest-manifest.json')


class TheFishOfTheDayTests(CleanerFishTestCase):
    """C-01: salmon and lumpfish for 10 days; the lumpfish are culled today."""

    def setUp(self):
        super().setUp()
        self.user.groups.add(role('Voids feedings', 'delete_feedingrecord'))
        self.address = reverse('farm:feeding_record', args=[self.cage.pk])

    def cull(self, unit=None, batch=None, count=10000):
        stock_services.record_cull(self.user, unit=unit or self.cage, batch=batch or self.lump_batch, day=self.today,
                                   count=count, reason='not_used')

    def post(self, unit=None, **fields):
        data = {**self.data(), 'feed': str(self.block.pk), 'amount_kg': '1', 'meals': '', 'time': '', **fields}
        return self.client.post(reverse('farm:feeding_record', args=[(unit or self.cage).pk]), data, headers={'X-Modal': '1'})

    def test_yesterdays_feed_of_lumpfish_culled_today_is_the_lumpfishs(self):
        self.cull()
        form = self.client.get(self.address, headers={'X-Modal': '1'}).context['form']
        self.assertIn('target', form.fields)                                  # they were there on a day that may be dated
        self.assertEqual(self.post(target=CLEANER).status_code, 204)
        self.assertEqual([(record.target, record.date) for record in FeedingRecord.objects.all()], [(CLEANER, self.day(1))])

    def test_a_target_not_said_is_asked_of_that_days_fish(self):
        self.cull()
        FeedSuitability.objects.create(feed=self.block, species=self.lump, growth_stage='all')
        self.assertEqual(self.post().status_code, 204)                        # the feed suits only them
        other = Feed.objects.create(name='Any pellet', code='AP', feed_type='grower')
        answer = self.post(feed=str(other.pk))
        self.assertEqual(answer.status_code, 422)
        self.assertIn('Say whom the feed is for', answer.content.decode())
        self.assertEqual(self.post(feed=str(other.pk), date=self.today.isoformat(), target=PRODUCTION).status_code, 204)
        self.assertEqual(FeedingRecord.objects.filter(target=CLEANER).count(), 1)

    def test_lumpfish_put_in_today_leave_yesterdays_feed_the_salmons(self):
        self.stock(self.cage2, count=2000, weight='125', days_ago=10)
        self.stock(self.cage2, count=1000, weight='50', days_ago=0, species=self.lump)
        self.assertEqual(self.post(self.cage2).status_code, 204)
        self.assertEqual(FeedingRecord.objects.get(unit=self.cage2).target, PRODUCTION)

    def test_the_feed_of_lumpfish_alone_yesterday_is_theirs_though_salmon_came_today(self):
        self.stock(self.cage2, count=1000, weight='50', days_ago=10, species=self.lump)
        self.stock(self.cage2, count=2000, weight='125', days_ago=0)
        self.assertEqual(self.post(self.cage2, amount_kg='0.4').status_code, 204)
        self.assertEqual(FeedingRecord.objects.get(unit=self.cage2).target, CLEANER)

    def test_a_target_sent_for_fish_that_were_never_there_is_refused_not_changed(self):
        answer = self.post(self.t1, target=CLEANER)
        self.assertEqual(answer.status_code, 422)
        self.assertIn('T-01 holds no cleaner fish on', answer.content.decode())
        self.assertFalse(FeedingRecord.objects.exists())

    def test_a_voided_feed_of_the_lumpfish_is_entered_again_as_theirs(self):
        record = self.record(kilos='4', days_ago=1, unit=self.cage, feed=self.block, target=CLEANER)
        self.client.post(reverse('farm:feeding_void', args=[record.pk]), {'reason': 'typo'})
        self.cull()
        form = self.client.get(self.address, {'replaces': str(record.pk)}, headers={'X-Modal': '1'}).context['form']
        self.assertEqual((form['target'].value(), form['date'].value()), (CLEANER, self.day(1)))
        self.assertEqual(self.post(amount_kg='4', target=CLEANER, replaces=str(record.pk)).status_code, 204)
        self.assertEqual(FeedingRecord.objects.get(replaces=record).target, CLEANER)

    def test_the_feeds_that_suit_and_the_notice_are_of_that_days_fish(self):
        """The salmon weighed 125 g until today, 300 g since: yesterday's feed is compared with 125 g."""
        FeedSuitability.objects.create(feed=self.feed, species=self.salmon, growth_stage='all', max_weight_g=D(200))
        bigger = Feed.objects.create(name='Grower 6', code='GR-6', feed_type='grower')
        FeedSuitability.objects.create(feed=bigger, species=self.salmon, growth_stage='all', min_weight_g=D(200))
        stock_services.record_weighing(self.user, unit=self.cage, batch=self.salmon_batch, day=self.today, avg_weight_g=D(300))
        said = 'is not listed as suitable for'
        page = self.client.post(self.address, {**self.data(), 'feed': str(self.feed.pk), 'amount_kg': '1', 'target': PRODUCTION},
                                follow=True)
        self.assertNotContains(page, said)
        page = self.client.post(self.address, {**self.data(), 'feed': str(bigger.pk), 'amount_kg': '1', 'target': PRODUCTION},
                                follow=True)
        self.assertContains(page, f'{said} Atlantic salmon (SAL) at 125 g')      # not the 300 g of today


class EnterAgainTests(FeedingTestCase):
    def test_the_split_shown_is_of_the_day_the_voided_one_was_of(self):
        """Two batches of 500 kg until one lost 9,000 of its 10,000 fish 2 days ago: a feeding of 5 days ago is halved."""
        self.user.groups.add(role('Voids feedings', 'delete_feedingrecord'))
        second = self.stock(self.t1, count=10000, weight='50', days_ago=8)
        record = self.record(kilos='10', days_ago=5)
        stock_services.record_mortality(self.user, unit=self.t1, batch=second, day=self.day(2), count=9000, cause='disease')
        self.client.post(reverse('farm:feeding_void', args=[record.pk]), {'reason': 'typo'})
        shown = self.client.get(reverse('farm:feeding_record', args=[self.t1.pk]), {'replaces': str(record.pk)}).context['split']
        self.assertEqual((shown['day'], [share for _code, share in shown['parts']]), (self.day(5), [50, 50]))
        now = self.client.get(reverse('farm:feeding_record', args=[self.t1.pk])).context['split']
        self.assertEqual((now['day'], sorted(round(share) for _code, share in now['parts'])), (self.today, [9, 91]))


class AFeedingIsGivenTests(FeedingTestCase):
    """8-G5: no feeding of a time still to come, on the clock of the unit's site."""

    def at(self, moment, zone='Europe/Oslo'):
        Site.objects.filter(pk=self.bergen.pk).update(timezone=zone)
        self.t1 = Tank.objects.select_related('production_department__site').get(pk=self.t1.pk)
        return mock.patch('django.utils.timezone.now', return_value=moment)

    def test_a_time_later_than_now_is_refused_and_one_that_has_come_is_not(self):
        day = self.today
        with self.at(datetime.combine(day, time(11, 30), tzinfo=UTC), 'UTC'):
            self.assertEqual(self.refused(self.record, kilos='1', days_ago=0, time=time(11, 31))['time'],
                             ['The time cannot be in the future.'])
            self.record(kilos='1', days_ago=0, time=time(11, 30))
            self.record(kilos='1', days_ago=1, time=time(23, 59))                        # yesterday's evening
            self.client.force_login(self.user)          # the held moment may be longer after the set-up than a session lives
            answer = self.client.post(self.url(), {**self.data(date=day.isoformat(), time='14:00'), 'amount_kg': '1'},
                                      headers={'X-Modal': '1'})
            self.assertEqual((answer.status_code, answer.context['form'].errors['time']),
                             (422, ['The time cannot be in the future.']))
        self.assertEqual(FeedingRecord.objects.count(), 2)

    def test_in_the_hour_that_comes_twice_a_true_feeding_is_never_refused(self):
        """31.10.2027, 02:30 is there at 00:30 and at 01:30 UTC: entered at 00:40 UTC it was given ten minutes ago."""
        with self.at(datetime(2027, 10, 31, 0, 40, tzinfo=UTC)):
            day = local_today(self.t1)
            given = {'unit': self.t1, 'feed': self.feed, 'amount_kg': D(1), 'day': day}
            record_feeding(self.user, time=time(2, 30), **given)
            self.assertIn('time', self.refused(record_feeding, self.user, time=time(2, 45), **given))


@override_settings(ISLANDS_MANIFEST=MANIFEST)
class RecordsByDayTests(FeedingTestCase):
    def rows(self, **asked):
        page = self.client.get(reverse('farm:feeding_records'), {'view': 'days', **asked})
        return page, {(row['unit'].code, row['day']): row for row in page.context['day_rows']}

    def test_a_deleted_unit_keeps_its_days_marked_as_deleted(self):
        self.record(kilos='10', days_ago=3)
        stock_services.record_cull(self.user, unit=self.t1, batch=self.batch, day=self.day(2), count=10000, reason='sick')
        self.t1.soft_delete(self.user)
        page, rows = self.rows()
        self.assertEqual((rows[('T-01', self.day(3))]['given_kg'], page.context['given_kg']), (D(10), D(10)))
        self.assertEqual(re.findall(r'<span class="row-title">([^<]*)</span> <[^>]*ui-chip[^>]*>(?:<[^>]*>)*([^<]*)', page.content.decode()),
                         [('T-01', 'Deleted')] * len([key for key in rows if key[0] == 'T-01']))
        self.assertNotIn(self.t1.pk, [unit.pk for unit in page.context['choices']['unit']])
        later, rows = self.rows(**{'from': self.today.isoformat()})                 # gone before the days asked
        self.assertEqual(rows, {})
        chosen, rows = self.rows(unit=str(self.t1.pk))
        self.assertEqual({code for code, _day in rows}, {'T-01'})
        self.assertIn(self.t1.pk, [unit.pk for unit in chosen.context['choices']['unit']])
        nxt = self.client.get(reverse('farm:feeding_records'), {'view': 'days', 'ui': 'next'}).content.decode()
        self.assertIn('Deleted', nxt)

    def test_each_unit_ends_with_its_own_sites_today(self):
        """At 10:00 UTC Kiritimati is a day ahead of the company and Pago Pago a day behind."""
        moment = datetime.combine(self.today, time(10), tzinfo=UTC)
        for zone, days_ahead in (('Pacific/Kiritimati', 1), ('Pacific/Pago_Pago', -1), ('UTC', 0)):
            Site.objects.filter(pk=self.bergen.pk).update(timezone=zone)
            unit = Tank.objects.select_related('production_department__site').get(pk=self.t1.pk)
            with self.subTest(zone=zone), mock.patch('django.utils.timezone.now', return_value=moment):
                self.client.force_login(self.user)
                _page, rows = self.rows()
                self.assertEqual(max(day for _code, day in rows), local_today(unit))
                self.assertEqual(local_today(unit), self.today + timedelta(days=days_ahead))
