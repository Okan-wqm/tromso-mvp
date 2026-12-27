"""A temperature probe moved, taken out or its binding ended "since" a time before closed probe days of it (the audit's
MON-V1, 26.12.2026): those days go on counting its readings as the water of the place it left, where a withdrawal can
end too early; the dialog said nothing. Now it names them and asks; going on is logged as critical. Never blocked."""
from datetime import datetime, time

from django.core.exceptions import ValidationError
from django.urls import reverse

from core.models import AuditLog
from farm.models import ProbeDay
from farm.tests.helpers import point_of, role
from farm.tests.test_degree_days_sources import SourcesCase
from farm.tests.test_stock import make_unit

from sensors import bindings
from sensors.models import Binding

ACK = bindings.CLOSED_DAYS_ACK


class ClosedDaysLeftTests(SourcesCase):
    def setUp(self):
        super().setUp()
        self.t2 = make_unit('T-92', self.t1.production_department)
        self.probed('14', 3, 2, 1)
        for days_ago in (3, 2, 1):
            self.job(days_ago)
        self.user.groups.add(role('Sensor keeper', 'view_binding', 'add_binding', 'change_binding',
                                  'view_device', 'view_channel'))
        self.client.force_login(self.user)
        self.at = datetime.combine(self.day(2), time(9), tzinfo=self.zone())
        self.typed = f'{self.day(2).isoformat()}T09:00'

    def assertLeft(self, days):
        self.assertEqual(ProbeDay.objects.filter(voided_at=None).count(), 3)               # the days stay as they are
        entry = AuditLog.objects.filter(severity='critical').latest('created_at')
        self.assertIn('Closed days left as they are', entry.changes)
        self.assertIn(f'({days} days)', str(entry.changes['Closed days left as they are']))

    def test_the_service_asks_and_logs_it_and_a_later_time_asks_nothing(self):
        with self.assertRaises(ValidationError) as asked:
            bindings.move(self.user, self.probe, self.at, point=point_of(self.t2))
        self.assertEqual(list(asked.exception.message_dict), [ACK])
        self.assertIn('T-01', asked.exception.message_dict[ACK][0])
        left = bindings.closed_days_left([(self.probe.bindings.get(), self.at, None)])
        self.assertEqual([row.day for row in left.rows], [self.day(2), self.day(1)])
        stays = self.probe.bindings.get()                                                   # another role at its place
        self.assertFalse(bindings.closed_days_left([(stays, self.at, stays.target)]))
        bindings.move(self.user, self.probe, self.at, point=point_of(self.t2), closed_days_ack=left.fingerprint)
        self.assertLeft(2)
        # from today on: no closed day of its new place holds its readings
        bindings.unbind(self.user, self.probe, datetime.combine(self.today, time(0), tzinfo=self.zone()))

    def test_the_move_dialog_names_the_days_and_goes_on_past_them(self):
        url = reverse('sensors:binding_create')
        data = {'channel': self.probe.pk, 'target': f'point:{point_of(self.t2).pk}', 'role': 'primary',
                'valid_from': self.typed, 'note': ''}
        self.assertNotContains(self.client.get(url), ACK)
        response = self.client.post(url, data, headers={'X-Modal': '1'})
        self.assertContains(response, 'a withdrawal of the fish there can end too early', status_code=response.status_code)
        field = response.context['form'][ACK]
        self.assertEqual(Binding.objects.count(), 1)
        self.client.post(url, {**data, ACK: 'something else'}, headers={'X-Modal': '1'})
        self.assertEqual(Binding.objects.count(), 1)
        self.client.post(url, {**data, ACK: field.field.widget.fingerprint}, headers={'X-Modal': '1'})
        self.assertEqual(Binding.objects.count(), 2)
        self.assertLeft(2)

    def test_the_device_dialog_too_and_out_of_the_water(self):
        url = reverse('sensors:device_move')
        data = {'device': self.device.pk, 'target': 'out', 'role': 'primary', 'valid_from': self.typed, 'note': ''}
        response = self.client.post(url, data, headers={'X-Modal': '1'})
        fingerprint = response.context['form'][ACK].field.widget.fingerprint
        self.assertTrue(Binding.objects.get().valid_to is None)
        self.client.post(url, {**data, ACK: fingerprint}, headers={'X-Modal': '1'})
        self.assertEqual(Binding.objects.get().valid_to, self.at)
        self.assertLeft(2)

    def test_an_end_edited_back_too_and_only_the_days_between(self):
        end = datetime.combine(self.day(1), time(9), tzinfo=self.zone())
        left = bindings.closed_days_left([(self.probe.bindings.get(), end, None)])
        binding = bindings.unbind(self.user, self.probe, end, closed_days_ack=left.fingerprint)
        url = reverse('sensors:binding_edit', args=[binding.pk])
        data = {'valid_to': self.typed, 'note': 'it was out before', 'version': Binding.objects.get().version}
        response = self.client.post(url, data, headers={'X-Modal': '1'})
        fingerprint = response.context['form'][ACK].field.widget.fingerprint
        self.client.post(url, {**data, ACK: fingerprint}, headers={'X-Modal': '1'})
        binding.refresh_from_db()
        self.assertEqual(binding.valid_to, self.at)
        self.assertEqual(AuditLog.objects.filter(entity_id=str(binding.pk)).latest('created_at').severity, 'critical')
        self.assertLeft(2)

    def test_an_edit_that_leaves_no_closed_day_is_saved_without_a_question(self):
        # the first version of this dialog failed on every save: the box has no column in the binding
        binding = self.probe.bindings.get()
        self.assertNotContains(self.client.get(reverse('sensors:binding_edit', args=[binding.pk])), ACK)
        response = self.client.post(reverse('sensors:binding_edit', args=[binding.pk]), {
            'valid_to': '', 'note': 'by the inlet', 'version': binding.version}, headers={'X-Modal': '1'})
        self.assertEqual(response.status_code, 204)
        entry = AuditLog.objects.filter(entity_id=str(binding.pk)).latest('created_at')
        self.assertEqual((entry.severity, list(entry.changes)), ('normal', ['Note']))
