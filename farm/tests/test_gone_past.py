"""What was gone past can be read (the cross check's XCK-7): an inspector or a buyer asks why fish were moved, harvested or
treated in spite of a fast too short or a medicine withdrawal, and the farm answers from its pages, with the values the
person was shown. The pages said only that a warning was acknowledged; the values, the floors under a withdrawal and the
days it is counted from stood in the database alone."""
import csv
import io
from datetime import time
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client, SimpleTestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core import audit, sealing
from core.island_props import props_of
from core.language import save_account_language
from core.pagesays import unsaid
from core.testing import one_moment

from .. import withdrawal_gate as gate
from ..feeding import services as feeding_services
from ..handling import gone_past
from ..health import services as health_services, withdrawal
from ..models import (Feed, FeedingRecord, HandlingAcknowledgement, Medicine, ProbeDay, ProbeDayClosing, StockOperation, Treatment,
                      WaterMeasurement, WithdrawalAcknowledgement)
from ..stock import services as stock_services
from ..stock.dates import shown_date
from .helpers import going_on, may_record, point_of, role
from .test_health import HealthTestCase

PAGE = 'farm:warnings_gone_past'


class GonePastTestCase(HealthTestCase):
    def fed(self, days_ago, hour):
        feed = Feed.objects.get_or_create(name='Grower 3 mm', code='GROWER-3', feed_type='grower')[0]
        may_record(self.user, 'add_feedingrecord')
        return feeding_services.record_feeding(self.user, unit=self.t1, day=self.day(days_ago), feed=feed,
                                               amount_kg=Decimal('2'), time=time(hour))

    def treated_too_soon(self):
        """A bath after a fast of 6 of the 24 hours asked, gone on with."""
        self.fed(2, 18)
        bath = self.medicine(days=7)
        checked = health_services.handling([self.t1], self.day(1), 'bath')
        return self.treat(bath, 1, 1, handling_ack=checked.fingerprint)

    def combined(self):
        """Fish moved into T-02, whose own fish then wait for the bath of the fish moved (the guard's question, ticked)."""
        self.treat(self.medicine(name='Alpha Max vet.', days=7), 1, 1,
                   handling_ack=health_services.handling([self.t1], self.day(1), 'bath').fingerprint)
        other = self.stock(unit=self.t2, count=100)
        going_on(stock_services.record_transfer, self.user, source=self.t1, batch=self.batch, day=self.day(0),
                 legs=[(self.t2, 300)], reason='density')
        return other

    def assert_same_in_both_looks(self, name, **query):
        for language in ('en', 'nb', 'tr'):
            save_account_language(self.user, language)
            self.client.cookies['django_language'] = language
            with self.subTest(name=name, language=language, query=query), one_moment():
                old = self.client.get(reverse(name), {**query, 'ui': 'classic'}).content.decode()
                new = self.client.get(reverse(name), {**query, 'ui': 'next'}).content.decode()
                old = old.replace('ui=classic', 'ui=next').replace('ui%3Dclassic', 'ui%3Dnext')
                self.assertEqual(unsaid(old, [props_of(new, 'list-page')], new_html=new), [])

    def page(self, name=PAGE, **query):
        answer = self.client.get(reverse(name), {'ui': 'classic', **query})
        self.assertEqual(answer.status_code, 200)
        return answer


class SaidWithTheRecordTests(GonePastTestCase):
    def test_a_fast_too_short_is_said_with_its_treatment_and_the_values_stay_when_the_rule_changes(self):
        self.treated_too_soon()
        [row] = HandlingAcknowledgement.objects.all()
        said = (f'Last fed {shown_date(self.day(2))} 18:00 in T-01, 6.0 h before {shown_date(self.day(1))}: the treatment rule '
                'asks for 24 h.')
        self.assertContains(self.page('farm:treatments'), said)
        type(row.rule).objects.filter(pk=row.rule_id).update(min_fasting_hours=48, max_fasting_hours=None)
        self.assertContains(self.page('farm:treatments'), said)                 # what they were shown, not today's rule

    def test_fish_combined_with_held_fish_are_said_in_the_drawer_and_on_stock_records(self):
        other = self.combined()
        said = (f'Combined with fish in a medicine withdrawal, which {other.code} now waits for too: harvest from '
                f'{shown_date(self.day(-7))}. Given: Alpha Max vet.')
        self.assertContains(self.page('farm:stock_records'), said)
        self.assertContains(self.page('farm:production_units', unit=str(self.t2.pk)), said)

    def test_a_floor_is_listed_with_its_treatment_and_so_is_its_lifting(self):
        course = self.treat(self.medicine(days=7), 3, 3)
        moved = withdrawal.Moved(course, self.batch.pk, self.day(-9), withdrawal.end_of(course, self.batch.pk))
        with gate.opened('test fixture: a floor of a landing'):
            [floor] = health_services.set_floors([moved], 'landing', 'A new rule.')
        said = f'{self.batch.code}: not before {shown_date(self.day(-9))}, a floor set on {shown_date(self.today)}'
        self.assertContains(self.page('farm:treatments'), said)
        self.assertContains(self.page('farm:treatments'), 'A new rule.')
        going_on(health_services.lift_floor, self.user, floor, 'the vet says so')
        page = self.page('farm:treatments')
        self.assertContains(page, said)                                         # lifted, it stays: why the end was kept
        self.assertContains(page, f'Lifted on {shown_date(self.today)} by {self.user.get_username()}: the vet says so')


class PageTests(GonePastTestCase):
    def rows(self, **query):
        return self.page(**query).context['rows']

    def test_both_tables_stand_together_with_who_when_and_what_they_were_given_for(self):
        self.assertContains(self.page(), 'No warning gone past yet.')
        treatment = self.treated_too_soon()
        going_on(health_services.void_treatment, self.user, treatment, 'typed twice')
        released, fast = self.rows()
        self.assertEqual((released.kind, released.by, released.batches),
                         ('A withdrawal ended or made shorter', self.user.get_username(), (self.batch.code,)))
        self.assertIn(f'before the change it said harvest from {shown_date(self.day(-7))}.', released.said)
        self.assertIn('Given: Salmosan vet.', released.said)
        self.assertEqual((fast.kind, fast.batches, fast.voided), ('Fasting', (self.batch.code,), True))
        self.assertEqual(fast.record, f'Salmosan vet. · {shown_date(self.day(1))} · T-01')
        listed = self.client.get(fast.record_url + '&ui=classic')
        self.assertContains(listed, 'typed twice')                              # the voided treatment itself

    def test_the_filters_and_the_file(self):
        self.treated_too_soon()
        other = self.combined()
        self.assertEqual({row.kind for row in self.rows()}, {'Fasting', 'Medicine withdrawal'})
        self.assertEqual([row.batches for row in self.rows(batch=str(other.pk))], [(other.code,)])
        self.assertIn('Fasting', [row.kind for row in self.rows(batch=str(self.batch.pk))])
        self.assertEqual({row.kind for row in self.rows(kind='fasting')}, {'Fasting'})
        self.assertEqual(len(self.rows(batch='gone', kind='gone')), len(self.rows()))      # a stale link shows everything
        self.assertEqual(self.rows(**{'to': self.day(1).isoformat()}), [])              # gone past today, not yesterday
        self.assertEqual(len(self.rows(**{'from': self.today.isoformat()})), len(self.rows()))
        rows = list(csv.DictReader(io.StringIO(self.page(kind='fasting', format='csv').content.decode())))
        self.assertEqual({(row['warning'], row['fasted_hours'], row['required_hours'], row['batches']) for row in rows},
                         {('fasting', '6.0', '24', self.batch.code)})

    def test_read_with_treatments_read_and_the_record_linked_only_for_who_may_open_it(self):
        self.combined()
        reader = get_user_model().objects.create_user('inspektor', password='pw12345!')
        client = Client()
        client.force_login(reader)
        self.assertEqual(client.get(reverse(PAGE)).status_code, 403)
        reader.groups.add(role('Reads treatments', 'view_treatment'))
        page = client.get(reverse(PAGE), {'ui': 'classic'})
        self.assertEqual({row.record_url for row in page.context['rows']}, {''})
        self.assertNotIn('', {row.record_url for row in self.rows()})

    def test_a_page_costs_the_same_whatever_its_rows(self):
        self.treated_too_soon()

        def reads():
            with CaptureQueriesContext(connection) as found:
                self.page()
            return len(found)

        reads()                                                                 # what the first request loads once
        few = reads()
        for number in range(6):
            self.treat(self.medicine(name=f'Bath {number}', days=7), 1, 1,
                       handling_ack=health_services.handling([self.t1], self.day(1), 'bath').fingerprint)
        self.assertEqual((len(self.rows()), reads()), (7, few))

    def test_the_new_look_says_what_the_classic_page_says(self):
        self.assert_same_in_both_looks(PAGE)                                    # nothing yet
        self.treated_too_soon()
        self.combined()
        self.assert_same_in_both_looks(PAGE)
        self.assert_same_in_both_looks(PAGE, kind='held')                       # nothing matches
        for name in ('farm:treatments', 'farm:stock_records'):
            self.assert_same_in_both_looks(name)


class TemperatureDaysTests(GonePastTestCase):
    def setUp(self):
        super().setUp()
        may_record(self.user, 'view_watermeasurement')

    @gate.opened('test fixture: closed probe days straight in the database')
    def days(self):
        def made(days_ago, mean, counts=True, **fields):
            values = {'covered_seconds': 86400 if counts else 3600, 'hours': 24 if counts else 1, 'readings': 24,
                      'ranged': True, 'hours_needed': 18, 'hold_seconds': 3600, 'how': 'closed', **fields}
            return ProbeDay.objects.create(point=point_of(self.t1), day=self.day(days_ago), channel_no=1,
                                           mean_c=Decimal(mean), counts=counts, **values)
        ProbeDayClosing.objects.create(timezone='UTC', day=self.day(1), hours_needed=18, hold_seconds=3600,
                                       probe_days=1)
        return made(2, '9.5'), made(1, '30', counts=False), made(3, '4', voided_at=self.batch.created_at,
                                                                 voided_by=self.user, void_reason='The probe lay in air')

    def test_a_units_days_say_their_mean_whether_they_count_and_why_not(self):
        self.days()
        page = self.page('farm:temperature_days', unit=str(self.t1.pk))
        self.assertEqual([(row.day.day, row.not_counted) for row in page.context['rows']],
                         [(self.day(1), 'too little of the day was measured'), (self.day(2), '')])
        self.assertContains(page, '9.50 °C')
        self.assertContains(page, '1 of 24 hours with a good reading, 1.0 h covered (18 asked')
        self.assertContains(page, f'The days up to {shown_date(self.day(1))} are closed (UTC).')
        self.assertNotContains(page, 'The probe lay in air')
        page = self.page('farm:temperature_days', unit=str(self.t1.pk), voided='1')
        self.assertContains(page, 'The probe lay in air')
        self.assertEqual(self.page('farm:temperature_days', unit=str(self.t2.pk)).context['rows'], [])

    def test_it_is_linked_from_the_units_water_and_the_new_look_says_the_same(self):
        self.days()
        address = f"{reverse('farm:temperature_days')}?unit={self.t1.pk}"
        self.assertContains(self.client.get(reverse('farm:tank_water', args=[self.t1.pk]), {'ui': 'next'}), address)
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                self.assertContains(self.client.get(reverse('farm:water'), {'unit': str(self.t1.pk), 'ui': look}), address)
        self.assert_same_in_both_looks('farm:temperature_days', unit=str(self.t1.pk), voided='1')
        self.assert_same_in_both_looks('farm:temperature_days', unit=str(self.t2.pk))

    def test_a_person_without_the_water_samples_right_is_refused(self):
        reader = get_user_model().objects.create_user('inspektor', password='pw12345!')
        client = Client()
        client.force_login(reader)
        self.assertEqual(client.get(reverse('farm:temperature_days')).status_code, 403)


class RecordNamesTests(SimpleTestCase):
    def test_a_record_is_found_by_the_name_the_log_and_the_guard_store(self):
        """A kind renamed in its model and not here would no longer be named or linked, without a word."""
        self.assertEqual({audit.entity_type_of(model): sealing.seal_of(model) is not None for model in (
            StockOperation, Treatment, FeedingRecord, WaterMeasurement, Medicine)},
            {name: kind.sealed for name, kind in gone_past.RECORDS.items()})


class WithheldTests(GonePastTestCase):
    def test_no_row_of_either_table_can_be_edited_or_deleted_from_a_page(self):
        self.treated_too_soon()
        before = HandlingAcknowledgement.objects.count(), WithdrawalAcknowledgement.objects.count()
        self.assertEqual(self.client.post(reverse(PAGE), {'delete': '1'}).status_code, 200)
        self.assertEqual((HandlingAcknowledgement.objects.count(), WithdrawalAcknowledgement.objects.count()), before)
