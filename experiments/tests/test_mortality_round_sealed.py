"""The mortality round (farm/stock/mortality_round.py) and a confidential trial: its tanks are no rows for who may not read their
fish, nothing on the page says that a row is missing, and a row sent for one of them is answered as a row of a tank that does
not exist, with nothing written. A tank that left the trial yesterday is a row again, without the trial's deaths."""
import uuid
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import translation

from core import sealing
from farm.forms.stock import MortalityRowForm
from farm.models import StockMovement
from farm.stock import services as stock

from ..models import Experiment, Member
from . import world
from .test_batch_survival_sealed import build_past_cell


class MortalityRoundSealedTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        build_past_cell(cls)
        every = world.area_perms(actions=('view', 'add', 'change', 'delete'), exclude_apps=('reports',))
        cls.worker = world.person('worker', *every)                                     # outside X
        cls.member = world.person('member', *every, *world.EXPERIMENT_RIGHTS)
        Member.objects.create(experiment=cls.experiment, user=cls.member)

    def setUp(self):
        self.url = f"{reverse('farm:mortality_round')}?site={self.site.pk}"

    def as_(self, user):
        client = Client()
        client.force_login(user)
        return client

    def rows(self, page):
        return [(row.unit.code, row.batch.code) for row in page.context['rows']]

    def sent(self, *rows, day=None):
        day = (day or self.today).isoformat()
        data = {'token': str(uuid.uuid4()), 'opened_on': self.today.isoformat(), 'date': day}
        for unit_id, batch_id, count in rows:
            prefix = MortalityRowForm.prefix_of(unit_id, batch_id)
            data |= {f'{prefix}-count': count, f'{prefix}-cause': 'unknown', f'{prefix}-notes': '', f'{prefix}-shown_mark': ''}
        return data

    def deaths(self):
        with sealing.system('the test counts the deaths as stored'):
            return StockMovement.objects.filter(kind='mortality').count()

    def test_the_trials_tanks_are_no_rows_and_nothing_says_so(self):
        """X's two tanks in work are left out; its team has them. The worker's page names nothing of X, in both looks."""
        open_rows = [('T-01', self.open_batch.code), ('XQZ-3', self.open_batch.code)]          # the third left X yesterday
        team = self.rows(self.as_(self.member).get(self.url))
        self.assertEqual(sorted(team), sorted([*open_rows, ('XQZ-1', self.sealed_batch.code), ('XQZ-2', self.second_batch.code)]))
        for look in ('classic', 'next'):
            with self.subTest(look=look), translation.override('en'):
                page = self.as_(self.worker).get(f'{self.url}&ui={look}')
                self.assertEqual(self.rows(page), open_rows)
                text = world.page_text(page)
                for said in ('XQZ-1', 'XQZ-2', self.sealed_batch.code, self.second_batch.code, str(self.sealed_tanks[0].pk),
                             'confidential', 'not shared'):
                    self.assertNotIn(said, text.replace('XQZ loop', ''))

    def test_the_trials_care_instructions_stand_in_its_rows(self):
        """What everyone who works its tanks must read, said where a whole hall is worked from: to who may read it."""
        Experiment.objects.filter(pk=self.experiment.pk).update(care_instructions='Dead fish to the lab; gloves')
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                self.assertContains(self.as_(self.member).get(f'{self.url}&ui={look}'), 'Dead fish to the lab; gloves')
                self.assertNotContains(self.as_(self.worker).get(f'{self.url}&ui={look}'), 'Dead fish to the lab; gloves')

    def test_a_row_sent_for_a_sealed_tank_is_answered_as_one_that_does_not_exist(self):
        client, before = self.as_(self.worker), self.deaths()
        answers = []
        for unit_id, batch_id in ((self.sealed_tanks[0].pk, self.sealed_batch.pk), (uuid.uuid4(), uuid.uuid4())):
            answer = client.post(self.url, self.sent((unit_id, batch_id, '2'), (self.open_tank.pk, self.open_batch.pk, '1')))
            answers.append((answer.status_code, self.rows(answer), answer.context['header'].non_field_errors()))
        self.assertEqual(answers[0], answers[1])
        self.assertEqual((answers[0][0], self.deaths()), (422, before))

    def test_the_service_refuses_it_before_anything_else(self):
        """Whatever a page offers: the round asks the guard of every stock write first, with a day no one may record on."""
        with world.as_person(self.worker), self.assertRaises(ValidationError) as caught:
            stock.record_mortality_round(self.worker, day=self.today + timedelta(days=9), rows=[
                stock.DeadRow(self.open_tank, self.open_batch, 1, 'unknown'),
                stock.DeadRow(self.sealed_tanks[0], self.sealed_batch, 1, 'unknown')])
        self.assertEqual(caught.exception.messages, [str(stock.GUARD)])

    def test_the_deaths_inside_the_past_cell_are_not_in_the_row(self):
        """Yesterday 5 of the third tank's fish died, inside X. Its team reads them in the row; the worker gets no row line, and a
        record dated that day is refused as the dialog refuses it, with nothing of the day."""
        yesterday = self.today - timedelta(days=1)
        drawn = {**self.sent(day=yesterday), '_draft': 'date'}
        recorded = lambda page: {row.unit.code: len(row.recorded) for row in page.context['rows']}
        self.assertEqual(recorded(self.as_(self.member).post(self.url, drawn))['XQZ-3'], 1)
        page = self.as_(self.worker).post(self.url, drawn)
        self.assertEqual(recorded(page), {'T-01': 0, 'XQZ-3': 0})
        before = self.deaths()
        answer = self.as_(self.worker).post(self.url, self.sent((self.tank.pk, self.open_batch.pk, '1'), day=yesterday))
        self.assertEqual((answer.status_code, self.deaths()), (422, before))
        self.assertEqual(answer.context['header'].non_field_errors(), [str(stock.GUARD)])
        self.assertEqual(recorded(answer), {'T-01': 0, 'XQZ-3': 0})
