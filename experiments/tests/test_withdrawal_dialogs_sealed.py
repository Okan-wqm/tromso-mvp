"""The closed temperature days and the floors under a withdrawal are put right on their pages (1.1.2027: Water chemistry ›
Temperature days, Treatments). A confidential trial's own day and floor are no row, no choice and no button there to a person
outside it, its dialogs answer as a number nobody has, and nothing on either page counts them: the pages are the same with the
trial's day and floor and without. The withdrawal question of an open floor is asked about the trial's fish too, and names
neither their tank nor their trial."""
from datetime import timedelta

from django.db import transaction
from django.test import Client, TestCase
from django.urls import reverse

from core.testing import one_moment
from farm import withdrawal_gate as gate
from farm.health import services as health_services, withdrawal
from farm.models import ClosingCatchUp, MedicineWithdrawal, ProbeDay, ProbeDayClosing, Treatment, WithdrawalFloor
from farm.tests.helpers import point_of

from ..models import Member
from . import world
from .test_batch_survival_sealed import page

LISTS = (('farm:temperature_days', {}), ('farm:temperature_days', {'voided': '1'}), ('farm:treatments', {}),
         ('farm:treatments', {'show': 'floor'}))
DIALOGS = (('farm:temperature_day_again', 'sealed_day'), ('farm:floor_lift', 'sealed_floor'))


class TrialsDayAndFloorTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls)
        rights = world.area_perms(actions=('view', 'add', 'change', 'delete'), exclude_apps=('reports',))
        cls.outsider = world.person('outsider', *rights)
        cls.member = world.person('member', *rights, *world.EXPERIMENT_RIGHTS)
        Member.objects.create(experiment=cls.experiment, user=cls.member)
        day = cls.today - timedelta(days=3)              # before the open batch was parted: its fish in X's third tank too
        with gate.opened('test fixture: an open course with a floor, an open closed day and a catch-up under way'):
            MedicineWithdrawal.objects.create(medicine=cls.medicine, species=None, days=1, safety_margin_pct=0, note='')
            cls.course = Treatment.objects.create(method='bath', medicine=cls.medicine, reason='sea_lice', start_date=day, end_date=day)
            cls.course.units.set([cls.open_tank])
            [cls.floor] = health_services.set_floors([withdrawal.Moved(
                cls.course, cls.open_batch.pk, cls.today + timedelta(days=4), withdrawal.end_of(cls.course, cls.open_batch.pk))],
                'landing', 'A new rule.')
            cls.day = ProbeDay.objects.create(
                point=point_of(cls.open_tank), day=cls.today - timedelta(days=2), channel_no=1, mean_c='8.5', covered_seconds=86400,
                hours=24, readings=24, ranged=True, hours_needed=20, hold_seconds=3600, counts=True, how='closed')
            ProbeDayClosing.objects.create(timezone='Europe/Oslo', day=cls.today - timedelta(days=2), hours_needed=20,
                                           hold_seconds=3600, probe_days=1)
            ClosingCatchUp.objects.create(timezone='Europe/Oslo', through=cls.today - timedelta(days=1))

    def pages(self, user):
        return {(name, look, *query): page(self, user, name, look, **query) for name, query in LISTS for look in ('classic', 'next')}

    def sent(self, user, address, **data):
        client = Client()
        client.force_login(user)
        return client.post(address, {'reason': 'typed by mistake', **data})

    def test_an_outsiders_pages_are_the_same_with_them_and_without(self):
        with one_moment():
            without = self.pages(self.outsider)
            with transaction.atomic():
                world.build_sealed_withdrawal(self)
                with_them = self.pages(self.outsider)
                members = self.pages(self.member)
                transaction.set_rollback(True)
        self.assertEqual(with_them, without)
        for (name, *_rest), html in without.items():
            self.assertIn('T-01', html, name)                                    # the open day and the open floor are there
            self.assertNotIn(world.CANARY, html, name)
        for name, address in (('farm:temperature_days', reverse(DIALOGS[0][0], args=[987600005])),
                              ('farm:treatments', reverse(DIALOGS[1][0], args=[987600006]))):
            self.assertIn(address, members[(name, 'classic')])                   # X's member reads them

    def test_their_dialogs_answer_an_outsider_as_a_number_nobody_has(self):
        world.build_sealed_withdrawal(self)
        for name, row in DIALOGS:
            hidden, unknown = reverse(name, args=[getattr(self, row).pk]), reverse(name, args=[1987600099])
            for send in ('get', 'post'):
                with self.subTest(name=name, send=send):
                    client = Client()
                    client.force_login(self.outsider)
                    answers = [getattr(client, send)(address, {'reason': 'x'}) for address in (hidden, unknown)]
                    self.assertEqual([answer.status_code for answer in answers], [404, 404])
                    texts = [world.page_text(answer).replace(address, '') for answer, address in zip(answers, (hidden, unknown))]
                    self.assertEqual(texts[0], texts[1])
            client.force_login(self.member)
            self.assertEqual(client.get(hidden).status_code, 200)
        self.sealed_day.refresh_from_db()
        self.sealed_floor.refresh_from_db()
        self.assertEqual((self.sealed_day.voided_at, self.sealed_floor.lifted_at), (None, None))

    def test_the_question_of_an_open_floor_names_nothing_of_the_trial(self):
        address = reverse('farm:floor_lift', args=[self.floor.pk])
        asked = self.sent(self.outsider, address)
        self.assertEqual(asked.status_code, 422)
        self.assertTrue(asked.context['form'].withdrawal_change.warnings)
        html = world.page_text(asked)
        self.assertIn(self.open_batch.code, html)
        for hidden in (world.CANARY, *(tank.code for tank in self.sealed_tanks)):
            self.assertNotIn(hidden, html)
        self.assertIn('a restricted unit', html)                                 # the fish of the batch in X's tank are asked about
        self.assertTrue(WithdrawalFloor.objects.filter(pk=self.floor.pk, lifted_at=None).exists())
