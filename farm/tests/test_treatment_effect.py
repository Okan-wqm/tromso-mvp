"""The same medicine again and again, and what each treatment did (the vet's finding 10 of 02.01.2027: azamethiphos in one cage on 19.,
26. and 31.12. without a question, and no place for the effect, which luseforskriften § 9 wants evaluated after every treatment). The
same substance to the same fish within the platform's days is asked about; the effect is an open item until somebody has said it."""
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import DatabaseError, transaction
from django.urls import reverse

from config import attention
from core.island_props import props_of
from core.models import AuditLog, PlatformSettings

from ..health import courses, effect, repeated, services
from ..models import LiceCount, Treatment, TreatmentEffect
from ..stock import services as stock_services
from .. import withdrawal_gate as gate
from .helpers import brought, brought_data
from .test_harvest_inside_withdrawal import HarvestInsideTestCase
from .test_health import treatment_data
from .test_stock import make_unit


class SameSubstanceTests(HarvestInsideTestCase):
    def setUp(self):
        super().setUp()
        self.bath = self.medicine(days=1)
        self.first = self.treat(self.bath, 8, 8)
        self.client.force_login(self.user)

    def asked(self, units=None, day=1, medicine=None, last=None):
        return repeated.asked(units or [self.t1], self.day(day), self.day(day if last is None else last), medicine or self.bath)

    def test_the_dialog_asks_and_the_answer_is_critical_in_the_log(self):
        data = {**treatment_data([self.t1], method='bath', medicine=str(self.bath.pk), start_date=self.day(1).isoformat(),
                                 end_date=self.day(1).isoformat()), **brought_data()}
        url = reverse('farm:treatment_record')
        shown = self.client.post(url, data)
        self.assertContains(shown, 'azamethiphos was given to some of these fish 1 time within 90 days of this course', status_code=422)
        self.assertContains(shown, 'Nobody has said how it worked.', status_code=422)
        sent = self.client.post(url, {**data, 'handling_ack': shown.context['form'].handling.fingerprint})
        self.assertEqual(sent.status_code, 302, sent.context and sent.context['form'].errors)
        log = AuditLog.objects.filter(entity_type='treatment').latest('created_at')
        self.assertEqual(log.severity, AuditLog.Severity.CRITICAL)
        self.assertIn('azamethiphos', str(log.changes))

    def test_the_service_refuses_it_unanswered(self):
        with self.assertRaises(ValidationError) as caught:
            services.record_treatment(self.user, units=[self.t1], method='bath', reason='sea_lice', start_date=self.day(1),
                                      end_date=self.day(1), medicine=self.bath, **brought())
        self.assertIn('handling_ack', caught.exception.message_dict)

    def test_it_counts_them_and_names_the_nearest_with_how_it_worked(self):
        second = self.treat(self.bath, 4, 3)
        effect.record(self.user, second, evaluated_on=self.day(1), evaluated_by='Havet', result='poor', conclusion='Resistant lice')
        [again] = self.asked()
        self.assertEqual((again.count, again.nearest), (2, second))
        self.assertIn('2 times', again.message())
        self.assertIn('Effect: poorer than expected', again.message())

    def test_another_name_of_the_same_substance_is_the_same(self):
        by_code = self.medicine('Azasure vet.', active_substance='azametifos')                   # the lice report's code is the same
        by_name = self.medicine('Trident vet.', kind='antiparasitic', active_substance='Azamethiphos ')
        self.assertEqual([len(self.asked(medicine=other)) for other in (by_code, by_name)], [1, 1])
        self.assertEqual(self.asked(medicine=self.medicine('Alpha Max', active_substance='deltamethrin', lice_report_code='DELTAMETHRIN')), [])

    def test_the_days_are_the_platforms(self):
        PlatformSettings.objects.update(same_substance_days=6)
        self.assertEqual(self.asked(day=1), [])                         # seven days since
        self.assertEqual(len(self.asked(day=2)), 1)

    def test_fish_that_never_had_it_are_not_asked_about(self):
        t3 = make_unit('T-03', self.hall)
        self.stock(unit=self.t2, count=100, days_ago=7)
        self.assertEqual(self.asked([self.t2]), [])
        with gate.opened('test fixture: fish of the batch that were never treated'):
            stock_services.record_transfer(self.user, source=self.t1, batch=self.batch, day=self.day(9), legs=[(t3, 100)], reason='density')
        self.assertEqual(self.asked([t3]), [])

    def test_fish_moved_on_since_are_asked_about_where_they_are(self):
        t3 = make_unit('T-03', self.hall)
        for source, target, days in ((self.t1, self.t2, 5), (self.t2, t3, 4)):
            stock_services.record_transfer(self.user, source=source, batch=self.batch, day=self.day(days), legs=[(target, 100)], reason='density')
        self.assertEqual([again.nearest for again in self.asked([t3])], [self.first])

    def test_a_vaccine_and_a_sedative_are_not_asked_about(self):
        for kind in ('vaccine', 'anaesthetic'):
            self.assertEqual(self.asked(medicine=self.medicine(f'Same {kind}', kind=kind)), [])

    def test_one_entered_in_place_of_another_is_not_its_repeat(self):
        self.assertEqual(repeated.asked([self.t1], self.day(8), self.day(8), self.bath, self.first.pk), [])


class EffectTests(HarvestInsideTestCase):
    def setUp(self):
        super().setUp()
        PlatformSettings.objects.update(treatment_effect_days=5)
        self.bath = self.medicine(days=1)
        self.treatment = self.treat(self.bath, 6, 6)
        self.client.force_login(self.user)
        self.url = reverse('farm:treatment_effect', args=[self.treatment.pk])

    def count(self, days_ago, females, mobile, fish=10):
        return LiceCount.objects.create(unit=self.t1, date=self.day(days_ago), fish_counted=fish, adult_females=females, mobile=mobile,
                                        attached=0, created_by=self.user, updated_by=self.user)

    def say(self, **more):
        return self.client.post(self.url, {'evaluated_on': self.day(0).isoformat(), 'evaluated_by': 'Havet Fiskehelse', 'result': 'good',
                                           'injuries': '', 'conclusion': '', **more})

    def row(self, **query):
        rows = props_of(self.client.get(reverse('farm:treatments'), {'ui': 'next', **query}).content.decode(), 'list-page')['table']['rows']
        return next((row for row in rows if row['key'] == str(self.treatment.pk)), None)

    def test_it_is_open_until_it_is_said(self):
        self.assertEqual(effect.waiting(), [self.treatment])
        self.assertIn('Effect not evaluated', [chip['text'] for chip in self.row()['cells']['treatment']['chips']])
        self.assertIsNotNone(self.row(show='effect'))
        self.assertContains(self.client.get(reverse('farm:treatments'), {'ui': 'classic'}), 'Evaluate the effect')
        [ask] = attention.effects(self.user)
        self.assertIn('T-01', ask.text)
        self.count(7, 12, 30)
        self.count(1, 1, 3)
        self.assertEqual(self.say().status_code, 302)
        self.assertEqual((effect.waiting(), attention.effects(self.user)), ([], []))
        row = self.row()
        self.assertEqual(row['cells']['treatment']['chips'], [])
        self.assertTrue(any(line.startswith('Effect: as expected') for line in row['cells']['treatment']['sub']))
        self.assertIsNone(self.row(show='effect'))

    def test_it_is_no_item_before_its_days_have_passed_nor_for_a_treatment_of_before(self):
        PlatformSettings.objects.update(treatment_effect_days=7)
        self.assertEqual(effect.waiting(), [])
        PlatformSettings.objects.update(treatment_effect_days=5)
        with gate.opened('test fixture: a treatment recorded before the effect was asked for'):
            Treatment.objects.update(effect_asked=False)
        self.treatment.refresh_from_db()
        self.assertEqual(effect.waiting(), [])
        self.assertTrue(effect.sayable(self.treatment))

    def test_a_vaccination_a_sedation_and_a_course_still_running_have_none(self):
        vaccine = self.treat(self.medicine('Alpha Ject', kind='vaccine', administration='injection', days=0), 6, 6, reason='vaccination')
        sedation = self.treat(self.medicine('Benzoak', kind='anaesthetic', active_substance='benzocaine', days=1), 6, 6, reason='sedation')
        running = self.treat(self.medicine('Slice', administration='in_feed', active_substance='emamectin'), 6, -2)
        self.assertEqual([effect.sayable(each) for each in (vaccine, sedation, running)], [False] * 3)
        self.assertEqual(self.client.get(reverse('farm:treatment_effect', args=[running.pk])).status_code, 404)

    def test_what_the_records_know_stands_beside_the_question(self):
        self.count(7, 12, 30)
        self.count(1, 3, 6)
        stock_services.record_mortality(self.user, unit=self.t1, batch=self.batch, day=self.day(5), count=7, cause='unknown')
        page = self.client.get(self.url, {'ui': 'classic'})
        self.assertContains(page, 'adult female lice per fish 1.20 on')
        self.assertContains(page, '-75')
        self.assertContains(page, 'none recorded in the 7 days before it, none recorded on its own days, 7 in the 6 days after.')
        self.assertContains(page, 'Luseforskriften § 9')

    def test_as_expected_without_a_count_since_says_how_it_was_seen(self):
        refused = self.say()
        self.assertContains(refused, 'No sea-lice count since the treatment in T-01', status_code=422)
        self.assertEqual(self.say(conclusion='Camera count in the cage').status_code, 302)

    def test_a_poor_effect_says_why_and_is_critical(self):
        self.assertEqual(self.say(result='poor').status_code, 422)
        self.assertEqual(self.say(result='poor', conclusion='Resistant lice; samples sent').status_code, 302)
        log = AuditLog.objects.filter(entity_type='treatment', entity_id=str(self.treatment.pk)).latest('created_at')
        self.assertEqual(log.severity, AuditLog.Severity.CRITICAL)
        self.assertIn('no sea-lice count before it or since', str(log.changes))

    def test_a_day_outside_it_is_refused(self):
        for day in (self.day(7), self.day(-1)):
            self.assertEqual(self.say(evaluated_on=day.isoformat(), conclusion='Seen').status_code, 422)

    def test_a_later_word_is_added_and_counts(self):
        self.say(conclusion='Seen')
        self.say(conclusion='Seen')                                     # the same form sent twice
        self.assertEqual(TreatmentEffect.objects.count(), 1)
        self.say(result='none', conclusion='The lice are back')
        self.assertEqual(TreatmentEffect.objects.count(), 2)
        self.assertEqual(effect.latest(self.treatment).result, 'none')
        with self.assertRaises(DatabaseError), transaction.atomic():
            TreatmentEffect.objects.update(result='good')

    def test_it_goes_with_the_treatment_entered_in_its_place(self):
        self.say(conclusion='Seen')
        corrected = services.record_treatment(
            self.user, units=[self.t1], method='bath', reason='sea_lice', start_date=self.day(6), end_date=self.day(6), medicine=self.bath,
            replaces=self.treatment, void_reason='The dose was missing', **brought())
        self.assertEqual(effect.latest(corrected).conclusion, 'Seen')
        self.assertEqual(effect.waiting(), [])

    def test_only_who_may_correct_a_treatment_says_it(self):
        self.user.groups.clear()
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(attention.effects(type(self.user).objects.get(pk=self.user.pk)), [])

    def test_the_counts_are_those_around_the_course(self):
        old, before, on_it, after = self.count(40, 1, 1), self.count(8, 1, 1), self.count(6, 2, 2), self.count(3, 1, 1)
        self.count(1, 1, 1)
        self.assertEqual(effect.counts(self.treatment), {self.t1.pk: (on_it, after)})
        self.assertNotIn(old, effect.counts(self.treatment)[self.t1.pk])
        on_it.delete()
        self.assertEqual(effect.counts(self.treatment)[self.t1.pk][0], before)
        self.assertEqual(courses.places(self.treatment), {self.t1.pk: self.day(6)})
        self.assertEqual(self.day(6) + timedelta(days=5), self.day(1))
