"""Complete the paperwork (plan/medicine-stock/SPEC.md v2, 4.7; N1): a treatment saved past a paperwork warning is
completed later, by a logged action with Treatments: Edit. It fills empty fields only: the source is set only from
blank, a recorded value is never changed nor cleared (void and record again), a voided treatment is refused, and the
treatment's marker leaves once nothing is missing. It writes through the withdrawal guard, which asks nothing: these
fields change no withdrawal."""
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from core.models import AuditLog

from ..health import services
from ..models import Treatment
from .helpers import role
from .test_treatment_source import SourceTestCase

RECORDED = '%s is already recorded: a treatment’s recorded details are not changed; void it and record it again.'


class PaperworkTests(SourceTestCase):
    def complete(self, treatment, **fields):
        from ..health.services import complete_paperwork
        return complete_paperwork(self.user, treatment, **fields)

    def test_the_missing_details_are_filled_logged_and_the_marker_leaves(self):
        from ..health.read import missing_paperwork
        treatment = self.gone_past(self.medicine(days=7))
        self.complete(treatment, medicine_source='outside', outside_supplier=self.pharma, outside_lots=' S-77 ',
                      outside_reference='4411')
        treatment.refresh_from_db()
        self.assertEqual((treatment.medicine_source, treatment.outside_supplier, treatment.outside_lots,
                          treatment.outside_reference, treatment.version), ('outside', self.pharma, 'S-77', '4411', 2))
        self.assertEqual(missing_paperwork(treatment), [])
        entry = AuditLog.objects.get(entity_type='treatment', entity_id=str(treatment.pk), action='update')
        self.assertEqual(entry.severity, AuditLog.Severity.NORMAL)
        self.assertEqual((entry.changes['Where the medicine came from'], entry.changes['Supplied by'],
                          entry.changes['Lot numbers'], entry.changes['Document number']),
                         ([None, {'msgid': 'Brought for this treatment'}], [None, 'Pharmaq AS (PHQ)'], [None, 'S-77'], [None, '4411']))

    def test_a_brought_medicines_supplier_is_added_later(self):
        from ..health.read import missing_paperwork
        treatment = self.gone_past(self.medicine(days=7), medicine_source='outside', outside_lots='S-77')
        self.complete(treatment, outside_supplier=self.pharma, outside_lots='S-77')   # the same lots: no change
        treatment.refresh_from_db()
        self.assertEqual((treatment.outside_supplier, treatment.outside_lots, missing_paperwork(treatment)),
                         (self.pharma, 'S-77', []))

    def test_a_recorded_value_is_never_changed_nor_the_source_moved_from_one_to_another(self):
        other = type(self.pharma).objects.create(name='Test Apotek', code='TAP', supplies=['medicines'])
        treatment = self.record(self.medicine(days=7), medicine_source='outside', outside_supplier=self.pharma,
                                outside_lots='S-77')
        cases = [({'outside_supplier': other}, 'outside_supplier', 'Supplied by'),
                 ({'outside_lots': 'S-78'}, 'outside_lots', 'Lot numbers'),
                 ({'medicine_source': 'store'}, 'medicine_source', 'Where the medicine came from')]
        for fields, field, label in cases:
            with self.subTest(fields=fields):
                self.assertEqual(self.refused(self.complete, treatment, **fields), {field: [RECORDED % label]})
        treatment.refresh_from_db()
        self.assertEqual((treatment.medicine_source, treatment.outside_supplier, treatment.outside_lots,
                          treatment.version), ('outside', self.pharma, 'S-77', 1))

    def test_the_source_is_set_from_blank_and_the_completed_record_is_held_to_the_same_rules(self):
        medicine = self.medicine(days=7)
        typed = self.gone_past(medicine, amount_value=Decimal('0.4'), amount_unit='KILO')
        self.assertEqual(self.refused(self.complete, typed, medicine_source='store'), {'amount_value': [
            'The amount of a medicine from the store is what is taken from the store: leave it empty.']})
        self.assertEqual(self.refused(self.complete, typed, medicine_source='medicated_feed'), {
            'medicine_source': ['Only an in-feed treatment is given in medicated feed.']})
        untyped = self.gone_past(medicine, amount_value=None, amount_unit='')
        self.assertEqual(self.refused(self.complete, untyped, medicine_source='store', outside_lots='S-1'), {
            'outside_lots': ['The supplier, the lots and the document are of a medicine brought for this treatment.']})
        self.complete(untyped, medicine_source='store')
        untyped.refresh_from_db()
        self.assertEqual(untyped.medicine_source, 'store')

    def test_a_voided_treatment_is_refused_and_so_is_a_person_without_treatments_edit(self):
        treatment = self.gone_past(self.medicine(days=7))
        self.going_on(services.void_treatment, self.user, treatment, 'Wrong unit')
        self.assertEqual(self.refused(self.complete, Treatment.all_objects.get(pk=treatment.pk),
                                      medicine_source='store'), {'__all__': ['This treatment is voided.']})
        reader = get_user_model().objects.create_user('reader', password='x')
        reader.groups.add(role('Health reader', 'view_treatment', 'add_treatment'))
        from ..health.services import complete_paperwork
        with self.assertRaises(PermissionDenied):
            complete_paperwork(reader, treatment, medicine_source='store')

    def test_fish_held_today_are_not_asked_about(self):
        treatment = self.gone_past(self.medicine(days=7), medicine_source='outside')
        self.assertEqual(len(self.held()), 1)
        self.complete(treatment, outside_supplier=self.pharma)          # no WithdrawalChanged: nothing to ask
        self.assertEqual(len(self.held()), 1)


class PaperworkPageTests(SourceTestCase):
    def test_the_dialog_offers_the_empty_fields_only_and_fills_them(self):
        treatment = self.gone_past(self.medicine(days=7), medicine_source='outside', outside_lots='S-77')
        url = reverse('farm:treatment_paperwork', args=[treatment.pk])
        form = self.client.get(url).context['form']
        self.assertEqual([name for name in form.fields if name != 'withdrawal_ack'],
                         ['outside_supplier', 'outside_reference'])
        back = reverse('farm:treatments')
        response = self.client.post(f'{url}?next={back}', {'outside_supplier': str(self.pharma.pk),
                                                           'outside_reference': '4411'})
        self.assertRedirects(response, back, fetch_redirect_response=False)
        treatment.refresh_from_db()
        self.assertEqual((treatment.outside_supplier, treatment.outside_reference), (self.pharma, '4411'))
        page = self.client.get(back)
        self.assertEqual([row['paperwork_url'] for row in page.context['rows']], [''])

    def test_the_row_action_needs_treatments_edit(self):
        treatment = self.gone_past(self.medicine(days=7))
        [row] = self.client.get(reverse('farm:treatments')).context['rows']
        self.assertTrue(row['paperwork_url'].startswith(reverse('farm:treatment_paperwork', args=[treatment.pk])))
        reader = get_user_model().objects.create_user('reader', password='x')
        reader.groups.add(role('Health reader', 'view_treatment'))
        self.client.force_login(reader)
        [row] = self.client.get(reverse('farm:treatments')).context['rows']
        self.assertEqual(row['paperwork_url'], '')
        self.assertEqual(self.client.get(reverse('farm:treatment_paperwork', args=[treatment.pk])).status_code, 403)
