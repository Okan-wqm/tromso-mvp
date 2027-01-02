"""A treatment entered again in its place, corrected (the owner's suggestions, C5; `record_treatment`'s `replaces`), as a stock
operation and a feeding are. A treatment is never edited; voided and recorded again it freed its fish for as long as the second
took, and asked about a withdrawal nothing changed. Corrected in one step the two are one change to the withdrawal guard."""
import re
from html import unescape
from urllib.parse import urlencode

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from core.models import AuditLog

from ..health import services, withdrawal
from ..models import HealthEvent, LiceCount, Medicine, Site, Treatment, WithdrawalFloor
from .helpers import brought, correction_window, not_asked_again, role
from .test_health import HealthTestCase


def shown(response):
    return re.sub(r'\\u([0-9a-f]{4})', lambda found: chr(int(found[1], 16)), unescape(response.content.decode()))


class AgainCase(HealthTestCase):
    """T-01's fish, bathed three days ago with a medicine of seven days: held today."""

    def setUp(self):
        super().setUp()
        self.enterContext(not_asked_again())
        self.salmosan = self.medicine(days=7)
        self.treatment = self.treat(self.salmosan, 3, 3, prescription_ref='RX-1', notes='Calm sea')

    def url(self, treatment=None, look='classic', **query):
        return f"{reverse('farm:treatment_record')}?{urlencode({'replaces': (treatment or self.treatment).pk, 'ui': look, **query})}"

    def offered(self, treatment=None):
        """What the dialog offers, as its form would post it back."""
        form = self.client.get(self.url(treatment)).context['form']
        data = {bound.name: bound.value() for bound in form if bound.name not in ('handling_ack', 'withdrawal_ack')}
        return {name: value.isoformat() if hasattr(value, 'isoformat') else value for name, value in data.items() if value is not None}

    def send(self, data, treatment=None, look='classic', **changed):
        return self.client.post(self.url(treatment, look), {**data, **changed}, follow=True)

    def person(self, *codenames):
        person = get_user_model().objects.create_user(f'someone-{len(codenames)}-{codenames[-1]}', password='x')
        person.groups.add(role(' '.join(codenames), *codenames))
        self.client.force_login(person)
        return person


class CorrectedInOneStepTests(AgainCase):
    def test_what_changes_no_withdrawal_is_corrected_without_a_question_and_the_fish_stay_held(self):
        held = [(each.until, each.last_day) for each in self.held()]
        self.assertTrue(held)
        asked = self.refused(services.void_treatment, self.user, self.treatment, 'Wrong number')      # voided alone: it frees them
        self.assertTrue(asked)
        data = self.offered()
        self.assertEqual((data['prescription_ref'], data['notes'], data['units'], data['medicine']),
                         ('RX-1', 'Calm sea', [self.t1.pk], self.salmosan.pk))
        response = self.send(data, prescription_ref='RX-2', void_reason='Wrong number')
        self.assertEqual(response.status_code, 200)
        new = Treatment.objects.get()
        old = Treatment.all_objects.get(pk=self.treatment.pk)
        self.assertEqual((new.replaces_id, new.prescription_ref, new.start_date, new.end_date, new.notes),
                         (old.pk, 'RX-2', old.start_date, old.end_date, 'Calm sea'))
        self.assertEqual((old.is_deleted, old.void_reason, old.deleted_by), (True, 'Wrong number', self.user))
        self.assertEqual([(each.until, each.last_day) for each in self.held()], held)
        rows = AuditLog.objects.filter(entity_type='treatment')
        self.assertEqual(rows.get(action='void').changes['Reason for voiding'], [None, 'Wrong number'])
        self.assertIn('Entered again in place of', rows.filter(action='create').get(entity_id=str(new.pk)).changes)

    def test_a_floor_goes_on_holding_the_fish_and_is_lifted_as_before(self):
        [before] = self.held()
        moved = withdrawal.Moved(self.treatment, self.batch.pk, self.day(-20), withdrawal.end_of(self.treatment, self.batch.pk))
        [floor] = services.set_floors([moved], 'landing', 'A new rule.')
        with services.gate.opened('test fixture: a floor whose day has passed'):
            WithdrawalFloor.objects.create(treatment=self.treatment, batch=self.batch, not_before=self.day(1), origin='landing',
                                           reason='An older rule.')
        self.assertEqual([each.until for each in self.held()], [self.day(-20)])
        response = self.send(self.offered(), prescription_ref='RX-2', void_reason='Wrong number')
        self.assertEqual(response.status_code, 200)                                      # nothing moves, nothing is asked
        self.assertEqual([each.until for each in self.held()], [self.day(-20)])
        new = Treatment.objects.get(replaces=self.treatment)
        kept = WithdrawalFloor.objects.get(treatment=new)
        self.assertEqual((kept.batch, kept.not_before, kept.origin, kept.reason, kept.created_by),
                         (self.batch, floor.not_before, 'landing', floor.reason, self.user))
        logged = AuditLog.objects.get(action='create', entity_id=str(kept.pk), entity_type__icontains='floor')
        self.assertEqual((logged.severity, 'Entered again in place of' in logged.changes), ('critical', True))
        with self.assertRaises(withdrawal.WithdrawalChanged):
            services.lift_floor(self.user, kept, 'the vet says so')
        self.going_on(services.lift_floor, self.user, kept, 'the vet says so')
        self.assertEqual([each.until for each in self.held()], [before.until])

    def test_a_correction_that_frees_fish_is_asked_about_and_until_then_nothing_is_written(self):
        days = {'start_date': self.day(9).isoformat(), 'end_date': self.day(9).isoformat()}
        data = {**self.offered(), **days, 'void_reason': 'Wrong day'}
        asked = self.send(data)
        self.assertEqual(asked.status_code, 422)
        self.assertEqual(list(Treatment.objects.all()), [self.treatment])
        self.assertTrue(self.held())
        self.send(data, withdrawal_ack=asked.context['form'].withdrawal_change.fingerprint)
        self.assertEqual((Treatment.objects.get().end_date, self.held()), (self.day(9), []))

    def test_it_says_what_was_wrong_and_needs_the_right_to_void(self):
        data = self.offered()
        refused = self.send(data, void_reason='')
        self.assertEqual((refused.status_code, Treatment.objects.get()), (422, self.treatment))
        self.assertIn('void_reason', refused.context['form'].errors)
        someone = self.person('view_treatment', 'add_treatment')
        self.assertNotIn('replaces', self.client.get(self.url()).context['form'].initial)
        with self.assertRaises(PermissionDenied):
            services.record_treatment(someone, units=[self.t1], method='thermal', reason='sea_lice', start_date=self.day(3),
                                      end_date=self.day(3), replaces=self.treatment, void_reason='Not a bath')
        self.assertEqual(list(Treatment.objects.all()), [self.treatment])
        self.person('view_treatment', 'delete_treatment')                              # may void, and not record
        self.assertNotContains(self.client.get(reverse('farm:treatment_void', args=[self.treatment.pk])), 'replaces=')

    def test_what_it_named_is_offered_though_it_is_off_the_lists_since(self):
        event = HealthEvent.objects.create(site=self.bergen, date=self.day(3), kind='observation')
        treatment = self.treat(self.salmosan, 2, 2, units=[self.t1], health_event=event)
        HealthEvent.objects.filter(pk=event.pk).update(date=self.day(90), closed_on=self.day(80))
        Medicine.objects.filter(pk=self.salmosan.pk).update(status=Medicine.Status.INACTIVE)
        response = self.send(self.offered(treatment), treatment, void_reason='Wrong notes', notes='Rough sea')
        self.assertEqual(response.status_code, 200, shown(response)[-2000:])
        new = Treatment.objects.get(replaces=treatment)
        self.assertEqual((new.medicine, new.health_event, new.notes), (self.salmosan, event, 'Rough sea'))
        self.assertIn('medicine', self.refused(services.record_treatment, self.user, units=[self.t1], method='bath',
                                               reason='sea_lice', start_date=self.day(1), end_date=self.day(1),
                                               medicine=self.salmosan))                            # a new one takes an active one


@correction_window(days=365)
class NotCountedTests(HealthTestCase):
    """The treatment being corrected counts no more in what the law asks of the site's other treatments."""

    def setUp(self):
        super().setUp()
        self.enterContext(not_asked_again())

    def handling(self, unit, first, last, medicine, **said):
        given = brought()
        return services.handling([unit], self.day(first), medicine.administration, medicine, 'sea_lice', given['medicine_source'],
                                 given['outside_supplier'], last_day=self.day(last), amount=given['amount_value'],
                                 prescribed_by=given['prescribed_by'], prescription_ref=given['prescription_ref'],
                                 prescribed_degree_days=given['withdrawal_degree_days'], **said)

    def test_a_chitin_inhibitor_is_not_too_soon_after_itself(self):
        batch = self.stock(unit=self.t2, days_ago=300)
        self.assertIsNotNone(batch)
        releeze = self.medicine(name='Releeze vet.', days=0, administration='in_feed', active_substance='diflubenzuron',
                                lice_report_code='DIFLUBENZURON')
        given = self.treat(releeze, 100, 94, units=[self.t2],
                           handling_ack=self.handling(self.t2, 100, 94, releeze).fingerprint)
        asked = self.handling(self.t2, 90, 84, releeze).messages()                     # its days typed wrong
        self.assertEqual(len(asked), 2, asked)
        self.assertEqual(self.handling(self.t2, 90, 84, releeze, without=given.pk).messages(), asked[:1])

    def test_the_wrong_unit_is_not_a_unit_treated(self):
        self.salmon.official_code = 'SAL'
        self.salmon.save()
        Site.objects.filter(pk=self.bergen.pk).update(type=Site.Type.SEA_CAGE, lice_area='south', latitude=60, longitude=5)
        self.t1, self.t2 = (type(unit).objects.get(pk=unit.pk) for unit in (self.t1, self.t2))
        self.stock(unit=self.t2, count=100)
        for unit in (self.t1, self.t2):
            LiceCount.objects.create(unit=unit, date=self.day(3), fish_counted=20, adult_females=1, mobile=0, attached=0,
                                     created_by=self.user)
        bath = self.medicine(days=7)
        wrong = self.treat(bath, 3, 3, handling_ack=self.handling(self.t1, 3, 3, bath).fingerprint)
        self.assertEqual(self.handling(self.t2, 3, 3, bath).messages(), [])
        [left_out] = self.handling(self.t2, 3, 3, bath, without=wrong.pk).messages()
        self.assertIn('Not treated: T-01, and why is not said.', left_out)


class EnteredAgainTests(AgainCase):
    def voided(self):
        self.going_on(services.void_treatment, self.user, self.treatment, 'Wrong unit')
        return self.treatment

    def test_a_voided_one_is_entered_again_from_the_list_once(self):
        self.voided()
        for look in ('classic', 'next'):
            page = self.client.get(reverse('farm:treatments'), {'voided': '1', 'ui': look})
            self.assertIn('Enter again', shown(page))
            self.assertTrue(page.context['rows'][0]['again_url'])
            dialog = shown(self.client.get(self.url(look=look)))
            self.assertIn('Entered again in place of the voided treatment with', dialog)
            self.assertNotIn('What was wrong', dialog)
        data = self.offered()
        self.send(data)
        new = Treatment.objects.get()
        self.assertEqual((new.replaces_id, Treatment.all_objects.get(pk=self.treatment.pk).void_reason),
                         (self.treatment.pk, 'Wrong unit'))
        self.assertNotIn('Enter again', shown(self.client.get(reverse('farm:treatments'), {'voided': '1'})))
        refused = self.refused(services.record_treatment, self.user, units=[self.t1], method='thermal', reason='sea_lice',
                               start_date=self.day(3), end_date=self.day(3), replaces=self.treatment)
        self.assertIn('A treatment is entered again in place of one recorded here, once.', str(refused))
        self.assertEqual(self.send({**data, 'token': self.offered(new)['token']}).status_code, 422)
        self.assertEqual(Treatment.objects.get(), new)

    def void_dialog(self, look='classic'):
        return shown(self.client.get(reverse('farm:treatment_void', args=[self.treatment.pk]), {'ui': look}))

    def test_the_void_of_a_live_one_offers_to_correct_it_instead_in_both_looks(self):
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                void = self.void_dialog(look)
                self.assertIn(f'replaces={self.treatment.pk}', void)
                self.assertIn('To correct one, use Correct', void)
                dialog = shown(self.client.get(self.url(look=look)))
                for text in ('Correct the treatment', 'What was wrong', 'a withdrawal is not interrupted'):
                    self.assertIn(text, dialog)

    def test_what_fish_were_given_before_they_came_is_not_entered_again_here(self):
        with services.gate.opened('test fixture: given before the fish came'):
            Treatment.objects.filter(pk=self.treatment.pk).update(before_batch=self.batch, reason='', medicine_source='',
                                                                  amount_value=None, amount_unit='', outside_supplier=None,
                                                                  outside_lots='', outside_reference='', dose_value=None, dose_unit='')
        self.assertNotIn('replaces', self.client.get(self.url()).context['form'].initial)
        refused = self.refused(services.record_treatment, self.user, units=[self.t1], method='thermal', reason='sea_lice',
                               start_date=self.day(3), end_date=self.day(3), replaces=self.treatment, void_reason='x')
        self.assertTrue(refused)
