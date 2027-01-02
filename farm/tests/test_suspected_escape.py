"""A suspected escape is recorded before anybody has counted (akvakulturdriftsforskriften § 38, read on lovdata 2027-01-02: told to
Fiskeridirektoratet at once, "når mistanke om rømming foreligger"). The dialog wanted a number and a cause, so a keeper invented one:
it left the book and stood in the notice. Without a number no fish leave the book, nothing it feeds moves, and the save says what is to
be told now."""
import csv
import io
import uuid
from decimal import Decimal

from django.urls import reverse

from core.models import AuditLog

from ..feeding import read as feeding_read
from ..models import EscapeRecord, StockMovement, StockOperation
from ..stock import again, integrity, read, services
from .test_stock import StockTestCase

MODAL = {'X-Modal': '1'}


class SuspectedEscapeTests(StockTestCase):
    def setUp(self):
        super().setUp()
        self.batch = self.stock(count=2000, weight='125', days_ago=10)
        self.url = reverse('farm:stock_escape', args=[self.t1.pk])
        self.client.force_login(self.user)

    def post(self, look='next', **fields):
        return self.client.post(f'{self.url}?ui={look}', {
            'token': str(uuid.uuid4()), 'batch': str(self.batch.pk), 'date': self.day(1).isoformat(), 'count': '', 'cause': '',
            'found_time': '', 'health_status': '', 'recaptured': '', 'notes': '', **fields}, headers=MODAL)

    def suspected(self, **fields):
        return services.record_escape(self.user, unit=self.t1, batch=self.batch, day=self.day(2), count=None, cause='', suspected=True,
                                      **fields)

    def book(self):
        """Every figure the ledger gives of the fish, to be the same with and without a suspicion nobody counted."""
        stock = feeding_read.with_estimates(read.stock_of([self.t1]))[self.t1.pk]
        [share] = stock.shares
        return (share.count, share.biomass_kg, share.last_weighed, share.sample, share.deaths, share.lots, stock.held_kg, stock.density)

    def test_it_is_saved_without_a_number_or_a_cause_and_no_fish_leave_the_book(self):
        before = self.book()
        self.assertEqual(self.post(suspected='on').status_code, 204)
        record = EscapeRecord.objects.get()
        line = StockMovement.objects.get(operation=record.operation)
        self.assertEqual((record.suspected, record.cause, line.count_delta, line.reason), (True, '', 0, 'escape'))
        self.assertEqual(self.book(), before)
        self.assertEqual(integrity.problems(), [])
        self.assertStockAddsUp()

    def test_the_save_says_what_must_be_told_at_once_and_what_to_do_next(self):
        self.post(suspected='on')
        for look in ('next', 'classic'):
            page = self.client.get(reverse('farm:production_units'), {'unit': str(self.t1.pk), 'ui': look})
            if look == 'next':
                recorded, tell = [str(message) for message in page.context['messages']]
                self.assertTrue(recorded.startswith(f'Suspected escape of {self.batch.code} from T-01 recorded.'), recorded)
                self.assertIn('2,000 fish', recorded)
                self.assertIn('Tell Fiskeridirektoratet now: an escape is reported at once, also when it is only suspected '
                              '(akvakulturdriftsforskriften § 38).', tell)
                self.assertIn('no fish have left the book. When the number is known, void this record and enter it again with it.', tell)
            self.assertContains(page, 'Suspected escape · number of fish not known, none have left the book')
            self.assertNotContains(page, '0 fish of')

    def test_a_certain_one_still_wants_its_number_and_its_cause(self):
        answer = self.post()
        self.assertEqual((answer.status_code, set(answer.context['form'].errors)), (422, {'count', 'cause'}))
        self.assertEqual(self.post(suspected='on', count='50').status_code, 204)        # an estimate leaves the book, as before
        self.assertEqual(self.fish(self.t1), 1950)
        self.assertEqual(self.post(count='5', cause='A hole').status_code, 204)
        page = self.client.get(reverse('farm:production_units'), {'unit': str(self.t1.pk)})
        self.assertIn('Start catching the fish again at once (§ 39).', ' '.join(map(str, page.context['messages'])))

    def test_counted_it_is_entered_again_with_the_number(self):
        operation = self.suspected(health_status='Healthy')
        services.void(self.user, operation, 'Counted')
        fields, _rows = again.initial(StockOperation.all_objects.get(pk=operation.pk))
        self.assertNotIn('count', fields)
        self.assertTrue(fields['suspected'])
        answer = self.post(count='40', cause='A hole', replaces=str(operation.pk), date=self.day(2).isoformat())
        self.assertEqual(answer.status_code, 204, answer.content[:2000])
        self.assertEqual(self.fish(self.t1), 1960)

    def test_the_same_suspicion_recorded_twice_is_asked_about(self):
        self.assertEqual(self.post(suspected='on').status_code, 204)
        again_ = self.post(suspected='on')                             # sent once more, by a second press or a second person
        self.assertEqual(again_.status_code, 422)
        self.assertIn('A suspected escape from T-01 on', ' '.join(again_.context['form'].errors['unusual_ack']))
        self.assertEqual(EscapeRecord.objects.count(), 1)

    def test_what_is_recorded_after_it_reads_as_without_it(self):
        self.suspected()
        services.record_weighing(self.user, unit=self.t1, batch=self.batch, day=self.day(1), avg_weight_g=Decimal(130))
        services.record_transfer(self.user, source=self.t1, batch=self.batch, day=self.day(1), legs=[(self.t2, 500)], reason='density', ack=True)
        stock = read.stock_of([self.t1, self.t2])
        self.assertEqual([(stock[unit.pk].count, stock[unit.pk].avg_weight_g) for unit in (self.t1, self.t2)], [(1500, 130), (500, 130)])
        self.assertStockAddsUp()

    def test_a_unit_without_the_fish_is_refused(self):
        services.record_transfer(self.user, source=self.t1, batch=self.batch, day=self.day(5), legs=[(self.t2, 2000)], reason='density', ack=True)
        self.assertEqual(self.refused(self.suspected)['count'], [f'No fish of {self.batch.code} are in T-01 on '
                                                                 f'{services.shown_date(self.day(2))}.'])

    def test_the_log_and_the_file_say_no_number(self):
        operation = self.suspected()
        entry = AuditLog.objects.get(entity_type='stock operation', entity_id=str(operation.pk))
        self.assertIn('the number of fish not known yet, none left the book', entry.changes['Stock lines'][1])
        self.assertEqual(str(operation), f'Suspected escape from T-01, {str(operation).split(", ", 1)[1]}')
        file = self.client.get(reverse('farm:stock_records'), {'format': 'csv'})
        row = [row for row in csv.DictReader(io.StringIO(b''.join(file).decode('utf-8-sig'))) if row['operation'] == 'escape'][0]
        self.assertEqual((row['fish'], row['escape_suspected'], row['escape_cause']), ('', 'yes', ''))
