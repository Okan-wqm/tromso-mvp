"""Fish sedated for a sea-lice count or a weighing (the vet's finding 14 of 02.01.2027): neither form asked, so a cage counted and
slaughtered in the same week had no withdrawal unless somebody also thought of recording a treatment. Naming the sedative there makes the
treatment (farm.health.services.sampled), with its withdrawal and its questions."""
import uuid

from django.urls import reverse

from core.island_props import props_of
from core.models import AuditLog

from ..health import effect, read, services
from ..models import HandlingAcknowledgement, LiceCount, StockOperation, Treatment
from ..models.health import SampledFor
from ..stock.services import shown_date
from .helpers import role
from .test_harvest_inside_withdrawal import HarvestInsideTestCase


class SedationTests(HarvestInsideTestCase):
    def setUp(self):
        super().setUp()
        self.sedative = self.medicine('Sleep vet.', days=7, kind='anaesthetic', active_substance='benzocaine')
        self.client.force_login(self.user)

    def count(self, days_ago=0, **more):
        return self.client.post(reverse('farm:lice_record'), {
            'token': str(uuid.uuid4()), 'unit': str(self.t1.pk), 'date': self.day(days_ago).isoformat(), 'fish_counted': '20',
            'adult_females': '1', 'mobile': '2', 'attached': '3', 'notes': '', 'sedated_with': str(self.sedative.pk), **more})

    def weigh(self, days_ago=0, **more):
        return self.client.post(reverse('farm:stock_weighing', args=[self.t1.pk]), {
            'token': str(uuid.uuid4()), 'batch': str(self.batch.pk), 'date': self.day(days_ago).isoformat(), 'sample_count': '20',
            'sample_weight_kg': '2.5', 'notes': '', 'sedated_with': str(self.sedative.pk), **more})

    def test_a_count_with_a_sedative_holds_the_unit(self):
        sent = self.count()
        self.assertEqual(sent.status_code, 302, sent.context and sent.context['form'].errors)
        treatment = Treatment.objects.get()
        self.assertEqual((treatment.medicine, treatment.method, treatment.reason, treatment.sampled_for, treatment.start_date,
                          treatment.end_date, [unit.pk for unit in treatment.units.all()]),
                         (self.sedative, 'bath', 'sedation', SampledFor.LICE_COUNT, self.today, self.today, [self.t1.pk]))
        self.assertEqual([each.until for each in self.held()], [self.day(-8)])
        self.assertEqual(LiceCount.objects.count(), 1)
        said = [str(message) for message in self.client.get(reverse('farm:lice_counts')).context['messages']]
        self.assertTrue(any(line.startswith('Recorded on Treatments: Sleep vet., sedation at a sea-lice count.')
                            and shown_date(self.day(-8)) in line for line in said), said)

    def test_a_weighing_with_a_sedative_holds_the_unit(self):
        sent = self.weigh()
        self.assertEqual(sent.status_code, 302, sent.context and sent.context['form'].errors)
        self.assertEqual(Treatment.objects.get().sampled_for, SampledFor.WEIGHING)
        self.assertEqual(len(self.held()), 1)
        self.assertEqual(StockOperation.objects.filter(kind='weighing').count(), 1)
        page = self.client.get(reverse('farm:treatments'), {'ui': 'next'}).content.decode()
        [row] = props_of(page, 'list-page')['table']['rows']
        self.assertIn('Sedation at a weighing', str(row['cells']['treatment']['sub']))

    def test_without_one_nothing_is_asked_and_nothing_recorded(self):
        self.assertEqual(self.count(sedated_with='').status_code, 302)
        self.assertEqual(self.weigh(sedated_with='').status_code, 302)
        self.assertFalse(Treatment.objects.exists())
        for address in (reverse('farm:lice_record'), reverse('farm:stock_weighing', args=[self.t1.pk])):
            for look in ('classic', 'next'):
                page = self.client.get(address, {'ui': look}, headers={'X-Requested-With': 'fetch'})
                self.assertContains(page, 'Sedated with')
                self.assertNotContains(page, 'Before handling')

    def test_the_fish_counted_and_then_weighed_were_sedated_once(self):
        self.count()
        self.assertEqual(self.weigh().status_code, 302)
        self.assertEqual(Treatment.objects.count(), 1)
        self.assertEqual(StockOperation.objects.filter(kind='weighing').count(), 1)

    def test_no_fast_of_the_cage_is_asked_and_what_is_missing_is_marked(self):
        """The cage was not bathed, and the count has no place for the prescription: neither is a tick, both are said."""
        self.count()
        self.assertFalse(HandlingAcknowledgement.objects.exists())
        self.assertIn('prescribed_by', read.missing_paperwork(Treatment.objects.get()))
        self.assertEqual(AuditLog.objects.get(entity_type='treatment').severity, AuditLog.Severity.NORMAL)

    def test_a_harvest_already_recorded_inside_it_is_asked_about_and_neither_is_saved_before(self):
        self.harvest(1)
        for send, kept in ((lambda **more: self.count(2, **more), LiceCount.objects),
                           (lambda **more: self.weigh(2, **more), StockOperation.objects.filter(kind='weighing'))):
            with self.subTest(kept=kept):
                refused = send()
                self.assertContains(refused, 'lies inside this withdrawal', status_code=422)
                self.assertEqual((kept.count(), Treatment.objects.count()), (0, 0))
                seen = refused.context['form'].withdrawal_change.fingerprint
                self.assertEqual(send(withdrawal_ack=seen).status_code, 302)
                self.assertEqual((kept.count(), Treatment.objects.count()), (1, 1))
                self.going_on(services.void_treatment, self.user, Treatment.objects.get(), 'entered for the test')

    def test_a_count_that_is_refused_leaves_no_sedation(self):
        self.count(sedated_with='')
        refused = self.count()                                           # a second count of the day
        self.assertEqual(refused.status_code, 422)
        self.assertFalse(Treatment.objects.exists())

    def test_who_may_not_record_treatments_is_told_and_nothing_is_saved(self):
        self.user.groups.clear()
        self.user.groups.add(role('Counter', 'view_licecount', 'add_licecount', 'view_tank'))
        refused = self.count()
        self.assertEqual(refused.status_code, 422)
        self.assertIn('you may not record treatments', str(refused.context['form'].errors['sedated_with']))
        self.assertFalse(LiceCount.objects.exists())
        self.assertEqual(self.count(sedated_with='').status_code, 302)

    def test_only_what_sedates_is_offered(self):
        self.medicine('Salmosan vet.', days=7)
        offered = self.client.get(reverse('farm:lice_record')).context['form'].fields['sedated_with'].queryset
        self.assertEqual(list(offered), [self.sedative])

    def test_it_is_not_a_treatment_whose_effect_or_repetition_is_asked(self):
        self.count(7)
        self.assertEqual(self.count(0).status_code, 302)                 # a week later, the same sedative
        self.assertEqual(list(effect.waiting()), [])
