"""HRV-LATE-1: a harvest whose fish were destroyed at the site or taken to an ensilage tank was refused without a slaughter
facility, so the person recorded a place the fish never went to (and the refusal of food inside a medicine withdrawal sends
people exactly this way). The facility stays required of fish for food and of fish sorted out at the slaughterhouse: by the
dialog, the service and the database. Of the others it is kept when given, and said as "No facility" when not: in the
dialog before the save, on every page and file that says where a harvest went, and in the activity log."""
import csv
import io
import json
import uuid
from decimal import Decimal

from django.contrib.messages import get_messages
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.urls import reverse

from core.island_props import props_of
from core.models import AuditLog

from ..harvest import read as harvest_read
from ..health.withdrawal import WithdrawalChanged
from ..models import HandlingPlanItem, HarvestRecord, StockOperation
from ..stock import integrity, services
from .helpers import figures_right, logged, make_facility
from .test_harvest import HarvestTestCase
from .test_health import HealthTestCase

LOOKS = ('classic', 'next')
NOT_REQUIRED = 'Choose “No facility” when the fish went to no slaughterhouse: destroyed at the site, or taken to an ensilage tank.'


def shown(text, page):
    """Whether a page of either look says `text` (the new look's islands hold it as JSON)."""
    html = page.content.decode()
    return text in html or json.dumps(text)[1:-1] in html


def fields_of(page):
    """{name: field} of the new look's dialog page."""
    return {field['name']: field for tab in props_of(page.content.decode(), 'record-form')['form']['tabs']
            for fieldset in tab['fieldsets'] for field in fieldset['fields']}


class WithoutFacilityTests(HarvestTestCase):
    def setUp(self):
        super().setUp()
        self.url = reverse('farm:stock_harvest', args=[self.t1.pk])

    def data(self, **fields):
        return {'token': str(uuid.uuid4()), 'batch': str(self.batch.pk), 'date': self.today.isoformat(), 'count': '100',
                'measured_weight_kg': '5.5', 'facility': '', 'transport': '', 'vessel': '', 'notes': '',
                'purpose': 'ensilage', 'loss_reason': 'sick', **fields}

    def test_the_dialog_says_it_before_the_save_and_saves_it(self):
        for look in LOOKS:
            with self.subTest(look=look):
                url, before = f'{self.url}?ui={look}', StockOperation.objects.count()
                opened = self.client.get(url)
                self.assertTrue(opened.context['form'].fields['facility'].required)
                self.assertFalse(shown(NOT_REQUIRED, opened))
                self.assertEqual(opened.context['form'].fields['purpose'].widget.attrs['data-refresh'], '_draft')
                data = self.data(count='101', notes='typed so far')
                drafted = self.client.post(url, {**data, '_draft': 'purpose'})
                self.assertEqual(drafted.status_code, 200)
                self.assertTrue(shown(NOT_REQUIRED, drafted))
                form = drafted.context['form']
                self.assertEqual([str(form[name].value()) for name in ('count', 'notes', 'purpose', 'token')],
                                 ['101', 'typed so far', 'ensilage', data['token']])
                self.assertEqual((form.fields['facility'].required, str(list(form.fields['facility'].choices)[0][1])),
                                 (False, 'No facility'))
                if look == 'next':
                    self.assertFalse(fields_of(drafted)['facility']['required'])
                    self.assertTrue(fields_of(opened)['facility']['required'])
                # food after all: the facility is asked for again
                food = self.client.post(url, {**data, 'purpose': 'food', '_draft': 'purpose'})
                self.assertTrue(food.context['form'].fields['facility'].required)
                self.assertFalse(shown(NOT_REQUIRED, food))
                self.assertEqual(StockOperation.objects.count(), before)                         # a draft saves nothing
                saved = figures_right(self.client, url, data)
                self.assertEqual(saved.status_code, 302)
                record = HarvestRecord.objects.latest('operation__created_at')
                self.assertEqual((record.facility, record.purpose, record.loss_reason), (None, 'ensilage', 'sick'))
        self.assertEqual(integrity.problems(), [])

    def test_why_is_asked_of_fish_that_do_not_go_to_food_alone_and_as_a_field_that_must_be_filled(self):
        why = 'Say why they do not go to food: they are reported as a loss with its cause.'
        for look in LOOKS:
            with self.subTest(look=look):
                url = f'{self.url}?ui={look}'
                food = {name: value for name, value in self.data(purpose='food').items() if name != 'loss_reason'}
                opened = self.client.get(url)
                self.assertNotIn('loss_reason', opened.context['form'].fields)
                self.assertFalse(shown('Why they do not go to food', opened))
                drafted = self.client.post(url, {**food, 'purpose': 'destruction', '_draft': 'purpose'})
                form = drafted.context['form']
                self.assertEqual(list(form.fields)[:8], ['batch', 'date', 'count', 'measured_weight_kg', 'everything', 'purpose',
                                                         'loss_reason', 'facility'])
                self.assertTrue(form.fields['loss_reason'].required)
                if look == 'next':
                    self.assertTrue(fields_of(drafted)['loss_reason']['required'])
                else:
                    self.assertInHTML(f'<label for="{form["loss_reason"].id_for_label}">Why they do not go to food</label>',
                                      drafted.content.decode())
                    self.assertIn(' required', str(form['loss_reason']).split('>')[0])
                refused = self.client.post(url, self.data(loss_reason=''))
                self.assertEqual(refused.context['form'].errors['loss_reason'], [why])
                # food after all: it is not asked any more; a reason sent with food all the same is refused in sight
                again = self.client.post(url, self.data(purpose='food', _draft='purpose'))
                self.assertNotIn('loss_reason', again.context['form'].fields)
                refused = self.client.post(url, self.data(purpose='food', facility=str(self.facility.pk)))
                self.assertEqual(refused.status_code, 422)
                self.assertEqual(refused.context['form'].errors['loss_reason'],
                                 ['Only fish that do not go to food have a reason why.'])
                self.assertTrue(shown('Only fish that do not go to food have a reason why.', refused))

    def test_sent_again_as_food_it_names_the_reason_it_was_recorded_with(self):
        """The answer was lost on the way, and the person went back to food before pressing Save again."""
        data = self.data()
        self.assertEqual(figures_right(self.client, self.url, data).status_code, 302)
        food = {**data, 'purpose': 'food', 'facility': str(self.facility.pk), 'unusual_ack': ''}
        del food['loss_reason']
        said = ' '.join(str(each) for each in get_messages(figures_right(self.client, self.url, food).wsgi_request))
        self.assertIn('This was already recorded with', said)
        self.assertIn('Why they do not go to food: Sick', said)
        self.assertNotIn('loss_reason', said)
        self.assertEqual(HarvestRecord.objects.get().purpose, 'ensilage')

    def test_a_facility_chosen_is_kept_on_the_draft_and_in_the_record(self):
        data = self.data(purpose='destruction', facility=str(self.facility.pk))
        drafted = self.client.post(self.url, {**data, '_draft': 'purpose'})
        self.assertEqual(str(drafted.context['form']['facility'].value()), str(self.facility.pk))
        self.assertEqual(figures_right(self.client, self.url, data).status_code, 302)
        self.assertEqual(HarvestRecord.objects.get().facility, self.facility)

    def test_fish_for_food_name_their_facility_in_the_dialog_the_service_and_the_database(self):
        for look in LOOKS:
            refused = self.client.post(f'{self.url}?ui={look}', self.data(purpose='food', loss_reason=''))
            self.assertEqual(refused.status_code, 422)
            self.assertEqual(refused.context['form'].errors['facility'], ['This field is required.'])
        self.assertEqual(self.refused(self.harvest, facility=None), {
            'facility': ['Choose the slaughter facility the fish go to: fish for food always have one.']})
        self.assertFalse(StockOperation.objects.filter(kind='harvest').exists())
        operation = services.record_weighing(self.user, unit=self.t1, batch=self.batch, day=self.today,
                                             avg_weight_g=Decimal(50))
        for fields in ({}, {'purpose': 'destruction', 'loss_reason': 'slaughter_reject'}):
            with self.subTest(fields=fields), self.assertRaisesMessage(IntegrityError, 'chk_harvest_records_facility'), \
                    transaction.atomic():
                HarvestRecord.objects.create(operation=operation, **fields)

    def test_fish_sorted_out_at_the_slaughterhouse_name_it(self):
        data = self.data(purpose='destruction', loss_reason='slaughter_reject')
        for look in LOOKS:
            refused = figures_right(self.client, f'{self.url}?ui={look}', data)
            self.assertEqual(refused.status_code, 422)
            self.assertEqual(refused.context['form'].errors, {
                'facility': ['Choose the slaughterhouse the fish were sorted out at.']})
        saved = figures_right(self.client, self.url, {**data, 'facility': str(self.facility.pk)})
        self.assertEqual(saved.status_code, 302)

    def test_every_page_the_file_and_the_log_say_no_facility(self):
        went = self.harvest(count=300, kilos='15', facility=self.facility)
        none = self.harvest(count=200, kilos='10', facility=None, purpose='destruction', loss_reason='sick', vessel='Lastebil')
        listed = self.client.get(reverse('farm:harvests'), {'ui': 'classic'})
        self.assertContains(listed, '<td>No facility<span class="row-sub warn-text">Destroyed, not for food</span>'
                                    '<span class="row-sub">', html=False)
        props = props_of(self.client.get(reverse('farm:harvests'), {'ui': 'next'}).content.decode(), 'list-page')
        cells = {row['key']: row['cells']['facility'] for row in props['table']['rows']}
        cell = cells[str(none.pk)]         # that it was not for food is a chip, in the row whatever else is folded; why stands under it
        self.assertEqual((cell['text'], [chip['text'] for chip in cell['chips']], cell['sub'][0]), ('No facility', ['Destroyed, not for food'], 'Sick'))
        self.assertEqual(cells[str(went.pk)]['chips'], [])
        self.assertEqual(cells[str(went.pk)]['text'], 'Fjord Slakteri')
        # the facility's own list holds its harvest alone, and nothing is offered for "no facility"
        page = self.client.get(reverse('farm:harvests'), {'ui': 'classic', 'facility': str(self.facility.pk)})
        self.assertEqual([row['harvest'].operation for row in page.context['rows']], [went])
        self.assertEqual(page.context['choices']['facility'], [self.facility])
        said = 'No facility · Destroyed, not for food · Sick · Lastebil'
        for look in LOOKS:
            for url, query in ((reverse('farm:production_units'), {'unit': str(self.t1.pk)}), (reverse('farm:stock_records'), {})):
                page = self.client.get(url, {**query, 'ui': look})
                self.assertTrue(shown(said, page), (look, url))
                self.assertNotContains(page, 'To None')
        file = self.client.get(reverse('farm:stock_records'), {'format': 'csv'})
        sent = b''.join(file.streaming_content).decode('utf-8-sig')
        rows = {row['record']: row['to'] for row in csv.DictReader(io.StringIO(sent))
                if row['operation'] == 'harvest'}
        self.assertEqual(rows, {str(went.pk): 'Fjord Slakteri', str(none.pk): 'no facility (destruction)'})
        entry = AuditLog.objects.get(entity_id=str(none.pk))
        self.assertEqual(logged(entry, 'Slaughter facility'), 'No facility')
        self.assertTrue(str(HarvestRecord.objects.get(operation=none)).endswith('→ No facility'))

    def test_fish_destroyed_at_a_facility_say_so_and_why_beside_its_name(self):
        """Stock records and the unit's history said "To Fjord Slakteri" alone, which reads as food; the reason chosen stood nowhere."""
        gone = self.harvest(count=200, kilos='10', facility=self.facility, purpose='destruction', loss_reason='sick')
        self.harvest(count=100, kilos='5', facility=self.facility)
        said = f'To {self.facility} · Destroyed, not for food · Sick'
        for look in LOOKS:
            for url, query in ((reverse('farm:production_units'), {'unit': str(self.t1.pk)}), (reverse('farm:stock_records'), {})):
                with self.subTest(look=look, url=url):
                    self.assertTrue(shown(said, self.client.get(url, {**query, 'ui': look})))
        file = self.client.get(reverse('farm:stock_records'), {'format': 'csv'})
        rows = [(row['record'] == str(gone.pk), row['to'], row['reason']) for row in csv.DictReader(
            io.StringIO(b''.join(file.streaming_content).decode('utf-8-sig'))) if row['operation'] == 'harvest']
        self.assertEqual(sorted(rows), [(False, 'Fjord Slakteri', ''), (True, 'Fjord Slakteri (destruction)', 'sick')])

    def test_the_message_after_the_save_says_they_did_not_go_to_food(self):
        saved = figures_right(self.client, self.url, self.data(facility=str(self.facility.pk)), follow=True)
        self.assertTrue(shown('Ensilage, not for food · Sick.', saved))

    def test_a_planned_harvest_whose_fish_were_destroyed_at_the_site(self):
        self.facility.capacity_tonnes_per_day = Decimal(1)
        self.facility.save()
        plan, later = (HandlingPlanItem.objects.create(
            kind='harvest', date=self.today, unit=self.t1, batch=self.batch, planned_count=9000, planned_kg=Decimal(kilos),
            facility=self.facility, transport=self.boat, vessel='MS Ronja') for kilos in (450, 700))
        self.assertEqual(harvest_read.day_loads([later])[later.pk].kg, 1150)
        for look in LOOKS:
            url = f'{self.url}?plan={plan.pk}&ui={look}'
            opened = self.client.get(url).context['form']
            self.assertEqual(opened['facility'].value(), self.facility.pk)
            typed = self.data(count='8000', plan_item=str(plan.pk), facility=str(opened['facility'].value()), vessel='')
            drafted = self.client.post(url, {**typed, '_draft': 'purpose'})
            form = drafted.context['form']
            # what was typed stands before what the plan offers, and the plan is still the one recorded
            self.assertEqual([str(form[name].value()) for name in ('count', 'facility', 'vessel', 'plan_item')],
                             ['8000', str(self.facility.pk), '', str(plan.pk)])
            self.assertTrue([note for note in form.handling.notes if note.endswith(
                'fish that do not go to food are not in the planned-slaughter notice; correct the notice if it was filed.')])
            self.assertFalse([note for note in form.handling.notes if 'reports this harvest' in note])
            food = self.client.post(url, {**typed, 'purpose': 'food', '_draft': 'purpose'}).context['form']
            self.assertFalse([note for note in food.handling.notes if 'planned-slaughter notice' in note])
        saved = figures_right(self.client, url, {**typed, 'facility': '', 'measured_weight_kg': '400'})
        self.assertEqual(saved.status_code, 302)
        plan.refresh_from_db()
        self.assertEqual((plan.operation.harvest_record.facility, harvest_read.placed(plan)), (None, (None, self.today)))
        self.assertEqual(harvest_read.day_loads([later])[later.pk].kg, 700)              # it is slaughtered nowhere
        for look in LOOKS:
            self.assertContains(self.client.get(reverse('farm:handlingplanitem_list'), {'ui': look}), 'Fjord Slakteri')

    def test_the_plans_facility_is_offered_for_food_and_no_facility_for_the_rest_until_the_person_chooses(self):
        other = make_facility('Nord Slakteri', 'N9')
        plan = HandlingPlanItem.objects.create(kind='harvest', date=self.today, unit=self.t1, batch=self.batch,
                                               planned_count=100, facility=self.facility)
        planned, elsewhere = str(self.facility.pk), str(other.pk)
        for look in LOOKS:
            url = f'{self.url}?plan={plan.pk}&ui={look}'

            def after(purpose, facility, **fields):
                """The facility the dialog shows once `purpose` was chosen; `loss_reason` is sent when it was asked."""
                data = self.data(purpose=purpose, facility=facility, plan_item=str(plan.pk), _draft='purpose')
                del data['loss_reason']
                page = self.client.post(url, {**data, **fields})
                if look == 'next':
                    shown_there = fields_of(page)['facility']
                    self.assertIn(str(page.context['form']['facility'].value()), json.dumps(shown_there))
                return page.context['form']['facility'].value()

            with self.subTest(look=look):
                for purpose in ('destruction', 'ensilage'):
                    self.assertEqual(after(purpose, planned), '')                        # from food: the plan's was offered
                    self.assertEqual(after(purpose, elsewhere), elsewhere)               # the person's own
                    self.assertEqual(after(purpose, planned, loss_reason=''), planned)   # chosen again: it stays
                    self.assertEqual(after(purpose, '', loss_reason='sick'), '')
                self.assertEqual(after('food', '', loss_reason='sick'), planned)
                self.assertEqual(after('food', elsewhere, loss_reason=''), elsewhere)
                # a refusal keeps what was chosen in a dialog that asked why; the plan's again, or none
                for facility in (planned, ''):
                    refused = self.client.post(url, self.data(facility=facility, plan_item=str(plan.pk), loss_reason=''))
                    self.assertEqual(refused.status_code, 422)
                    self.assertEqual(refused.context['form']['facility'].value(), facility)
                # saved while the redraw could not come (the network down): refused for the reason, and offered the same
                unasked = self.data(facility=planned, plan_item=str(plan.pk))
                del unasked['loss_reason']
                refused = self.client.post(url, unasked)
                self.assertEqual((refused.status_code, list(refused.context['form'].errors)), (422, ['loss_reason']))
                self.assertEqual(refused.context['form']['facility'].value(), '')
                # food without a facility is refused, never saved at the plan's behind the person's back
                refused = self.client.post(url, self.data(purpose='food', loss_reason='', plan_item=str(plan.pk)))
                self.assertEqual(list(refused.context['form'].errors), ['facility'])
        self.assertFalse(HarvestRecord.objects.exists())
        kept = figures_right(self.client, url, self.data(facility=planned, plan_item=str(plan.pk)))
        self.assertEqual(kept.status_code, 302)
        self.assertEqual(HarvestRecord.objects.get().facility, self.facility)

    def test_entered_again_it_says_what_the_voided_one_said_not_what_its_plan_offers(self):
        plan = HandlingPlanItem.objects.create(
            kind='harvest', date=self.today, unit=self.t1, batch=self.batch, planned_count=9000, facility=self.facility,
            transport=self.boat, vessel='MS Ronja')
        none = self.harvest(count=200, kilos='10', facility=None, purpose='ensilage', loss_reason='sick', plan_item=plan)
        services.void(self.user, none, 'Wrong count')
        [row] = [row for row in self.client.get(reverse('farm:stock_records'), {'ui': 'classic', 'voided': '1'}).context['rows']
                 if row['operation'].pk == none.pk]
        form = self.client.get(row['again_url']).context['form']
        self.assertEqual([form[name].value() for name in ('purpose', 'facility', 'transport', 'vessel')],
                         ['ensilage', None, None, ''])
        self.assertFalse(form.fields['facility'].required)
        answer = figures_right(self.client, row['again_url'], self.data(
            count='190', measured_weight_kg='9.5', plan_item=str(plan.pk), replaces=str(none.pk)))
        self.assertEqual(answer.status_code, 302)
        record = HarvestRecord.objects.get()
        self.assertEqual((record.facility, record.operation.replaces_id), (None, none.pk))
        # one that named its facility, as every harvest before: voided and entered again with it
        services.void(self.user, record.operation, 'It went to Nord after all')
        other = make_facility('Nord Slakteri', 'N9')
        named = self.harvest(count=50, kilos='2.5', facility=other, purpose='destruction', loss_reason='sick')
        services.void(self.user, named, 'Wrong count')
        [row] = [row for row in self.client.get(reverse('farm:stock_records'), {'ui': 'classic', 'voided': '1'}).context['rows']
                 if row['operation'].pk == named.pk]
        self.assertEqual(self.client.get(row['again_url']).context['form']['facility'].value(), other.pk)

    def test_a_facility_no_harvest_went_to_is_not_held_by_one_without(self):
        self.harvest(count=200, kilos='10', facility=None, purpose='ensilage', loss_reason='sick')
        self.assertEqual(self.facility.delete_blockers(), [])


class GuardWordsTests(HealthTestCase):
    def test_the_withdrawal_guard_says_that_they_went_to_no_facility(self):
        """A bath of ten days ago entered after fish of the unit were destroyed at the site today."""
        services.record_harvest(self.user, unit=self.t1, batch=self.batch, day=self.today, count=10,
                                measured_weight_kg=Decimal('1.25'), purpose='destruction', loss_reason='sick')
        medicine = self.medicine(days=30)
        with self.assertRaises(WithdrawalChanged) as asked:
            self.treat(medicine, 5, 5)
        said = ' '.join(warning.message() for warning in asked.exception.change.warnings)
        self.assertIn('10 fish to no slaughter facility)', said)
        self.assertNotIn('unknown', said)

    def test_fish_recorded_as_not_for_food_are_never_said_to_have_gone_there(self):
        food, medicine = 'medicated fish may have gone to food', self.medicine(days=30)
        facility = make_facility()
        for purpose, said in (('food', ''), ('destruction', 'Destroyed, not for food'), ('ensilage', 'Ensilage, not for food')):
            with self.subTest(purpose=purpose):
                services.record_harvest(self.user, unit=self.t1, batch=self.batch, day=self.today, count=10, purpose=purpose,
                                        measured_weight_kg=Decimal('1.25'), loss_reason='sick' if said else '',
                                        facility=None if said else facility)
        with self.assertRaises(WithdrawalChanged) as asked:
            self.treat(medicine, 5, 5)
        change = asked.exception.change
        treatment = self.treat(medicine, 5, 5, withdrawal_ack=change.fingerprint)
        entry = AuditLog.objects.get(entity_id=str(treatment.pk), severity='critical')
        logged_there = logged(entry, 'Withdrawal warnings acknowledged')
        for text in (' '.join(warning.message() for warning in change.warnings), logged_there):
            self.assertEqual([text.count(each) for each in (
                food, 'It is recorded as “Destroyed, not for food”.', 'It is recorded as “Ensilage, not for food”.')], [1, 1, 1])
        out = io.StringIO()
        call_command('check_withdrawal', stdout=out)
        lines = [line for line in out.getvalue().splitlines() if line.startswith('Harvest of ')]
        ending = 'Acknowledged when the treatment was recorded.'
        for went, recorded in ((facility.name, ''), ('no slaughter facility', 'It is recorded as “Destroyed, not for food”. '),
                               ('no slaughter facility', 'It is recorded as “Ensilage, not for food”. ')):
            [line] = [line for line in lines if f'(10 fish to {went})' in line and recorded in line]
            self.assertTrue(line.endswith(f'. {recorded}{ending}'), line)
