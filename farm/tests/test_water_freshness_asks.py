"""Raising a water parameter's freshness hours is asked with one box and logged as critical, never refused (9-G3, 4-G8): one
edit used to keep the last oxygen of a hall whose rounds stopped "fresh" for weeks, logged as normal."""
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from core.models import AuditLog
from farm.models import WaterFreshness

ACK = 'longer_fresh_ack'


class LongerHoursTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_superuser('su', 'su@example.com', 'x'))
        self.row = WaterFreshness.objects.get(parameter='oxygen_mg_l')

    def edit(self, hours, **more):
        self.row.refresh_from_db()
        return self.client.post(reverse('farm:waterfreshness_edit', args=[self.row.pk]),
                                {'version': self.row.version, 'fresh_hours': hours, **more})

    def after(self):
        self.row.refresh_from_db()
        return self.row.fresh_hours, list(AuditLog.objects.filter(entity_id=str(self.row.pk)).order_by('created_at')
                                          .values_list('severity', flat=True))

    def test_longer_is_asked_then_stored_and_critical(self):
        response = self.edit(2400)                                                  # typed for 24
        self.assertEqual(response.status_code, 200)
        self.assertIn('fresh for 100 d (until now 1 d)', response.context['form'].errors[ACK][0])
        self.assertContains(response, f'name="{ACK}"')
        self.assertEqual(self.after(), (24, []))
        self.assertEqual(self.edit(2400, **{ACK: 'on'}).status_code, 302)
        self.assertEqual(self.after(), (2400, ['critical']))

    def test_shorter_is_free(self):
        self.assertEqual(self.edit(12).status_code, 302)
        self.assertEqual(self.after(), (12, ['normal']))

    def test_the_tick_does_not_open_what_the_rows_own_limit_refuses(self):
        response = self.edit(9000, **{ACK: 'on'})
        self.assertIn('From 1 hour to a year (8760 hours).', response.context['form'].non_field_errors())
        self.assertEqual(self.after(), (24, []))
