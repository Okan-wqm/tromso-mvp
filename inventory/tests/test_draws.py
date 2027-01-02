"""Take from the store (plan/medicine-stock/SPEC.md v2, 2.4, 4.2, 5.1, 5.7, 5.17; M1, M6): a treatment whose medicine
comes from the farm's store takes it as a recorded issue of a named lot, one lot in one location per taking, through
the store's one write path. The taking's operation is an issue for the treatment with no notes, its draw links it to the
treatment and is written before the log entry; it is refused for a voided treatment, one whose medicine was not from
the store, another medicine's lot, a day outside the course or not come yet, an expired lot and a shortfall. The reason
"treatment" belongs to takings: a plain issue never gives it. The store check names what got past the write path."""
import uuid
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from unittest import mock
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.urls import reverse

from core.models import AuditLog
from core.testing import CLOCK
from farm import withdrawal_gate
from farm.health import services as health_services
from farm.models import Medicine, Site, Treatment
from farm.stock import services as stock_services
from farm.stock.dates import shown_date
from farm.tests.helpers import PRESCRIBED, brought, going_on, make_species, not_asked_again, role
from farm.tests.test_stock import make_unit

from .. import integrity, services
from ..models import InventoryLine, InventoryOperation, InventoryLot
from .test_medicine_stock import MODAL, MedicineFixtures

D = Decimal
HEALTH = ('view_treatment', 'add_treatment', 'change_treatment', 'delete_treatment', 'view_tank', 'view_medicine')


class DrawFixtures(MedicineFixtures):
    """The medicine cabinet's Test Florfenicol (2.5 L of lot S1) and a course of it from the store in T-01, whose fish
    were stocked ten days ago: three days back to one day back."""

    def setUp(self):
        super().setUp()
        self.enterContext(not_asked_again())
        self.user.groups.add(role('Health keeper', *HEALTH))
        self.boss = get_user_model().objects.create_superuser('boss', 'boss@example.com', 'x')
        self.t1 = make_unit('T-01', self.hall)
        stock_services.record_input(self.boss, species=make_species(), input_stage='fry', origin='own_hatchery',
                                    day=self.day(10), lines=[(self.t1, 1000, D('80'))])
        self.stock()
        self.treatment = self.course()

    def course(self, first=3, last=1, **fields):
        values = {'units': [self.t1], 'method': 'bath', 'reason': 'bacterial', 'start_date': self.day(first),
                  'end_date': self.day(last), 'medicine': self.medicine, 'medicine_source': 'store',
                  **PRESCRIBED, **fields}
        return going_on(health_services.record_treatment, self.boss, **values)

    def take(self, user=None, **fields):
        from ..services import draw_for_treatment
        values = {'treatment': self.treatment, 'location': self.cabinet, 'lot': self.medicine_lot(), 'day': self.day(2),
                  'quantity': D('0.4'), **fields}
        return draw_for_treatment(user or self.user, **values)

    def refused(self, call, *args, **kwargs):
        with self.assertRaises(ValidationError) as caught:
            call(*args, **kwargs)
        return caught.exception.message_dict


class DrawTests(DrawFixtures):
    def test_a_taking_is_an_issue_for_the_treatment_with_its_draw_and_two_log_entries(self):
        from ..models import TreatmentDraw
        operation = self.take()
        self.assertEqual((operation.kind, operation.reason, operation.notes, operation.date),
                         ('issue', 'treatment', '', self.day(2)))
        [line] = InventoryLine.objects.filter(operation=operation)
        self.assertEqual((line.lot, line.location, line.kind, line.quantity),
                         (self.medicine_lot(), self.cabinet, 'out', D('-0.400')))
        draw = TreatmentDraw.objects.get()
        self.assertEqual((draw.operation, draw.treatment), (operation, self.treatment))
        self.assertEqual(self.held(), D('2.1'))
        logged = AuditLog.objects.filter(entity_type='inventory operation', entity_id=str(operation.pk)).get()
        self.assertEqual(logged.action, AuditLog.Action.CREATE)
        about = AuditLog.objects.get(entity_type='taking for a treatment', entity_id=str(draw.pk))
        self.assertEqual(about.entity_label, health_services.treatment_label(self.treatment))
        self.assertStoreAddsUp()

    def test_the_draw_is_written_before_the_log_entry(self):
        # M1: the log entry is stamped with the work of what it is about; the draw makes the taking the treatment's
        from ..models import TreatmentDraw
        seen, log = [], services._log

        def watched(user, action, operation, zone):
            seen.append(TreatmentDraw.objects.filter(operation=operation).exists())
            return log(user, action, operation, zone)

        with mock.patch.object(services, '_log', watched):
            self.take()
        self.assertEqual(seen, [True])

    def test_the_rules_of_a_taking(self):
        other = Medicine.objects.create(name='Test Oxytet', kind='antibacterial', administration='bath',
                                        active_substance='oxytetracycline')
        self.post_delivery([self.row(product=f'medicine:{other.pk}', lot_number='S2')])
        other_lot = InventoryLot.objects.get(number='S2')
        self.post_delivery([self.row(lot_number='S3', expiry_date=self.day(3).isoformat())], expired_ack='on')
        expired = InventoryLot.objects.get(number='S3')
        fetched = self.course(**brought(self.vet))
        ahead = self.course(first=1, last=-2)
        voided = self.course()
        going_on(health_services.void_treatment, self.boss, voided, 'Wrong unit')
        course = f'{shown_date(self.day(3))} to {shown_date(self.day(1))}'
        cases = [
            ({'treatment': Treatment.all_objects.get(pk=voided.pk)}, {'__all__': ['This treatment is voided.']}),
            ({'treatment': fetched}, {'__all__': ['The medicine of this treatment was not from the store.']}),
            ({'lot': other_lot}, {'lot': ['Lot S2 is of Test Oxytet, not of Test Florfenicol.']}),
            ({'day': self.day(4)}, {'date': [f'The medicine is taken on a day of the course: {course}.']}),
            ({'treatment': ahead, 'day': self.day(-1)}, {'date': ['The date cannot be in the future.']}),
            ({'lot': expired}, {'lot': [f'Lot S3 of Test Florfenicol expired on {shown_date(self.day(3))}: an expired '
                                        'medicine is never given. Write it off.']}),
            ({'quantity': D('3')}, {'quantity': [f'Only 2.5 L of Test Florfenicol, lot S1, are in MC-1 on '
                                                 f'{shown_date(self.day(2))}.']}),
        ]
        for fields, said in cases:
            with self.subTest(fields=sorted(fields)):
                self.assertEqual(self.refused(self.take, **fields), said)
        self.assertFalse(InventoryOperation.objects.filter(kind='issue').exists())

    def test_a_lot_is_given_through_its_expiry_day_and_never_after(self):
        self.post_delivery([self.row(lot_number='S4', expiry_date=self.day(2).isoformat())])
        lot = InventoryLot.objects.get(number='S4')
        self.take(lot=lot, day=self.day(2))
        self.assertEqual(list(self.refused(self.take, lot=lot, day=self.day(1))), ['lot'])

    def test_a_taking_needs_storage_create_and_treatments_read(self):
        for perms in (('add_inventoryoperation',), ('view_treatment',)):
            with self.subTest(perms=perms):
                person = get_user_model().objects.create_user(f'p{len(perms[0])}', password='x')
                person.groups.add(role(f'Only {perms[0]}', *perms))
                with self.assertRaises(PermissionDenied):
                    self.take(user=person)


class TakingClockTests(DrawFixtures):
    """A taking's day is judged on the clock of the site where the fish are and the store's location is (SPEC 4.2,
    step 6; farm.stock.dates), never on UTC's, which the server keeps: west of UTC (Los Angeles at 17:00, already
    tomorrow in UTC) and east of it (Tokyo at 07:00, still yesterday in UTC). The dialog dates a taking on the site's
    today too."""

    def test_a_taking_is_dated_on_the_sites_clock_never_on_utcs(self):
        course = self.course(first=3, last=-1)                     # its days run to tomorrow
        today = self.today
        for zone, hour, utc_day in (('America/Los_Angeles', 17, today + timedelta(days=1)),
                                    ('Asia/Tokyo', 7, today - timedelta(days=1))):
            moment = datetime.combine(today, time(hour), tzinfo=ZoneInfo(zone))
            with self.subTest(zone=zone), transaction.atomic(), mock.patch(CLOCK, return_value=moment.astimezone(UTC)):
                Site.objects.filter(pk=self.bergen.pk).update(timezone=zone)
                self.assertEqual(moment.astimezone(UTC).date(), utc_day)
                # signed in at the held moment: a session signed in at the real one idles out a day away from it (the
                # stack run of 13.12.2026 after Oslo's midnight: LA's 17:00 was 26 hours ahead, the page a redirect)
                self.client.force_login(self.user)
                form = self.client.get(reverse('inventory:take', args=[course.pk]), headers=MODAL).context['form']
                self.assertEqual(form.fields['date'].initial, today)
                taken = self.take(treatment=course, day=today, quantity=D('0.1'))
                self.assertEqual(taken.date, today)
                if utc_day > today:                                # UTC's today is the site's tomorrow
                    self.assertEqual(self.refused(self.take, treatment=course, day=utc_day, quantity=D('0.1')),
                                     {'date': ['The date cannot be in the future.']})
                transaction.set_rollback(True)


class VoidRuleTests(DrawFixtures):
    def test_one_rule_decides_who_is_offered_the_void_of_a_taking(self):
        # SPEC 8.1: a taking is voided with Storage: Delete and Treatments: Read (it names its treatment). One rule
        # (inventory.services.may_void) decides the service, the void page and Movements' row action: someone with
        # Storage: Delete alone voids a delivery, and is neither offered the void of a taking nor shown its dialog
        taking = self.take()
        delivery = InventoryOperation.objects.get(kind='receipt')
        voider = get_user_model().objects.create_user('voider', password='x')
        voider.groups.add(role('Voids the store only', 'view_inventoryoperation', 'delete_inventoryoperation',
                               'view_storagelocation'))
        self.client.force_login(voider)
        rows = self.client.get(reverse('inventory:storage'), {'tab': 'movements'}).context['operations']
        offered = {row['operation'].pk: row['void_url'] for row in rows if not row.get('anonymous')}
        self.assertEqual(offered[taking.pk], '')
        self.assertTrue(offered[delivery.pk])
        url = reverse('inventory:void', args=[taking.pk])
        self.assertEqual(self.client.get(url, headers=MODAL).status_code, 403)
        self.assertEqual(self.client.post(url, {'reason': 'Taken by mistake'}, headers=MODAL).status_code, 403)
        self.assertFalse(InventoryOperation.all_objects.get(pk=taking.pk).is_deleted)


class ReasonTests(MedicineFixtures):
    def test_treatment_is_the_reason_of_takings_only(self):
        # M6 (SPEC 5.17): a feed issued "for treatment" and fed would leave the store twice
        self.receive('100')
        refused = self.refused(services.issue, self.user, location=self.store, lot=self.lot(), day=self.day(1),
                               quantity=D('5'), reason='treatment')
        self.assertEqual(refused, {'reason': ['Taking for a treatment is done from the treatment (Operations › Health '
                                              '› Treatments, Take from the store).']})
        form = self.client.get(reverse('inventory:issue'), headers=MODAL).context['form']
        self.assertNotIn('treatment', [value for value, _label in form.fields['reason'].choices])

    def refused(self, call, *args, **kwargs):
        with self.assertRaises(ValidationError) as caught:
            call(*args, **kwargs)
        return caught.exception.message_dict


class TakeDialogTests(DrawFixtures):
    def test_the_dialog_offers_the_medicines_lots_with_stock_and_takes_one(self):
        self.post_delivery([self.row(lot_number='S3', expiry_date=self.day(3).isoformat())], expired_ack='on')
        url = reverse('inventory:take', args=[self.treatment.pk])
        form = self.client.get(url, headers=MODAL).context['form']
        offered = {bucket.lot.number for bucket in form.fields['source'].buckets.values()}
        self.assertEqual(offered, {'S1', 'S3'})               # S3 expired before today's taking: listed, refused
        data = {'token': str(form.fields['token'].initial), 'source': f'{self.cabinet.pk}:{self.medicine_lot().pk}',
                'date': self.day(2).isoformat(), 'quantity': '0,4', 'at': '', 'side': ''}
        response = self.client.post(url, data, headers={**MODAL, 'Accept-Language': 'nb'})
        self.assertEqual(response.status_code, 204, response.content.decode()[:2000])
        self.assertEqual(self.held(), D('2.1'))

    def test_a_store_treatment_recorded_goes_on_to_take_from_the_store(self):
        from farm.tests.test_health import treatment_data
        back = reverse('farm:treatments')
        data = treatment_data([self.t1], method='bath', medicine=str(self.medicine.pk), reason='bacterial',
                              start_date=self.day(1).isoformat(), end_date=self.day(1).isoformat(),
                              medicine_source='store', **PRESCRIBED)
        response = self.client.post(f"{reverse('farm:treatment_record')}?next={back}", data)
        recorded = Treatment.objects.latest('created_at')
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response['Location'].startswith(reverse('inventory:take', args=[recorded.pk])),
                        response['Location'])

    def test_one_rule_decides_who_is_sent_on_to_take_from_the_store(self):
        # SPEC 8.1: Take from the store needs Storage: Create and Treatments: Read (a taking names its treatment). One
        # rule (inventory.services.may_take; the farm's pages ask it through the store hook) decides the dialog, where a
        # store treatment's save goes on to and the Treatments list's action: someone who records treatments and stock
        # but may not read treatments is sent back, never on to a dialog that refuses them.
        from farm.health import store
        from farm.tests.test_health import treatment_data
        writer = get_user_model().objects.create_user('writer', password='x')
        writer.groups.add(role('Records only', 'add_treatment', 'view_tank', 'view_medicine', 'add_inventoryoperation',
                               'view_inventoryoperation', 'view_storagelocation'))
        self.client.force_login(writer)
        back = reverse('inventory:storage')
        data = treatment_data([self.t1], method='bath', medicine=str(self.medicine.pk), reason='bacterial',
                              start_date=self.day(1).isoformat(), end_date=self.day(1).isoformat(),
                              medicine_source='store', **PRESCRIBED)
        response = self.client.post(f"{reverse('farm:treatment_record')}?next={back}", data)
        recorded = Treatment.objects.latest('created_at')
        self.assertEqual(recorded.medicine_source, 'store')
        self.assertEqual((response.status_code, response['Location']), (302, back))
        self.assertEqual(self.client.get(reverse('inventory:take', args=[recorded.pk]), headers=MODAL).status_code, 403)
        # with no store registered there is nothing to take from: nobody is offered it, nor sent on to it
        self.client.force_login(self.user)
        with mock.patch.object(store, '_provider', store.NoStore()):
            rows = self.client.get(reverse('farm:treatments')).context['rows']
            self.assertEqual({row['take_url'] for row in rows}, {''})
            response = self.client.post(f"{reverse('farm:treatment_record')}?next={back}", data)
            self.assertEqual((response.status_code, response['Location']), (302, back))


class StoreCheckTests(DrawFixtures):
    def test_the_store_check_names_a_taking_written_behind_the_write_path(self):
        from ..models import TreatmentDraw
        lot = self.medicine_lot()

        def issue(reason, notes='', kind='issue'):
            operation = InventoryOperation.objects.create(kind=kind, date=self.day(2), reason=reason, notes=notes)
            InventoryLine.objects.create(operation=operation, lot=lot, location=self.cabinet, kind='out',
                                         quantity=D('-0.1'))
            return operation

        bare = issue('treatment')                                  # a medicine issued with no draw
        written_off = issue('damaged', kind='write_off')
        TreatmentDraw.objects.create(operation=written_off, treatment=self.treatment)
        noted = issue('treatment', notes='by hand')
        TreatmentDraw.objects.create(operation=noted, treatment=self.treatment)
        fetched = self.course(**brought(self.vet))
        TreatmentDraw.objects.create(operation=issue('treatment'), treatment=fetched)
        voided = self.course()
        TreatmentDraw.objects.create(operation=issue('treatment'), treatment=voided)
        with withdrawal_gate.opened('test: a treatment voided behind the write path'):
            Treatment.all_objects.filter(pk=voided.pk).update(is_deleted=True, void_reason='Written behind')
        outside = TreatmentDraw.objects.create(operation=issue('treatment'), treatment=self.treatment)
        InventoryOperation.objects.filter(pk=outside.operation_id).update(date=self.day(5))
        self.receive('100')
        feed = InventoryOperation.objects.create(kind='issue', date=self.day(1), reason='treatment')
        InventoryLine.objects.create(operation=feed, lot=self.lot(), location=self.store, kind='out', quantity=D('-1'))
        found = '\n'.join(integrity.problems())
        for said in (f'Issue {bare.pk} of {bare.date} takes out a medicine',
                     f'Write-off {written_off.pk} of {written_off.date} is drawn for a treatment',
                     f'Issue {noted.pk} of {noted.date} is drawn for a treatment with notes',
                     'whose medicine was not from the store',
                     'is drawn for a voided treatment',
                     'outside the days of its treatment',
                     f'Issue {feed.pk} of {feed.date} is for a treatment with no taking'):
            with self.subTest(said=said):
                self.assertIn(said, found)


class EnterAgainTests(DrawFixtures):
    """M2 (SPEC 3, 5.16): Enter again never crosses the seal. A taking is entered again only as a taking, of the same
    treatment or of the one recorded in its place (a live treatment of the same medicine whose course covers the day,
    in the same confidential work); a plain issue only as a plain issue; once."""

    def voided_taking(self):
        taking = self.take()
        services.void(self.user, taking, 'Wrong quantity')
        return taking

    def again_url(self, operation):
        """The Enter again of `operation` in Movements (voided shown), as the person signed in reads it."""
        rows = self.client.get(reverse('inventory:storage'), {'tab': 'movements', 'voided': '1'}).context['operations']
        [row] = [row for row in rows if not row.get('anonymous') and row['operation'].pk == operation.pk]
        return row['again_url']

    def post_take(self, url, form, **fields):
        """Take from the store at `url` sent with what its dialog `form` was filled in with, and `fields`."""
        data = {'token': str(uuid.uuid4()), 'source': form.initial['source'], 'date': form.initial['date'].isoformat(),
                'quantity': str(form.initial['quantity']), 'at': '', 'side': '',
                'replaces': str(form.initial['replaces']), **fields}
        return self.client.post(url, data, headers=MODAL)

    def test_a_voided_taking_is_entered_again_from_movements_in_take_from_the_store(self):
        # M2 end to end: Movements offers Enter again on a voided taking in Take from the store, for its treatment, with
        # its lot in its location, its day and quantity filled in; it is entered again once and then offered no more
        taking = self.voided_taking()
        again = self.again_url(taking)
        self.assertTrue(again.startswith(reverse('inventory:take', args=[self.treatment.pk]) + '?'), again)
        dialog = self.client.get(again, headers=MODAL)
        form = dialog.context['form']
        self.assertEqual((form.initial['replaces'], form.initial['date'], form.initial['quantity'],
                          form.initial['source']),
                         (taking.pk, taking.date, D('0.4'), f'{self.cabinet.pk}:{self.medicine_lot().pk}'))
        self.assertContains(dialog, 'Entered again in place of the voided issue of')
        sent = self.post_take(again, form, quantity='0.5')
        self.assertEqual(sent.status_code, 204, sent.content.decode()[:2000])
        entered = InventoryOperation.objects.get(replaces=taking)
        self.assertEqual((entered.draw.treatment, entered.date), (self.treatment, taking.date))
        self.assertEqual(self.held(), D('2.0'))
        self.assertEqual(self.again_url(taking), '')
        refused = self.post_take(again, form)
        self.assertEqual(refused.status_code, 422)
        self.assertIn('It was already entered again.', refused.context['form'].non_field_errors())
        self.assertStoreAddsUp()

    def test_a_taking_whose_treatment_was_voided_is_entered_again_for_the_one_recorded_in_its_place(self):
        # SPEC 4.4: a wrong unit: void the taking, void the treatment, record it again, then Enter again on the taking;
        # until the new course is recorded there is nothing to enter it again for
        taking = self.voided_taking()
        going_on(health_services.void_treatment, self.boss, self.treatment, 'Wrong unit')
        self.assertEqual(self.again_url(taking), '')
        in_its_place = self.course()
        again = self.again_url(taking)
        self.assertTrue(again.startswith(reverse('inventory:take', args=[in_its_place.pk]) + '?'), again)
        form = self.client.get(again, headers=MODAL).context['form']
        sent = self.post_take(again, form)
        self.assertEqual(sent.status_code, 204, sent.content.decode()[:2000])
        self.assertEqual(InventoryOperation.objects.get(replaces=taking).draw.treatment, in_its_place)

    def test_a_taking_is_entered_again_only_for_a_course_that_covers_its_day(self):
        # SPEC 3: the one recorded in its place is a live treatment of the same medicine whose course covers its day
        taking = self.voided_taking()                                       # on day 2
        later = self.course(first=1, last=0)
        said = ('A taking for a treatment is entered again as a taking for the same treatment, or for the one recorded '
                'in its place.')
        self.assertEqual(self.refused(self.take, treatment=later, day=self.day(1), replaces=taking),
                         {'replaces': [said]})

    def test_a_taking_is_entered_again_as_a_taking_of_its_treatment_or_the_one_recorded_in_its_place(self):
        again = self.take(quantity=D('0.5'), replaces=self.voided_taking())
        self.assertEqual(InventoryLine.objects.get(operation=again).quantity, D('-0.500'))
        in_its_place = self.course()
        self.take(treatment=in_its_place, replaces=self.voided_taking())
        self.assertStoreAddsUp()

    def test_a_taking_is_not_entered_again_for_another_medicine_nor_as_a_plain_issue(self):
        other = Medicine.objects.create(name='Test Oxytet', kind='antibacterial', administration='bath',
                                        active_substance='oxytetracycline')
        self.post_delivery([self.row(product=f'medicine:{other.pk}', lot_number='S2')])
        foreign = self.course(medicine=other)
        taking = self.voided_taking()
        said = ('A taking for a treatment is entered again as a taking for the same treatment, or for the one recorded '
                'in its place.')
        self.assertEqual(self.refused(self.take, treatment=foreign, lot=InventoryLot.objects.get(number='S2'),
                                      replaces=taking), {'replaces': [said]})
        self.receive('100')
        self.assertEqual(self.refused(services.issue, self.user, location=self.store, lot=self.lot(), day=self.day(2),
                                      quantity=D('1'), reason='samples', replaces=taking),
                         {'replaces': ['Only an issue that is not a taking is entered again here.']})

    def test_a_plain_issue_is_not_entered_again_as_a_taking_and_nothing_twice(self):
        self.receive('100')
        plain = services.issue(self.user, location=self.store, lot=self.lot(), day=self.day(2), quantity=D('1'),
                               reason='samples')
        services.void(self.user, plain, 'Wrong lot')
        said = ('A taking for a treatment is entered again as a taking for the same treatment, or for the one recorded '
                'in its place.')
        self.assertEqual(self.refused(self.take, replaces=plain), {'replaces': [said]})
        taking = self.voided_taking()
        self.take(replaces=taking)
        self.assertEqual(self.refused(self.take, replaces=taking), {'replaces': ['It was already entered again.']})
