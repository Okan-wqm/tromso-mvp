"""The withdrawal sign of a site (LAW-12) and a confidential trial there. The site list told everybody that the sign must stand for
"fish here … some of them in confidential work": that a hidden trial on the site gives medicine. A hidden trial makes no difference
to what an outsider reads, so the sign is said to whoever may read the withdrawal. Nobody else at the site is then told by the
program that it must stand: the trial's team is told that it is theirs to put up, on Sites, as the treatment is recorded and on the
trial's own page; unless the sign stands as long for fish everybody may read."""
import re
from datetime import timedelta

from django.test import Client, TestCase
from django.urls import reverse

from core import sealing
from farm import withdrawal_gate
from farm.health import sign
from farm.models import Medicine, MedicineWithdrawal, Treatment
from farm.stock.dates import shown_date
from farm.tests.test_withdrawal_gate_coverage import edit_data

from ..models import Member
from . import world
from .test_batch_survival_sealed import page

STANDS = 'It must stand beside the site number'
THEIRS = 'Fish held here are in confidential work: its team puts the sign up'


class SealedSignTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls, mixed=False)                    # X's course: Salmosan vet. until yesterday, its end unknown
        rights = world.area_perms(actions=('view', 'add', 'change', 'delete'), exclude_apps=('reports',))
        cls.outsider = world.person('outsider', *rights)
        cls.member = world.person('member', *rights, *world.EXPERIMENT_RIGHTS)
        cls.overseer = world.person('overseer', *rights, 'experiments.oversee_experiment')
        Member.objects.create(experiment=cls.experiment, user=cls.member)

    def sign(self, user):
        with sealing.as_viewer(user):
            return sign.of_sites([self.site]).get(self.site.pk)

    @withdrawal_gate.opened('test fixture: withdrawal rows and a course written straight in the database')
    def held(self, unit, days, days_ago=0, course=None):
        """`unit` bathed `days_ago` with a medicine held for `days` (None: until nobody knows); `course`: that one, made so."""
        medicine = Medicine.objects.create(name=f'Bath {days}', kind='lice', administration='bath', active_substance='azamethiphos',
                                           lice_report_code='AZAMETHIPHOS')
        if days is not None:
            MedicineWithdrawal.objects.create(medicine=medicine, days=days)
        day = self.today - timedelta(days=days_ago)
        if course is not None:
            Treatment.objects.filter(pk=course.pk).update(medicine=medicine, start_date=day, end_date=day)
        else:
            given = Treatment.objects.create(method='bath', medicine=medicine, reason='sea_lice', start_date=day, end_date=day)
            given.units.set([unit])

    def trial_page(self, user, look):
        """The trial's page as `user` reads it, its spaces as one."""
        client = Client()
        client.force_login(user)
        answer = client.get(reverse('experiments:experiment_detail', args=[self.experiment.pk]), {'ui': look})
        self.assertEqual(answer.status_code, 200)
        return re.sub(r'\s+', ' ', answer.content.decode())

    def test_an_outsider_is_told_nothing_and_whoever_reads_the_withdrawal_that_it_is_the_teams(self):
        self.assertIsNone(self.sign(self.outsider))
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                self.assertNotIn('beside the site number', page(self, self.outsider, 'farm:site_list', look))
                for reader in (self.member, self.overseer):
                    told = page(self, reader, 'farm:site_list', look)
                    self.assertIn(STANDS, told)
                    self.assertIn(THEIRS, told)
                self.assertIn(THEIRS, self.trial_page(self.member, look))
        self.assertEqual(self.sign(self.member).units, (self.sealed_tanks[0].code,))

    def test_nothing_changes_for_anybody_where_it_stands_as_long_for_fish_everybody_may_read(self):
        self.held(self.open_tank, None)
        self.assertEqual(self.sign(self.outsider).units, (self.open_tank.code,))
        for user in (self.outsider, self.member, self.overseer):
            with self.subTest(user=user.get_username()):
                self.assertIn(STANDS, self.sign(user).said())
                self.assertNotIn(THEIRS, self.sign(user).said())
        self.assertNotIn('beside the site number', self.trial_page(self.member, 'classic'))

    def test_a_trial_held_longer_than_the_farm_keeps_it_standing(self):
        self.held(self.open_tank, 2)
        outside, member = self.sign(self.outsider), self.sign(self.member)
        self.assertEqual((outside.until, outside.units), (self.today + timedelta(days=3), (self.open_tank.code,)))
        self.assertNotIn(THEIRS, outside.said())
        self.assertIsNone(member.until)
        self.assertIn(THEIRS, member.said())
        self.assertIn(THEIRS, self.trial_page(self.member, 'classic'))

    def test_it_can_come_down_is_said_to_its_readers_alone_and_never_of_fish_not_shown(self):
        self.held(None, 1, days_ago=3, course=self.treatment)
        self.assertIsNone(self.sign(self.outsider))
        free = shown_date(self.today - timedelta(days=1))
        said = f'No fish shown to you here is in a withdrawal since {free}: the sign can come down'
        self.assertIn(said, self.sign(self.member).said())
        for look in ('classic', 'next'):
            self.assertIn(said, self.trial_page(self.member, look))

    def test_the_team_is_told_as_it_records_the_treatment(self):
        client, tank = Client(), self.sealed_tanks[1]
        client.force_login(self.member)
        address = f"{reverse('farm:treatment_record')}?unit={tank.pk}"
        data = edit_data(client.get(address).context['form'], units=[str(tank.pk)], medicine=str(self.medicine.pk), method='bath',
                         reason='sea_lice', start_date=self.today.isoformat(), end_date=self.today.isoformat())
        refused = client.post(address, data)                                        # the paperwork left unsaid: ticked
        form = refused.context['form']
        data['handling_ack'] = form.handling.fingerprint
        saved = client.post(address, data, follow=True)
        [told] = [str(each) for each in saved.context['messages'] if 'Withdrawal sign at Bergen' in str(each)]
        self.assertIn(THEIRS, told)
