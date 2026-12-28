"""Two people, or one person whose network was cut, on the same stock record (docs of the field: a save sent twice, two
people correcting one record): one wins and the other is told who, when and why, never "This page does not exist" and
never a second record unsaid."""
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.urls import reverse

from core.models import AuditLog

from ..models import StockOperation
from ..stock import services
from .helpers import role
from .test_stock import STOCK_KEEPER
from .test_stock_typed_wrong import MODAL, TypedWrongCase


class AtOnceCase(TypedWrongCase):
    def setUp(self):
        super().setUp()
        self.other = get_user_model().objects.create_user('kari', 'kari@example.com', 'x')
        self.other.groups.add(role('Stock keeper 2', *STOCK_KEEPER))

    def said(self, answer):
        return [str(message) for message in get_messages(answer.wsgi_request)]


class VoidedAlreadyTests(AtOnceCase):
    """STK-V1: the second of two voids of one operation got "This page does not exist"."""

    def setUp(self):
        super().setUp()
        self.dead = self.mortality(self.batch, 10)
        self.url = f"{reverse('farm:stock_void', args=[self.dead.pk])}?unit={self.t1.pk}"
        self.back = f"{reverse('farm:production_units')}?unit={self.t1.pk}"

    def assertSays(self, answer, name, reason):
        self.assertEqual((answer.status_code, answer['X-Modal-Redirect']), (204, self.back))
        said = self.said(answer)[-1]
        self.assertTrue(said.startswith(f'Mortality of {services.shown_date(self.dead.date)} was voided already by {name}, '),
                        said)
        self.assertTrue(said.endswith(f': “{reason}”. Nothing more was changed.'), said)

    def test_the_second_person_is_told_who_voided_it_when_and_why(self):
        services.void(self.other, self.dead, 'the wrong unit')
        self.assertSays(self.client.get(self.url, headers=MODAL), 'kari', 'the wrong unit')
        self.assertSays(self.client.post(self.url, {'reason': 'typed twice'}, headers=MODAL), 'kari', 'the wrong unit')
        self.assertEqual(StockOperation.all_objects.get(pk=self.dead.pk).void_reason, 'the wrong unit')
        self.assertEqual(AuditLog.objects.filter(action='void', entity_type='stock operation').count(), 1)

    def test_a_void_sent_again_after_its_answer_was_lost_says_it_is_done(self):
        self.client.post(self.url, {'reason': 'typed twice'}, headers=MODAL)
        self.assertSays(self.client.post(self.url, {'reason': 'typed twice'}, headers=MODAL), 'ali', 'typed twice')

    def test_the_loser_of_two_at_the_same_moment_is_told_the_same(self):
        """Both dialogs were open and both were sent: the second finds the operation live and its lock held."""
        real = services.void

        def after_the_other(user, operation, reason, **answers):
            real(self.other, operation, 'the wrong unit')
            return real(user, operation, reason, **answers)
        with mock.patch.object(services, 'void', after_the_other):
            answer = self.client.post(self.url, {'reason': 'typed twice'}, headers=MODAL)
        self.assertSays(answer, 'kari', 'the wrong unit')
        self.assertEqual(AuditLog.objects.filter(action='void', entity_type='stock operation').count(), 1)

    def test_only_a_person_who_may_void_is_told(self):
        services.void(self.other, self.dead, 'the wrong unit')
        self.user.groups.set([role('Reader', 'view_stockoperation')])
        self.assertEqual(self.client.get(self.url, headers=MODAL).status_code, 403)
