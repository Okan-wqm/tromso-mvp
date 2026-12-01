"""A leave request's Approve and Reject in the new look (core/dialogs.py, hr/dialogs.py), under Production › Team (the
test admin's scope sees the test world's pending request there; under HR the same view is served): opened as a page and drawn by the record-form island from the same view and address as the classic dialog, on THE
test world (world(), clock at MOMENT): each says everything its classic dialog says in three languages (core.pagesays):
the request, the person's planned shifts in it, the note and its help; Cancel leads back to the list of the mount it was
opened under; the note posted through the new page is the decision's."""
from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from core.test_world import MOMENT, world
from core.testing import DialogPages, FrozenClock

from ..models import LeaveRequest
from ..models.leave import LeaveStatus


@override_settings(ALLOWED_HOSTS=['localhost', 'testserver'])
class LeaveDialogsNextTests(DialogPages, FrozenClock, TestCase):
    NOW = MOMENT

    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser('test.admin', 'test.admin@example.com', 'x')
        world(cls.admin, Client())

    def setUp(self):
        self.signed_in = self.admin
        self.client.force_login(self.admin)
        self.pending = LeaveRequest.objects.get(status=LeaveStatus.PENDING)

    def test_approve_and_reject_say_everything_the_classic_dialogs_say(self):
        approve = self.assert_dialog_says_all('leave-approve', reverse('hr:production_leaverequest_approve',
                                                                       args=[self.pending.pk]))
        self.assertEqual((approve['submit'], approve['cancel']['href']),
                         ('Approve', reverse('hr:production_leaverequest_list')))
        reject = self.assert_dialog_says_all('leave-reject', reverse('hr:production_leaverequest_reject',
                                                                     args=[self.pending.pk]))
        note = next(field for tab in reject['form']['tabs'] for fieldset in tab['fieldsets']
                    for field in fieldset['fields'] if field['name'] == 'note')
        self.assertEqual(note['widget']['attrs'].get('maxlength'), '500')

    def test_a_refused_decision_through_the_new_page_says_why_and_changes_nothing(self):
        url = reverse('hr:production_leaverequest_approve', args=[self.pending.pk])
        answer = self.client.post(f'{url}?ui=next', {'note': 'x' * 501}, follow=True)
        self.assertContains(answer, 'The note is too long.')
        self.assertEqual(LeaveRequest.objects.get(pk=self.pending.pk).status, LeaveStatus.PENDING)

    def test_a_rejection_through_the_new_page_keeps_its_note(self):
        url = reverse('hr:production_leaverequest_reject', args=[self.pending.pk])
        answer = self.client.post(f'{url}?ui=next', {'note': 'Test: the week is full'})
        self.assertEqual(answer.status_code, 302)
        decided = LeaveRequest.objects.get(pk=self.pending.pk)
        self.assertEqual((decided.status, decided.decision_note), (LeaveStatus.REJECTED, 'Test: the week is full'))
