"""An open infectious diagnosis is asked about when fish leave its unit or come into it, and goes with the fish
(farm/health/followed.py). Mattilsynet ("Helsebesøk ved mistanke om sykdom", 24.05.2023): fish that are moved shall be clinically
healthy, which fish of an outbreak of IPN or yersiniosis are not. The vet review's finding 7: 4,000 fish were moved out of a tank with
confirmed yersiniosis, whose vet had written "No fish out of it", into a clean one without a word."""
from django.db import IntegrityError, transaction
from django.urls import reverse

from core import audit
from .. import withdrawal_gate
from ..health import diseases, followed
from ..models import HealthEvent, StockOperation
from ..stock import services
from .test_listed_disease import ListedDiseaseTestCase
from .test_stock import make_unit
from .test_stock_typed_wrong import MODAL

ADVICE = 'Keep T-01 apart. No fish out of it.'
GO_ON = {'infection_ack': True}


class InfectionCase(ListedDiseaseTestCase):
    """2,000 fish in T-01 with yersiniosis found three days ago; T-02, T-03 and T-04 are of the same site, 500 healthy fish in T-04."""

    def setUp(self):
        super().setUp()
        self.t3 = make_unit('T-03', self.hall)
        self.t4 = make_unit('T-04', self.hall)
        self.healthy = self.stock(self.t4, count=500)
        self.sick = self.event('yersiniosis', confirmation='confirmed', recommendations=ADVICE)
        self.sick.units.add(self.t1)

    def asked(self, call, *args, **kwargs):
        refused = self.refused(call, *args, **kwargs)
        self.assertEqual(list(refused), ['infection_ack'])
        [said] = refused['infection_ack']
        return said

    def came(self, unit):
        """{the event: how it came} of a unit."""
        return {event.pk: event.came for event in followed.at([unit])[unit.pk]}


class AskedTests(InfectionCase):
    def test_fish_out_of_the_unit_are_asked_about_with_the_vets_words(self):
        operations = StockOperation.all_objects.count()
        said = self.asked(self.moved, self.t2)
        self.assertEqual(said, f'Yersiniosis is confirmed in T-01 (health event of {services.shown_date(self.sick.date)}). '
                               f'The recommendation: {ADVICE} The fish may carry it to where they go.')
        self.assertEqual(StockOperation.all_objects.count(), operations)
        self.assertIn('Yersiniosis is confirmed in T-01', self.asked(self.harvest))

    def test_fish_into_the_unit_are_asked_about(self):
        said = self.asked(services.record_transfer, self.user, source=self.t4, batch=self.healthy, day=self.today,
                          legs=[(self.t1, 100)], reason='density')
        self.assertIn('The fish come to where it is.', said)
        self.assertIn('T-01', self.asked(self.stock, self.t1, count=100, days_ago=1))

    def test_with_the_tick_it_is_kept_and_logged_as_critical(self):
        operation = self.moved(self.t2, disease=GO_ON)
        operation.refresh_from_db()
        entry = self.entry(operation)
        self.assertEqual((operation.infection_ack, operation.listed_disease_ack, entry.severity), (True, False, 'critical'))
        self.assertIn(ADVICE, audit.said(entry.changes['Moved although an infectious disease is open in the unit'][1]))

    def test_what_is_not_asked(self):
        """Units it is not in, sea lice, an event closed by the day or of a later day; and a tick not needed is not kept."""
        moved = services.record_transfer(self.user, source=self.t4, batch=self.healthy, day=self.today, legs=[(self.t3, 100)],
                                         reason='density', disease=GO_ON)
        self.assertFalse(moved.infection_ack)
        HealthEvent.objects.filter(pk=self.sick.pk).update(closed_on=self.day(1))
        self.assertFalse(self.moved(self.t2).infection_ack)
        HealthEvent.objects.filter(pk=self.sick.pk).update(closed_on=None, diagnosis='sea_lice')
        self.assertFalse(self.moved(self.t2).infection_ack)
        HealthEvent.objects.filter(pk=self.sick.pk).update(diagnosis='ipn', date=self.today)
        self.assertFalse(self.moved(self.t2, days_ago=1).infection_ack)
        self.assertEqual(set(dict(diseases.CHOICES)) - set(diseases.ASKED_AT_MOVES), {'sea_lice'})

    def test_deaths_culls_and_weighings_are_never_asked(self):
        self.assertFalse(self.mortality(self.batch, 5, days_ago=1).infection_ack)
        self.assertFalse(services.record_cull(self.user, unit=self.t1, batch=self.batch, day=self.today, count=5,
                                              reason='sick').infection_ack)

    def test_a_listed_disease_is_asked_about_once(self):
        HealthEvent.objects.filter(pk=self.sick.pk).update(diagnosis='pd')
        self.assertEqual(list(self.refused(self.harvest)), ['listed_disease_ack'])       # out of the site: the law's question
        self.assertIn('Pancreas disease', self.asked(self.moved, self.t2))               # inside it: this one

    def test_the_dialog_asks_and_goes_on(self):
        address = reverse('farm:stock_transfer', args=[self.t1.pk])
        data = {**self.transfer_data(), 'rows-0-unit': str(self.t2.pk), 'rows-0-count': '100'}
        answer = self.client.post(address, data, headers=MODAL)
        self.assertEqual((answer.status_code, list(answer.context['form'].errors)), (422, ['infection_ack']))
        self.assertContains(answer, ADVICE, status_code=422)
        self.assertEqual(self.client.post(f'{address}?ui=next', data).status_code, 422)
        self.assertEqual(self.client.post(address, {**data, 'infection_ack': 'on'}, headers=MODAL).status_code, 204)
        self.assertTrue(StockOperation.objects.get(kind='transfer').infection_ack)

    def transfer_data(self):
        page = self.client.get(reverse('farm:stock_transfer', args=[self.t1.pk]), headers=MODAL)
        form, rows = page.context['form'], page.context['rows']
        return {'token': str(form['token'].value()), 'opened_on': self.today.isoformat(), 'batch': str(self.batch.pk),
                'date': self.today.isoformat(), 'reason': 'density', 'notes': '',
                **{f'{rows.prefix}-{name}': value for name, value in (('TOTAL_FORMS', '1'), ('INITIAL_FORMS', '0'),
                                                                     ('MIN_NUM_FORMS', '0'), ('MAX_NUM_FORMS', '1000'))}}

    def test_the_database_keeps_the_answer_to_moves(self):
        death = self.mortality(self.batch, 5, days_ago=1)
        with (withdrawal_gate.opened('test: the constraint alone'), self.assertRaises(IntegrityError), transaction.atomic()):
            StockOperation.objects.filter(pk=death.pk).update(infection_ack=True)


class FollowsTests(InfectionCase):
    def test_the_event_is_in_the_unit_its_fish_went_to_and_on_from_there(self):
        self.assertEqual((self.came(self.t1), self.came(self.t2)), ({self.sick.pk: ''}, {}))
        self.moved(self.t2, days_ago=1, disease=GO_ON)
        how = f'with fish from T-01 on {services.shown_date(self.day(1))}'
        self.assertEqual(self.came(self.t2), {self.sick.pk: how})
        said = self.asked(services.record_transfer, self.user, source=self.t2, batch=self.batch, day=self.today,
                          legs=[(self.t3, 50)], reason='density')
        self.assertEqual(said, f'Yersiniosis is confirmed in T-01 (health event of {services.shown_date(self.sick.date)}). Fish from '
                               f'there are in T-02. The recommendation: {ADVICE} The fish may carry it to where they go.')
        type(self.sick).objects.filter(pk=self.sick.pk).update(recommendations='No fish out of it')       # a typed sentence left open
        self.assertIn('The recommendation: No fish out of it. The fish may', self.asked(self.moved, self.t2))
        services.record_transfer(self.user, source=self.t2, batch=self.batch, day=self.today, legs=[(self.t4, 50)], reason='density',
                                 disease=GO_ON)
        self.assertEqual(self.came(self.t4), {self.sick.pk: f'with fish from T-02 on {services.shown_date(self.today)}'})
        self.assertEqual(self.came(self.t3), {})

    def test_the_drawer_says_it_with_the_vets_words(self):
        self.moved(self.t2, disease=GO_ON)
        drawer = self.client.get(reverse('farm:production_units'), {'unit': str(self.t2.pk), 'ui': 'classic'})
        self.assertContains(drawer, 'with fish from T-01 on ')
        self.assertContains(drawer, ADVICE)

    def test_a_voided_move_and_a_closed_event_take_it_back(self):
        operation = self.moved(self.t2, disease=GO_ON)
        services.void(self.user, operation, 'the wrong unit')
        self.assertEqual(self.came(self.t2), {})
        self.moved(self.t2, disease=GO_ON)
        HealthEvent.objects.filter(pk=self.sick.pk).update(closed_on=self.today)
        self.assertEqual(self.came(self.t2), {})

    def test_fish_moved_before_the_event_did_not_carry_it(self):
        self.moved(self.t2, days_ago=5)
        self.assertEqual(self.came(self.t2), {})

    def test_a_unit_emptied_since_is_clean_when_other_fish_come(self):
        self.moved(self.t2, days_ago=2, disease=GO_ON)
        services.record_transfer(self.user, source=self.t2, batch=self.batch, day=self.day(2), legs=[(self.t3, 100)], reason='density',
                                 disease=GO_ON)
        services.record_transfer(self.user, source=self.t4, batch=self.healthy, day=self.today, legs=[(self.t2, 100)], reason='density')
        self.assertEqual((self.came(self.t2), list(self.came(self.t3))), ({}, [self.sick.pk]))

    def test_an_event_of_a_whole_site_follows_to_another_site(self):
        self.sick.units.clear()
        self.moved(self.other_site, disease=GO_ON)
        self.assertEqual(self.came(self.other_site), {self.sick.pk: f'with fish from T-01 on {services.shown_date(self.today)}'})
