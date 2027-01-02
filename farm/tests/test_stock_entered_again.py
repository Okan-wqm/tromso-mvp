"""A voided stock operation entered again in its place (audit STK-3; farm/stock/again.py). Operations have a day and no
time, and the fold takes a day's in the order they were entered: a weighing recorded at 08:00 with a wrong figure,
voided and entered again at 16:00, was read after everything recorded in between. Half the fish had moved at 11:00: they
kept the weight from before the weighing (100 g instead of 150), and their feed, density and dose with it.

Now the voided one's line offers "Enter again": its dialog opens with what it said, and the new one keeps its place in
the day. Void and new record, each with who, when and why; once; the voided one stays in the history."""
from datetime import timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils.html import escape

from core.models import AuditLog
from farm import withdrawal_gate

from ..models import StockOperation
from ..stock import read, services, unusual
from .helpers import make_facility, no_rise_judged, role
from .test_stock import StockTestCase, make_unit

D = Decimal
MODAL = {'X-Modal': '1'}


def shape(operation):
    """An operation as it is stored, without its identity: its lines and its records."""
    def record(name, *fields):
        found = getattr(operation, name, None)
        return tuple(getattr(found, field) for field in fields) if found is not None else None
    return (operation.kind, operation.date, operation.notes, [
        (line.unit.code, line.kind, line.count_delta, line.avg_weight_g, line.measured_weight_kg, line.pair, line.reason,
         line.size_class, line.sample_count, line.sample_weight_kg) for line in operation.movements.order_by('pk')],
        record('harvest_record', 'facility_id', 'transport_id', 'vessel', 'purpose', 'emptied'),
        record('escape_record', 'suspected', 'found_time', 'cause', 'health_status', 'recaptured'),
        record('delivery_record', 'destination', 'destination_site_number'), record('opening_balance', 'document'))


class EnteredAgainCase(StockTestCase):
    def setUp(self):
        super().setUp()
        no_rise_judged()
        self.batch = self.stock(count=1000, weight='100', days_ago=10)

    def average(self, unit):
        return read.stock_of([unit])[unit.pk].avg_weight_g

    def weigh(self, average, days_ago=3, **fields):
        return services.record_weighing(self.user, unit=self.t1, batch=self.batch, day=self.day(days_ago),
                                        avg_weight_g=D(average), **fields)

    def move(self, count=500, days_ago=3, unit=None, **fields):
        return services.record_transfer(self.user, source=self.t1, batch=self.batch, day=self.day(days_ago),
                                        legs=[(unit or self.t2, count)], reason='density', **fields)

    def void(self, operation, reason='typed 510 for 150'):
        services.void(self.user, operation, reason)
        operation.refresh_from_db()
        return operation


class PlaceInTheDayTests(EnteredAgainCase):
    def test_a_weighing_corrected_after_the_fish_were_moved_is_read_before_the_move(self):
        weighed = self.weigh(510)
        self.move()
        self.void(weighed)
        again = self.weigh(150, replaces=weighed)
        self.assertEqual((self.average(self.t1), self.average(self.t2)), (150, 150))        # 150 and 100 before
        self.assertEqual((again.replaces, again.place), (weighed, weighed.movements.get().pk))
        self.assertStockAddsUp()

    def test_what_stays_is_counted_at_its_place_not_after_the_days_later_moves(self):
        """Each was refused: the book of the day's end has the fish that left after it no more, and those that came."""
        with self.subTest('the rest of a grading, weighed and moved on after it'):
            def grade(weight, **fields):
                return services.record_grading(
                    self.user, source=self.t1, batch=self.batch, day=self.day(6), outputs=[(self.t2, 100, D(weight), 'Large')],
                    remainder_avg_weight_g=D(90), **fields)
            graded = grade(900)
            self.move(900, days_ago=6, unit=make_unit('T-03', self.hall))
            again = grade(190, replaces=self.void(graded))
            self.assertEqual([line.avg_weight_g for line in again.movements.filter(kind='weighing')], [D(90)])
            self.assertEqual((read.unit_counts([self.t1]).get(self.t1.pk, 0), self.average(self.t2)), (0, 190))
        with self.subTest('fish a recount found, before the rest of the unit was moved'):
            def found(count, **fields):
                return services.record_count_correction(self.user, unit=self.t2, batch=self.batch, day=self.day(5),
                                                        count_delta=count, reason='counted again', **fields)
            recount = found(7)
            services.record_transfer(self.user, source=self.t2, batch=self.batch, day=self.day(5), legs=[(self.t1, 100)],
                                     reason='density')
            found(5, replaces=self.void(recount))
            self.assertEqual(read.unit_counts([self.t1, self.t2]), {self.t1.pk: 100, self.t2.pk: 5})
        with self.subTest('a harvest of every fish, before more came'):
            def harvest(count, **fields):
                return services.record_harvest(self.user, unit=self.t1, batch=self.batch, day=self.day(4), count=count,
                                               measured_weight_kg=D(19), facility=self.facility, everything=True, **fields)
            self.facility = make_facility()
            emptied = harvest(95)
            services.record_transfer(self.user, source=self.t2, batch=self.batch, day=self.day(4), legs=[(self.t1, 5)],
                                     reason='density')
            again = harvest(90, replaces=self.void(emptied))
            self.assertEqual(sorted(line.count_delta for line in again.movements.all()), [-90, -10])          # not 15 lost
            self.assertEqual(read.unit_counts([self.t1])[self.t1.pk], 5)
        self.assertStockAddsUp()

    def test_a_loss_is_judged_of_the_fish_there_at_its_place(self):
        dead = self.mortality(self.batch, 100, days_ago=3)
        self.move(600)
        self.void(dead)
        self.mortality(self.batch, 50, days_ago=3, replaces=dead, answer=unusual.Answer())        # 50 of 1,000, not of 400

    def test_one_corrected_twice_keeps_the_first_ones_place(self):
        first = self.weigh(510)
        self.move()
        second = self.weigh(150, replaces=self.void(first))
        third = self.weigh(160, replaces=self.void(second))
        self.assertEqual(third.place, first.movements.get().pk)
        self.assertEqual((self.average(self.t1), self.average(self.t2)), (160, 160))

    def test_a_new_record_and_one_moved_to_another_day_come_after_what_is_recorded(self):
        weighed = self.weigh(510)
        self.move()
        self.void(weighed)
        moved = self.weigh(150, days_ago=2, replaces=weighed)       # it was the day after
        self.assertIsNone(moved.place)
        self.assertEqual((self.average(self.t1), self.average(self.t2)), (150, 100))
        self.void(moved)
        self.assertIsNone(self.weigh(150).place)
        self.assertEqual((self.average(self.t1), self.average(self.t2)), (150, 100))

    def test_a_grading_and_a_move_corrected_before_a_later_weighing_of_the_day(self):
        moved = self.move(count=50)
        self.weigh(200)
        self.void(moved, 'typed 50 for 500')
        self.move(count=500, replaces=moved)
        self.assertEqual((self.average(self.t1), self.average(self.t2)), (200, 100))    # they left before the weighing

    def test_the_log_names_the_one_it_is_in_place_of(self):
        weighed = self.weigh(510)
        self.void(weighed)
        self.weigh(150, replaces=weighed)
        entry = AuditLog.objects.filter(entity_type='stock operation', action='create').latest('created_at')
        self.assertEqual(entry.changes['Entered again in place of'], [None, services.label(weighed)])


class WhatIsTakenTests(EnteredAgainCase):
    SAID = {'replaces': ['Only a voided operation of the same kind is entered again in its place, once.']}

    def test_only_a_voided_one_of_the_same_kind_and_once(self):
        weighed = self.weigh(510)
        self.assertEqual(self.refused(self.weigh, 150, replaces=weighed), self.SAID)            # still counted
        self.void(weighed)
        self.assertEqual(self.refused(self.move, replaces=weighed), self.SAID)
        self.weigh(150, replaces=weighed)
        self.assertEqual(self.refused(self.weigh, 151, replaces=weighed), self.SAID)            # once
        self.assertEqual(StockOperation.all_objects.filter(replaces=weighed).count(), 1)

    def test_an_escape_is_no_count_correction_and_a_stocking_no_opening_balance(self):
        lost = services.record_escape(self.user, unit=self.t1, batch=self.batch, day=self.day(2), count=5, cause='A hole')
        self.void(lost)
        self.assertEqual(self.refused(
            services.record_count_correction, self.user, unit=self.t1, batch=self.batch, day=self.day(2), count_delta=-5,
            reason='counted again', replaces=lost), self.SAID)
        services.record_escape(self.user, unit=self.t1, batch=self.batch, day=self.day(2), count=6, cause='A hole',
                               replaces=lost)


class EnterAgainPageTests(EnteredAgainCase):
    """The link of the drawer and the dialog it opens."""

    def drawer(self, unit=None):
        page = self.client.get(reverse('farm:production_units'), {'unit': str((unit or self.t1).pk)})
        return {item['operation'].pk: item for item in page.context['history']}, page

    def posted(self, url):
        """What the dialog at `url` would send as it opened."""
        opened = self.client.get(url, headers=MODAL)
        self.assertEqual(opened.status_code, 200)
        data = {}
        for form in [opened.context['form'], *(opened.context.get('rows') or [])]:
            for field in form:
                value = field.value()
                if value not in (None, False, ''):
                    data[field.html_name] = field.field.widget.format_value(value) if hasattr(
                        field.field.widget, 'format_value') and not isinstance(value, bool) else value
                    if isinstance(data[field.html_name], (list, tuple)):
                        data[field.html_name] = data[field.html_name][0]
        if opened.context.get('rows'):
            management = opened.context['rows'].management_form
            data.update({field.html_name: field.value() for field in management})
        return opened, data

    def test_every_kind_opens_with_what_it_said_and_saves_the_same_again(self):
        t3, t4 = make_unit('T-03', self.hall), make_unit('T-04', self.hall)
        who = {'unit': self.t1, 'batch': self.batch}
        on = {**who, 'day': self.day(2)}
        records = {
            'mortality': lambda: services.record_mortality(self.user, **on, count=7, cause='handling',
                                                           measured_weight_kg=D('0.6'), notes='By the inlet'),
            'cull': lambda: services.record_cull(self.user, **on, count=8, reason='injured', notes='Fin rot', method='blow'),
            'weighing': lambda: services.record_weighing(self.user, **on, sample_count=30, sample_weight_kg=D('3.2')),
            'weighing by average': lambda: services.record_weighing(self.user, **on, avg_weight_g=D('105.5')),
            'transfer': lambda: services.record_transfer(self.user, source=self.t1, batch=self.batch, day=self.day(2),
                                                         legs=[(t3, 100), (t4, 200)], reason='density', notes='Split'),
            'grading': lambda: services.record_grading(
                self.user, source=self.t1, batch=self.batch, day=self.day(2),
                outputs=[(t3, 300, D('130.25'), 'Large'), (t4, 100, D(90), 'Small')], remainder_avg_weight_g=D(98)),
            'harvest': lambda: services.record_harvest(
                self.user, **on, count=990, measured_weight_kg=D('98.5'), facility=make_facility(), transport=self.supplier,
                vessel='MS Test', everything=True, purpose='food'),
            'delivery': lambda: services.record_delivery(self.user, **on, count=100, destination='Another farm',
                                                         destination_site_number=12345, measured_weight_kg=D(10)),
            'escape': lambda: services.record_escape(self.user, **on, count=9, cause='A hole', suspected=True, recaptured=2,
                                                     health_status='Healthy'),
            'count': lambda: services.record_count_correction(self.user, **on, count_delta=12, reason='Counted again'),
        }
        for kind, record in records.items():
            with self.subTest(kind=kind):
                operation = record()
                said = shape(operation)
                self.void(operation, 'to be put right')
                items, _page = self.drawer()
                opened, data = self.posted(items[operation.pk]['again_url'])
                self.assertContains(opened, 'to be put right')
                if getattr(opened.context['form'], 'handling', None) is not None:
                    data['handling_ack'] = opened.context['form'].handling.fingerprint
                answer = self.client.post(items[operation.pk]['again_url'], data, headers=MODAL)
                self.assertEqual(answer.status_code, 204, answer.context and answer.context['form'].errors)
                again = StockOperation.objects.get(replaces=operation)
                self.assertEqual(shape(again), said)
                items, _page = self.drawer()
                self.assertEqual(items[operation.pk]['again_url'], '')                      # entered again already
                self.void(again, 'next')
                self.assertStockAddsUp()

    def test_a_stocking_opens_with_its_batch_and_its_units(self):
        self.void(self.move(), 'x')
        operation = StockOperation.objects.get(kind='input')
        said = shape(operation)
        self.void(operation, 'typed 1000 for 100')
        items, _page = self.drawer()
        _opened, data = self.posted(items[operation.pk]['again_url'])
        self.client.post(items[operation.pk]['again_url'], data, headers=MODAL)
        again = StockOperation.objects.get(replaces=operation)
        self.assertEqual(shape(again), said)
        self.assertNotEqual(again.movements.get().batch.code, self.batch.code)      # a batch number is never given twice

    def test_the_drawer_offers_it_to_who_may_record_and_while_the_day_may_be_dated(self):
        weighed = self.void(self.weigh(510))
        items, page = self.drawer()
        self.assertContains(page, escape(items[weighed.pk]['again_url']))
        self.assertContains(page, 'Enter again')
        self.user.user_permissions.clear()                          # what the set-up gave them to record with
        self.user.groups.set([role('Reader', 'view_stockoperation', 'delete_stockoperation')])
        self.assertEqual(self.drawer()[0][weighed.pk]['again_url'], '')
        self.user.groups.set([role('Recorder', 'view_stockoperation', 'add_stockoperation')])
        self.assertIn(str(weighed.pk), self.drawer()[0][weighed.pk]['again_url'])
        with withdrawal_gate.opened('test fixture: a row as an older version left it'):
            StockOperation.all_objects.filter(pk=weighed.pk).update(date=self.today - timedelta(days=60))
        self.assertEqual(self.drawer()[0][weighed.pk]['again_url'], '')

    def test_an_opening_balance_is_entered_again_by_who_registers_them(self):
        self.user.groups.add(role('Owner', services.OPENING_PERM.split('.')[1]))
        opening = services.record_opening_balance(
            self.user, species=self.salmon, input_stage='smolt', origin='own_hatchery',
            stocked_on=self.day(400), day=self.day(2), lines=[(self.t2, 300, D(80))], year_class=2025, document='Count sheet',
            medicine_before='none')
        said = shape(opening)
        self.void(opening, 'typed 300 for 30')
        items, _page = self.drawer(self.t2)
        opened, data = self.posted(items[opening.pk]['again_url'])
        self.assertContains(opened, 'Count sheet')
        self.assertEqual(self.client.post(items[opening.pk]['again_url'], data, headers=MODAL).status_code, 204)
        again = StockOperation.objects.get(replaces=opening)
        self.assertEqual((shape(again), again.opening.document), (said, 'Count sheet'))
        self.assertEqual(again.movements.get().batch.input_date, self.day(400))

    def test_an_address_that_names_nothing_to_enter_again_opens_the_dialog_empty(self):
        weighed = self.weigh(510)
        url = reverse('farm:stock_weighing', args=[self.t1.pk])
        for value in ('', 'x', str(weighed.pk), str(self.batch.pk)):
            opened = self.client.get(url, {'replaces': value}, headers=MODAL)
            self.assertEqual((opened.status_code, opened.context['replaced']), (200, None), value)
        self.void(weighed)
        self.assertIsNone(self.client.get(reverse('farm:stock_mortality', args=[self.t1.pk]), {'replaces': weighed.pk},
                                          headers=MODAL).context['replaced'])
        self.assertEqual(self.client.get(url, {'replaces': weighed.pk}, headers=MODAL).context['replaced'], weighed)
