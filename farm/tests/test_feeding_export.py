"""The feeding records as a file (farm/feeding/export.py; the owner's suggestions, D7): what the list's filters choose, each with the
batches it fed, as the database stood at one moment."""
import csv
import io
import threading
from datetime import time
from decimal import Decimal as D
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils.html import escape

from core import sealing
from inventory.tests.test_feed_plan import ConfidentialWorld

from ..feeding import export, read, services
from ..models import FeedingRecord
from ..models.feeding import FeedTarget
from ..stock.dates import shown_date
from .helpers import role
from .test_cleaner_fish import CleanerFishTestCase

MANIFEST = str(Path(__file__).resolve().parents[2] / 'core' / 'testdata' / 'islands-prodrest-manifest.json')
URL = reverse('farm:feeding_records')


def rows_of(client, **query):
    response = client.get(URL, {'format': 'csv', **query})
    assert response.headers['Content-Type'] == 'text/csv; charset=utf-8', response
    return list(csv.DictReader(io.StringIO(response.content.decode())))


@override_settings(ISLANDS_MANIFEST=MANIFEST)
class FeedingFileTests(CleanerFishTestCase):
    """T-01: salmon of 50 g, twenty days. C-01: salmon and lumpfish, ten days."""

    def rows(self, **query):
        return rows_of(self.client, **query)

    def test_a_row_a_feeding_with_the_batches_it_fed_and_who(self):
        second = self.stock(self.t1, count=5000, weight='50', days_ago=5)
        record = self.record(kilos='12.5', time=time(8, 30), meals=3, notes='=1+1')
        self.feed.pellet_size_mm = D('4')
        self.feed.save()
        [row] = self.rows()
        codes = ' + '.join(sorted([self.batch.code, second.code]))
        self.assertEqual({name: row[name] for name in ('feeding', 'date', 'time', 'site', 'unit', 'batches', 'fed_to', 'feed', 'feed_code',
                                                       'given_kg', 'meals', 'feeder', 'notes', 'accepted', 'recorded_by', 'voided_by')},
                         {'feeding': str(record.pk), 'date': self.day(1).isoformat(), 'time': '08:30', 'site': 'Bergen', 'unit': 'T-01',
                          'batches': codes, 'fed_to': 'production', 'feed': 'Grower 4', 'feed_code': 'GR-4', 'given_kg': '12.500',
                          'meals': '3', 'feeder': '', 'notes': "'=1+1", 'accepted': '', 'recorded_by': 'ali', 'voided_by': ''})
        self.assertEqual(D(row['pellet_mm']), 4)
        self.assertRegex(row['recorded_at_utc'], r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$')

    def test_the_filters_of_the_list_choose_and_a_voided_one_says_why(self):
        salmon = self.record(kilos='3', unit=self.cage, days_ago=2)
        lump = self.record(kilos='1', unit=self.cage, days_ago=2, feed=self.block, target=FeedTarget.CLEANER_FISH)
        tank, wrong = self.record(kilos='2', days_ago=1), self.record(kilos='9', days_ago=3)
        services.void_feeding(self.user, wrong, 'Typed wrong')
        for query, expected in (({}, {salmon, lump, tank}), ({'unit': self.cage.pk}, {salmon, lump}), ({'feed': self.block.pk}, {lump}),
                                ({'batch': self.salmon_batch.pk}, {salmon}), ({'site': self.fjord.pk}, {salmon, lump}),
                                ({'from': self.day(1).isoformat()}, {tank}), ({'voided': '1'}, {salmon, lump, tank, wrong})):
            page = self.client.get(URL, {'ui': 'classic', **query})
            rows = self.rows(**query)
            self.assertEqual({row['feeding'] for row in rows}, {str(record.pk) for record in expected}, query)
            self.assertEqual([row['feeding'] for row in rows], [str(row['record'].pk) for row in page.context['rows']])      # the same order
            self.assertEqual([row['batches'] for row in rows],
                             [' + '.join(batch.code for batch in row['batches']) for row in page.context['rows']])
            self.assertEqual(sum(D(row['given_kg']) for row in rows if not row['voided_by']), page.context['kilos'])
        [voided] = [row for row in self.rows(voided='1') if row['feeding'] == str(wrong.pk)]
        self.assertEqual((voided['voided_by'], voided['void_reason']), ('ali', 'Typed wrong'))
        self.assertTrue(voided['voided_at_utc'])

    def test_the_page_offers_both_files_and_says_the_days_in_them(self):
        self.record(days_ago=6)
        self.record(days_ago=1)
        for look in ('classic', 'next'):
            page = self.client.get(URL, {'unit': str(self.t1.pk), 'ui': look})
            html = page.content.decode().replace('\\u0026', '&amp;')
            self.assertIn(f'The feedings chosen from {shown_date(self.day(6))} to {shown_date(self.day(1))} are in the file.', html)
            self.assertNotIn('A file holds at most', html)
            for form in export.FILES:
                address = page.context['files'][form]
                self.assertIn(escape(address), html)
                name = f'feedings-{self.day(6).isoformat()}-{self.day(1).isoformat()}{"-excel" if form == "excel" else ""}.csv'
                self.assertIn(name, self.client.get(address).headers['Content-Disposition'])
            self.assertNotContains(self.client.get(URL, {'from': self.day(0).isoformat(), 'ui': look}), 'are in the file')     # none
        self.assertEqual(self.rows(**{'from': self.day(0).isoformat()}), [])

    def test_a_longer_time_gives_its_last_days_and_says_so(self):
        for days_ago in (1, 5, 8):
            self.record(days_ago=days_ago)
        with mock.patch.object(export, 'FILE_DAYS', 5):
            for look in ('classic', 'next'):
                said = self.client.get(URL, {'ui': look}).content.decode()
                self.assertIn(f'The feedings chosen from {shown_date(self.day(5))} to {shown_date(self.day(1))} are in the file. '
                              'A file holds at most 5 days: choose the days of earlier feedings', said)
            self.assertEqual([row['date'] for row in self.rows()], [self.day(1).isoformat(), self.day(5).isoformat()])
            self.assertEqual([row['date'] for row in self.rows(to=self.day(6).isoformat())], [self.day(8).isoformat()])

    def test_it_reads_as_much_for_many_feedings_as_for_one_and_only_for_who_may_read_them(self):
        self.record(days_ago=9)
        self.rows()
        with CaptureQueriesContext(connection) as one:
            self.rows()
        for days_ago in range(1, 9):
            self.record(days_ago=days_ago)
        with CaptureQueriesContext(connection) as many:
            self.assertEqual(len(self.rows()), 9)
        self.assertEqual(len(many), len(one))
        someone = get_user_model().objects.create_user('kari', password='x')
        someone.groups.add(role('No feedings', 'view_tank'))
        self.client.force_login(someone)
        self.assertEqual(self.client.get(URL, {'format': 'csv'}).status_code, 403)


class HiddenWorkTests(ConfidentialWorld, TestCase):
    def test_a_feeding_of_confidential_work_is_in_the_file_of_its_team_alone(self):
        feeds = role('Feeds', 'view_feedingrecord', 'add_feedingrecord')
        for person in (self.user, self.lead):
            person.groups.add(feeds)
        lead = get_user_model().objects.get(pk=self.lead.pk)
        with sealing.as_viewer(lead):
            hidden = services.record_feeding(lead, unit=self.t4, day=self.today, feed=self.f2, amount_kg=D(1))
            open_one = services.record_feeding(lead, unit=self.t3, day=self.today, feed=self.f2, amount_kg=D(1))
        found = {}
        for person in (self.user, self.lead):
            self.client.force_login(person)
            found[person.username] = {row['feeding'] for row in rows_of(self.client)}
        self.assertEqual(found, {self.user.username: {str(open_one.pk)}, 'lead': {str(open_one.pk), str(hidden.pk)}})


class OneMomentTests(ConfidentialWorld, TransactionTestCase):
    """Outside a test's own transaction, as a request runs; the database is put back after it (serialized_rollback)."""
    serialized_rollback = True

    def test_a_feeding_saved_while_the_file_is_read_is_not_in_it_without_its_batches(self):
        boss = get_user_model().objects.create_superuser('boss', 'boss@example.com', 'eski-sifre-123')
        self.client.force_login(boss)
        with sealing.as_viewer(boss):
            services.record_feeding(boss, unit=self.t2, day=self.today, feed=self.f1, amount_kg=D(1))
        original, failed = read.batches_fed, []

        def save():                                       # on the thread's own connection, committed there
            try:
                with sealing.as_viewer(boss):
                    services.record_feeding(boss, unit=self.t1, day=self.today, feed=self.f1, amount_kg=D(2))
            except Exception as error:                    # reported in the test's own thread
                failed.append(error)
            finally:
                connection.close()

        def then_another(records):
            found = original(records)
            writer = threading.Thread(target=save)
            writer.start()
            writer.join()
            return found

        before = {str(pk) for pk in FeedingRecord.objects.values_list('pk', flat=True)}
        with mock.patch.object(read, 'batches_fed', then_another):
            rows = rows_of(self.client)
        self.assertEqual(failed, [])
        self.assertEqual({row['feeding'] for row in rows}, before)
        self.assertEqual([row for row in rows if not row['batches']], [])
        self.assertEqual(len(rows_of(self.client)), len(before) + 1)
