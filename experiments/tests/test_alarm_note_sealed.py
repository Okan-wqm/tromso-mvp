"""A note on the acknowledgement of a hidden trial's alarm (alarms.AcknowledgementNote) is sealed with the alarm: its words,
the correction and the reason reach nobody outside the trial, on no page, and the activity log's entry of it neither."""
from django.test import TestCase
from django.urls import reverse

from alarms import services
from alarms.models import AcknowledgementNote
from core import sealing

from . import world


class NoteSealedTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls)
        ack = services.acknowledge(cls.alarm, cls.lead, note='XQZ dosing stopped')
        services.write_note(ack, cls.lead, 'XQZ dosing halved', 'XQZ it was not stopped')

    def said(self, user, name, *args, **query):
        self.client.force_login(user)
        return self.client.get(reverse(name, args=args), query)

    def test_the_words_reach_who_sees_the_trial_and_nobody_else(self):
        for look in ('classic', 'next'):
            page = self.said(self.lead, 'alarms:alarm_detail', self.alarm.pk, ui=look)
            for words in ('XQZ dosing stopped', 'XQZ dosing halved', 'XQZ it was not stopped'):
                self.assertContains(page, words)
            self.assertEqual(self.said(self.researcher, 'alarms:alarm_detail', self.alarm.pk, ui=look).status_code, 404)
            for name in ('alarms:alarm_list', 'core:activity_log'):
                self.assertNotIn('XQZ', world.page_text(self.said(self.researcher, name, ui=look, state='all')))
        posted = self.client.post(reverse('alarms:alarm_note', args=[self.alarm.pk]), {'note': 'x'})
        self.assertEqual(posted.status_code, 404)
        for user, seen in ((self.researcher, 0), (self.lead, 2)):
            with sealing.as_viewer(user):
                self.assertEqual(AcknowledgementNote.objects.count(), seen)

    def test_the_log_says_nothing_of_it_to_an_outsider(self):
        entry = 'alarm acknowledgement'
        self.assertNotContains(self.said(self.researcher, 'core:activity_log'), entry)
        self.assertContains(self.said(self.boss, 'core:activity_log'), entry)
        self.assertNotContains(self.said(self.boss, 'core:activity_log'), 'dosing')
