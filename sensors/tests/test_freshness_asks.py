"""How long a channel's value stays fresh (MON-V2, MON-C3). Longer than it was and than its quantity's default is asked with
one box and logged as critical, never refused; shorter than its device can keep up with is said, never refused."""
from core.models import AuditLog
from sensors.models import Channel

from .test_pages import PagesCase, url

ACK = 'longer_fresh_ack'
DAY = 86400


class LongerFreshTests(PagesCase):
    def edit(self, **changes):
        return self.client.post(url('channel', 'edit', self.channel.pk), self.posted('channel', self.channel, **changes))

    def fresh(self):
        self.channel.refresh_from_db()
        return self.channel.fresh_s

    def logged(self, action='update'):
        return list(AuditLog.objects.filter(entity_id=str(self.channel.pk), action=action)
                    .order_by('created_at').values_list('severity', flat=True))

    def test_twenty_days_is_asked_then_stored_and_logged_as_critical(self):
        response = self.edit(heartbeat_s=DAY, fresh_heartbeats=20)
        self.assertEqual(response.status_code, 200)
        form = response.context['form']
        self.assertEqual(list(form.errors), [ACK])
        self.assertIn('fresh for 20 d (until now 3 min)', form.errors[ACK][0])
        self.assertContains(response, f'name="{ACK}"')                            # the box, on the tab that asks
        self.assertEqual([tab['key'] for tab in form.tab_list() if tab['has_errors']], ['reduction'])
        self.assertEqual((self.fresh(), self.logged()), (180, []))
        self.assertEqual(self.edit(heartbeat_s=DAY, fresh_heartbeats=20, **{ACK: 'on'}).status_code, 302)
        self.assertEqual((self.fresh(), self.logged()), (20 * DAY, ['critical']))

    def test_shorter_and_back_to_the_default_are_free(self):
        self.assertEqual(self.edit(fresh_heartbeats=2).status_code, 302)
        self.assertEqual(self.edit(fresh_heartbeats=3).status_code, 302)          # its quantity's own default
        self.assertEqual((self.fresh(), self.logged()), (180, ['normal', 'normal']))

    def test_another_field_of_a_channel_that_is_long_already_is_not_asked(self):
        Channel.objects.filter(pk=self.channel.pk).update(fresh_heartbeats=20)
        self.channel.refresh_from_db()
        self.assertEqual(self.edit(name='Another name').status_code, 302)
        self.assertEqual(self.logged(), ['normal'])

    def test_a_new_channel_is_asked_too(self):
        data = {'device': self.device.pk, 'code': 'o2-1', 'name': 'O2', 'note': '', 'value_path': '/o2', 'item_name': '',
                'quantity': 'oxygen_mg_l', 'unit': '', 'unit_factor': '1', 'unit_offset': '0', 'address_protocol': 'mqtt',
                'address': '{}', 'reduction': 'all', 'deadband': '', 'heartbeat_s': '3600', 'fresh_heartbeats': '20',
                'range_min': '', 'range_max': '', 'state': 'active'}
        response = self.client.post(url('channel', 'create'), data)
        self.assertEqual(list(response.context['form'].errors), [ACK])
        self.assertFalse(Channel.objects.filter(code='O2-1').exists())
        self.assertIn(self.client.post(url('channel', 'create'), {**data, ACK: 'on'}).status_code, (204, 302))
        self.channel = Channel.objects.get(code='O2-1')
        self.assertEqual((self.logged('create'), self.logged()), (['normal'], ['critical']))

    def test_a_freshness_too_short_for_the_device_is_said_and_stored(self):
        type(self.device).objects.filter(pk=self.device.pk).update(expected_interval_s=60)
        response = self.client.post(url('channel', 'edit', self.channel.pk),
                                    self.posted('channel', self.channel, fresh_heartbeats=1), follow=True)
        self.assertEqual(self.fresh(), 60)
        self.assertContains(response, 'A value is fresh for 60 seconds only')
        self.assertContains(response, 'may come after 120')
        self.assertContains(self.client.get(url('channel', 'edit', self.channel.pk)), 'A value is fresh for 60 seconds only')
        response = self.client.post(url('channel', 'edit', self.channel.pk),
                                    self.posted('channel', self.channel, fresh_heartbeats=3), follow=True)
        self.assertNotContains(response, 'seconds only')
