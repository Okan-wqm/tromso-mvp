"""A count answers for every lot the book has in its location, at the moment it is recorded (INV-1 of the correctness
audit of 2026-12-26): a lot delivered after the dialog was drawn, or a dialog sent before its lots were listed, was
counted as 0 without a word. The dialog redraws the lots of the book and keeps the figures typed (INV-V2), and never
takes the figures typed for one location as another's (INV-V1)."""
import re
import uuid
from datetime import time

from django.urls import reverse

from farm.tests.helpers import rows_data

from .. import services
from ..models import InventoryOperation
from .helpers import D, StoreTestCase

MODAL = {'X-Modal': '1'}


class CountedLotsTests(StoreTestCase):
    """The service's half: what a count leaves out is refused and named, nothing is written."""

    def test_a_lot_the_count_does_not_list_is_refused_and_named(self):
        self.receive('1000', number='L1')
        self.receive('700', number='L2', days_ago=0)
        said = self.refused(services.count, self.user, location=self.store, day=self.today, lines=[(self.lot('L1'), D(990))])
        self.assertEqual(said, {'lines': ['The book also has Grower 4 (GR-4), lot L2 (700 kg) in WH-1: count it too, 0 '
                                          'when none is left.']})
        self.assertFalse(InventoryOperation.objects.filter(kind='count').exists())
        self.assertEqual((self.on_hand(self.store, 'L1'), self.on_hand(self.store, 'L2')), (1000, 700))

    def test_every_lot_left_out_is_named(self):
        self.receive('1000', number='L1')
        self.receive('700', number='L2')
        [said] = self.refused(services.count, self.user, location=self.store, day=self.today, lines=[])['lines']
        self.assertIn('lot L1 (1,000 kg)', said)
        self.assertIn('lot L2 (700 kg)', said)

    def test_a_lot_counted_as_none_left_is_taken(self):
        self.receive('1000', number='L1')
        self.receive('700', number='L2')
        services.count(self.user, location=self.store, day=self.today, lines=[(self.lot('L1'), D(990)), (self.lot('L2'), D(0))])
        self.assertEqual((self.on_hand(self.store, 'L1'), self.on_hand(self.store, 'L2')), (990, 0))
        self.assertStoreAddsUp()

    def test_only_what_the_book_has_at_the_counts_time_is_asked(self):
        """A lot that came after the count's time, one that left before it, and one of another location are not the
        count's to answer for."""
        self.receive('1000', number='L1')
        self.receive('40', number='GONE')
        services.write_off(self.user, location=self.store, lot=self.lot('GONE'), day=self.day(5), quantity=D(40), reason='damaged')
        self.receive('700', number='LATER', days_ago=1)
        self.receive('30', number='SILO', location=self.silo)
        services.count(self.user, location=self.store, day=self.day(3), at=time(18, 0), lines=[(self.lot('L1'), D(990))])
        self.assertEqual((self.on_hand(self.store, 'LATER'), self.on_hand(self.silo, 'SILO')), (700, 30))
        self.assertStoreAddsUp()


class CountDialogTests(StoreTestCase):
    """The dialog's half: the lots are the book's, redrawn, with the figures typed."""

    url = property(lambda self: reverse('inventory:count'))

    def rows(self, page):
        """[(lot number, the book's quantity, the figure in its box)] as the dialog shows them."""
        return [(lot.number, book, line['quantity'].value()) for line, lot, book in page.context['pairs']]

    def sent(self, page, *figures, **fields):
        """What the dialog drawn in `page` sends with `figures` typed in its boxes, in order."""
        form, pairs = page.context['form'], page.context['pairs']
        return {'token': str(uuid.uuid4()), 'date': self.today.isoformat(), 'at': '', 'notes': '',
                'location': str(form['location'].value() or ''),
                'listed': re.search(r'name="listed" value="([^"]*)"', page.content.decode() + 'name="listed" value=""')[1],
                **rows_data('lots', [{'lot': str(lot.pk), 'quantity': figure}
                                     for (_line, lot, _book), figure in zip(pairs, figures, strict=True)], initial=len(pairs)),
                **rows_data('found', []), **fields}

    def drawn(self, location=None):
        return self.client.get(self.url, {'location': str((location or self.store).pk)}, headers=MODAL)

    def test_a_lot_delivered_while_the_dialog_was_open_is_drawn_with_the_figures_kept(self):
        self.receive('1000', number='L1')
        data = self.sent(self.drawn(), '990')
        self.receive('700', number='L2', days_ago=0)
        refused = self.client.post(self.url, data, headers=MODAL)
        self.assertContains(refused, 'The book also has Grower 4 (GR-4), lot L2 (700 kg) in WH-1', status_code=422)
        self.assertCountEqual(self.rows(refused), [('L1', D(1000), '990'), ('L2', D(700), '')])
        self.assertFalse(InventoryOperation.objects.filter(kind='count').exists())
        figures = {'L1': '990', 'L2': '695'}
        again = self.sent(refused, *[figures[number] for number, _book, _typed in self.rows(refused)])
        self.assertEqual(self.client.post(self.url, again, headers=MODAL).status_code, 204)
        self.assertEqual((self.on_hand(self.store, 'L1'), self.on_hand(self.store, 'L2')), (990, 695))
        self.assertStoreAddsUp()

    def test_a_dialog_sent_before_its_lots_were_listed_records_nothing(self):
        self.receive('1000', number='L1')
        empty = self.client.get(self.url, headers=MODAL)
        refused = self.client.post(self.url, self.sent(empty, location=str(self.store.pk)), headers=MODAL)
        self.assertEqual(refused.status_code, 422)
        self.assertEqual(self.rows(refused), [('L1', D(1000), '')])
        self.assertFalse(InventoryOperation.objects.filter(kind='count').exists())

    def test_a_lot_voided_while_the_dialog_was_open_is_said(self):
        self.receive('1000', number='L1')
        gone = self.receive('700', number='L2')
        page = self.drawn()
        data = self.sent(page, *['5' for _row in page.context['pairs']])
        services.void(self.user, gone, 'typed twice')
        refused = self.client.post(self.url, data, headers=MODAL)
        self.assertContains(refused, 'Lot L2 was voided.', status_code=422)
        self.assertEqual(self.rows(refused), [('L1', D(1000), '5')])

    def test_a_redrawn_dialog_keeps_the_figures_typed(self):
        """INV-V2: answering "What time was it counted?" (a draft) emptied every box."""
        self.receive('1000', number='L1')
        self.receive('500', number='L2')
        page = self.drawn()
        numbers = [number for number, _book, _typed in self.rows(page)]
        typed = {'L1': '990,5', 'L2': '480'}
        data = self.sent(page, *[typed[number] for number in numbers], date=self.day(1).isoformat())
        draft = self.client.post(self.url, {**data, 'at': '18:00', '_draft': 'at'}, headers=MODAL)
        self.assertEqual({number: figure for number, _book, figure in self.rows(draft)}, typed)

    def test_a_figure_typed_for_a_lot_the_book_does_not_have_then_stays(self):
        """The time moved to before the lot came: the figure typed for it is kept beside a book of 0, never dropped."""
        self.receive('1000', number='L1', days_ago=1)
        data = self.sent(self.drawn(), '990', date=self.day(3).isoformat())
        draft = self.client.post(self.url, {**data, 'at': '08:00', '_draft': 'at'}, headers=MODAL)
        self.assertEqual(self.rows(draft), [('L1', 0, '990')])

    def test_a_day_it_cannot_read_keeps_the_figures_and_says_no_book(self):
        self.receive('1000', number='L1')
        data = self.sent(self.drawn(), '990', date='31.13.2026')
        for posted in (data, {**data, '_draft': 'date'}):
            page = self.client.post(self.url, posted, headers=MODAL)
            self.assertEqual(self.rows(page), [('L1', None, '990')])
            self.assertNotContains(page, 'The book has nothing in this location', status_code=page.status_code)

    def test_a_wrong_figure_is_said_beside_the_book_of_now(self):
        self.receive('1000', number='L1')
        refused = self.client.post(self.url, self.sent(self.drawn(), 'many'), headers=MODAL)
        self.assertContains(refused, 'Enter a number.', status_code=422)
        self.assertEqual(self.rows(refused), [('L1', D(1000), 'many')])

    def test_figures_typed_for_one_location_are_never_recorded_as_anothers(self):
        """INV-V1: the location changed, its lots not drawn yet (a slow or lost redraw), the count sent: the store's 990 kg
        were stored as the silo's."""
        self.receive('1000', number='L1')
        self.receive('300', number='L1', location=self.silo, days_ago=9)
        data = self.sent(self.drawn(), '990', location=str(self.silo.pk))
        refused = self.client.post(self.url, data, headers=MODAL)
        self.assertContains(refused, 'The dialog did not show the lots of SI-1 yet, so nothing was recorded.', status_code=422)
        self.assertEqual(self.rows(refused), [('L1', D(300), '')])               # the silo's, no figure of the store's
        self.assertFalse(InventoryOperation.objects.filter(kind='count').exists())
        self.assertEqual(self.client.post(self.url, self.sent(refused, '295'), headers=MODAL).status_code, 204)
        self.assertEqual((self.on_hand(self.store, 'L1'), self.on_hand(self.silo, 'L1')), (1000, 295))
        self.assertStoreAddsUp()

    def test_another_location_chosen_is_drawn_without_the_figures_of_the_first(self):
        self.receive('1000', number='L1')
        self.receive('300', number='L1', location=self.silo, days_ago=9)
        data = self.sent(self.drawn(), '990', location=str(self.silo.pk), _draft='location')
        draft = self.client.post(self.url, data, headers=MODAL)
        self.assertEqual(self.rows(draft), [('L1', D(300), '')])

    def test_an_empty_location_is_counted_only_once_its_dialog_said_so(self):
        """A location chosen and sent before it was drawn, the book empty there: nobody had read that it holds nothing."""
        empty = self.client.get(self.url, headers=MODAL)
        refused = self.client.post(self.url, self.sent(empty, location=str(self.silo.pk)), headers=MODAL)
        self.assertContains(refused, 'The book has nothing in this location at that time.', status_code=422)
        self.assertEqual(self.client.post(self.url, self.sent(refused), headers=MODAL).status_code, 204)
        self.assertEqual(InventoryOperation.objects.get().location, self.silo)
