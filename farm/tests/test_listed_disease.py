"""Fish are not moved without a word while a listed disease is suspected or confirmed at their site (LAW-3, 28.12.2026).
Dyrehelseforskriften § 9: no aquatic animals are taken out of the site or into it until Mattilsynet has ruled the disease out
or allows it; § 12: no slaughter without its permission. A stocking, a transfer or grading between two sites, a harvest and
a delivery say so when the dialog opens, ask for a tick, take Mattilsynet's permission, store both on the operation and log
it as critical. It is a warning, never a refusal, and it is not sea lice's, a closed event's, nor a move inside the site's."""
import uuid
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.urls import reverse

from core import audit
from core.models import AuditLog
from .. import withdrawal_gate
from ..health import diseases
from ..health.services import void_event
from ..models import HealthEvent, StockOperation
from ..stock import services
from .helpers import make_facility, may_record
from .test_health import HealthTestCase
from .test_stock import make_unit

RULE = ('No fish may be taken out of the site or into it, nor slaughtered, until Mattilsynet has ruled the disease out or '
        'allowed it (dyrehelseforskriften § 9 and § 12).')
TICKED = {'listed_disease_ack': True, 'mattilsynet_permission': '2026/1234 of 27.12.2026'}


class ListedDiseaseTestCase(HealthTestCase):
    def setUp(self):
        super().setUp()
        self.other_site = make_unit('M-01', self.sea)               # at Tromso; T-01 and T-02 are Bergen's
        self.facility = make_facility()
        may_record(self.user, 'view_harvestrecord')

    def event(self, diagnosis='isa', days_ago=3, site=None, **fields):
        return HealthEvent.objects.create(site=site or self.bergen, date=self.day(days_ago), kind='vet_visit',
                                          diagnosis=diagnosis, **{'confirmation': 'suspected', **fields})

    def said(self, event, how='suspected'):
        return f'{event.get_diagnosis_display()} is {how} at {event.site.name} (health event of ' \
               f'{services.shown_date(event.date)}). {RULE}'

    def harvest(self, days_ago=0, **fields):
        return services.record_harvest(self.user, unit=self.t1, batch=self.batch, day=self.day(days_ago), count=100,
                                       measured_weight_kg=Decimal('13'), facility=self.facility, **fields)

    def moved(self, target, source=None, days_ago=0, **fields):
        return services.record_transfer(self.user, source=source or self.t1, batch=self.batch, day=self.day(days_ago),
                                        legs=[(target, 100)], reason='density', **fields)

    def entry(self, operation):
        return AuditLog.objects.get(entity_type='stock operation', entity_id=str(operation.pk), action='create')


class ServiceTests(ListedDiseaseTestCase):
    def test_a_harvest_is_asked_and_nothing_is_written_without_the_tick(self):
        event = self.event()
        operations = StockOperation.all_objects.count()
        self.assertEqual(self.refused(self.harvest), {'listed_disease_ack': [self.said(event)]})
        self.assertEqual(StockOperation.all_objects.count(), operations)
        # whatever it is for: § 12 is of every slaughter
        self.assertIn('listed_disease_ack', self.refused(self.harvest, purpose='destruction', loss_reason='sick'))

    def test_with_the_tick_it_is_stored_with_the_permission_and_logged_critical(self):
        event = self.event(confirmation='confirmed')
        operation = self.harvest(disease=TICKED)
        operation.refresh_from_db()
        self.assertEqual((operation.listed_disease_ack, operation.mattilsynet_permission), (True, '2026/1234 of 27.12.2026'))
        entry = self.entry(operation)
        self.assertEqual(entry.severity, AuditLog.Severity.CRITICAL)
        self.assertEqual(audit.said(entry.changes['Moved although a listed disease is suspected or confirmed'][1]),
                         self.said(event, 'confirmed'))
        self.assertEqual(entry.changes['Mattilsynet’s permission'][1], '2026/1234 of 27.12.2026')

    def test_without_a_permission_it_goes_on_and_the_log_says_none_was_given(self):
        self.event()
        operation = self.harvest(disease={'listed_disease_ack': True, 'mattilsynet_permission': '  '})
        self.assertEqual((operation.listed_disease_ack, operation.mattilsynet_permission), (True, ''))
        self.assertEqual(self.entry(operation).changes['Mattilsynet’s permission'][1], 'None given')

    def test_a_move_between_two_sites_is_asked_of_both_ends_and_one_inside_the_site_is_not(self):
        event = self.event()
        # inside the site the law stops nothing: it is asked about as any infectious disease is (test_infection_follows.py)
        self.assertEqual(list(self.refused(self.moved, self.t2)), ['infection_ack'])
        self.assertFalse(self.moved(self.t2, disease={'infection_ack': True}).listed_disease_ack)
        self.assertEqual(self.refused(self.moved, self.other_site), {'listed_disease_ack': [self.said(event)]})
        HealthEvent.objects.filter(pk=event.pk).update(site=self.tromso)                   # now the site they come to
        event.refresh_from_db()
        self.assertEqual(self.refused(self.moved, self.other_site), {'listed_disease_ack': [self.said(event)]})
        self.assertTrue(self.moved(self.other_site, disease=TICKED).listed_disease_ack)

    def test_a_grading_into_another_site_a_stocking_and_a_delivery_are_asked(self):
        event = self.event()
        graded = {'source': self.t1, 'batch': self.batch, 'day': self.today, 'remainder_avg_weight_g': Decimal('125'),
                  'outputs': [(self.other_site, 100, Decimal('140'), 'Large')]}
        sent = {'unit': self.t1, 'batch': self.batch, 'day': self.today, 'count': 100, 'destination': 'Fjord Laks AS'}
        for call, fields in ((services.record_grading, graded), (services.record_delivery, sent)):
            with self.subTest(call=call.__name__):
                self.assertEqual(self.refused(call, self.user, **fields), {'listed_disease_ack': [self.said(event)]})
                self.assertTrue(call(self.user, disease=TICKED, **fields).listed_disease_ack)
        self.assertEqual(self.refused(self.stock, self.t2, count=100, days_ago=1), {'listed_disease_ack': [self.said(event)]})
        self.assertEqual(self.stock(self.t2, count=100, days_ago=1, disease=TICKED).species, self.salmon)
        self.assertTrue(StockOperation.objects.filter(kind='input', listed_disease_ack=True).exists())

    def test_what_is_not_asked(self):
        """Sea lice, a disease that is notified only or not listed (asked about by the box of every infectious disease,
        test_infection_follows.py), an event of another site, one closed by the day, one of a later day than the operation's, and
        a voided one."""
        self.event('sea_lice', confirmation='confirmed')
        self.event('vnn')
        self.event('ipn')
        self.event('isa', site=self.tromso)
        self.event('isa', days_ago=5, closed_on=self.day(1))
        self.event('pd', days_ago=0)
        gone = self.event('bkd')
        void_event(self.user, gone, 'Entered twice')
        self.assertFalse(self.harvest(days_ago=1, disease={**TICKED, 'infection_ack': True}).listed_disease_ack)     # a tick not needed is not stored
        self.assertEqual(StockOperation.objects.latest('created_at').mattilsynet_permission, '')

    def test_an_event_closed_later_still_asked_on_a_day_it_was_open(self):
        self.event('isa', days_ago=5, closed_on=self.today)
        self.assertIn('listed_disease_ack', self.refused(self.harvest, days_ago=1))

    def test_two_diseases_are_said_together_and_one_tick_answers_them(self):
        first, second = self.event('isa', days_ago=4), self.event('pd', days_ago=3)
        self.assertEqual(self.refused(self.harvest)['listed_disease_ack'], [self.said(first), self.said(second)])
        self.assertTrue(self.harvest(disease=TICKED).listed_disease_ack)

    def test_deaths_culls_and_weighings_are_never_asked(self):
        self.event()
        self.assertFalse(self.mortality(self.batch, 5, days_ago=1).listed_disease_ack)
        services.record_cull(self.user, unit=self.t1, batch=self.batch, day=self.day(1), count=5, reason='sick')
        services.record_weighing(self.user, unit=self.t1, batch=self.batch, day=self.today, avg_weight_g=Decimal('130'))

    def test_the_catalogue_says_which_diseases_stop_the_fish(self):
        self.assertEqual(set(diseases.STOPS_MOVEMENTS), {'isa', 'vhs', 'ihn', 'ehn', 'pd', 'bkd', 'furunculosis',
                                                         'gyrodactylosis', 'flavobacteriosis', 'francisellosis'})

    def test_the_database_keeps_the_answer_to_moves_and_the_permission_to_the_answer(self):
        death = self.mortality(self.batch, 5, days_ago=1)
        caught = self.harvest()
        for operation, fields in ((death, {'listed_disease_ack': True}), (caught, {'mattilsynet_permission': '2026/1'})):
            with (self.subTest(fields=fields), withdrawal_gate.opened('test: the constraint alone'),
                  self.assertRaises(IntegrityError), transaction.atomic()):
                StockOperation.objects.filter(pk=operation.pk).update(**fields)


class PageTests(ListedDiseaseTestCase):
    def data(self, **fields):
        return {'token': str(uuid.uuid4()), 'batch': str(self.batch.pk), 'date': self.today.isoformat(), 'count': '100',
                'measured_weight_kg': '13', 'facility': str(self.facility.pk), 'transport': '', 'vessel': '', 'notes': '',
                'purpose': 'food', 'loss_reason': '', **fields}

    def test_the_dialogs_say_it_before_the_fish_are_moved(self):
        said = self.said(self.event())
        addresses = [reverse(f'farm:stock_{kind}', args=[self.t1.pk]) for kind in ('harvest', 'transfer', 'grading',
                                                                                  'delivery')]
        for address in (*addresses, reverse('farm:stock_input')):
            for look in ('classic', 'next'):
                with self.subTest(address=address, look=look):
                    answer = self.client.get(address, {'ui': look})
                    self.assertContains(answer, said.split(' (')[0])
                    self.assertContains(answer, 'until Mattilsynet has ruled the disease out')
        self.assertNotContains(self.client.get(reverse('farm:stock_mortality', args=[self.t1.pk])), 'ruled the disease out')

    def test_the_box_and_the_permission_come_with_the_question_and_the_lists_show_the_answer(self):
        event = self.event()
        address = reverse('farm:stock_harvest', args=[self.t1.pk])
        self.assertNotContains(self.client.get(address, {'ui': 'classic'}), 'name="listed_disease_ack"')
        asked = self.client.post(f'{address}?ui=classic', self.data())
        self.assertEqual((asked.status_code, dict(asked.context['form'].errors)),
                         (422, {'listed_disease_ack': [self.said(event)]}))
        for name in ('listed_disease_ack', 'mattilsynet_permission'):
            self.assertContains(asked, f'name="{name}"', status_code=422)
        self.assertEqual(self.client.post(f'{address}?ui=next', self.data()).status_code, 422)
        saved = self.client.post(address, self.data(listed_disease_ack='on', mattilsynet_permission='2026/77'))
        self.assertEqual(saved.status_code, 302)
        self.assertEqual(StockOperation.objects.get(kind='harvest').mattilsynet_permission, '2026/77')
        for look in ('classic', 'next'):
            answer = self.client.get(reverse('farm:harvests'), {'ui': look})
            self.assertContains(answer, 'Moved although a listed disease is suspected or confirmed')
            self.assertContains(answer, 'permission: 2026/77')
        drawer = self.client.get(reverse('farm:production_units'), {'unit': str(self.t1.pk), 'ui': 'classic'})
        self.assertContains(drawer, 'permission: 2026/77')

    def test_an_opening_balance_is_never_asked(self):
        from ..forms.stock import OpeningBalanceForm
        self.assertNotIn('listed_disease_ack', OpeningBalanceForm(unit=self.t2).fields)
