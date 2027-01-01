"""The feeding round (farm/feeding/feeding_round.py) and a confidential trial: its tanks are no rows for who may not read their
fish, nothing on the page says that a row is missing, and a row sent for one of them is answered as a row of a tank that does not
exist, with nothing written. A tank that left the trial yesterday is a row again, without what the trial fed it."""
import uuid
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.core.exceptions import ValidationError
from django.db import connection
from django.test import Client, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import translation

from core import sealing
from core.crud import DRAFT
from farm.feeding import services
from farm.forms.feeding import FeedingRowForm
from farm.models import FeedingRecord
from farm.models.feeding import FeedTarget
from farm.stock.services import GUARD
from farm.tests.helpers import stock_fish
from farm.tests.test_stock import make_unit

from ..models import Experiment, Member
from . import world
from .test_batch_survival_sealed import build_past_cell

PRODUCTION = FeedTarget.PRODUCTION


class FeedingRoundSealedTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        build_past_cell(cls)
        services.record_feeding(cls.boss, unit=cls.tank, day=cls.today - timedelta(days=1), feed=cls.feed,
                                amount_kg=Decimal('0.123'), notes='XQZ diet')                       # yesterday, inside X
        every = world.area_perms(actions=('view', 'add', 'change', 'delete'), exclude_apps=('reports',))
        cls.worker = world.person('worker', *every)                                     # outside X
        cls.member = world.person('member', *every, *world.EXPERIMENT_RIGHTS)
        Member.objects.create(experiment=cls.experiment, user=cls.member)

    def setUp(self):
        self.url = f"{reverse('farm:feeding_round')}?site={self.site.pk}"

    def as_(self, user):
        client = Client()
        client.force_login(user)
        return client

    def rows(self, page):
        return [row.unit.code for row in page.context['rows']]

    def sent(self, *rows, day=None):
        data = {'token': str(uuid.uuid4()), 'opened_on': self.today.isoformat(), 'date': (day or self.today).isoformat()}
        for unit_id, kilos in rows:
            prefix = FeedingRowForm.prefix_of(unit_id, PRODUCTION)
            data |= {f'{prefix}-amount_kg': kilos, f'{prefix}-feed': str(self.feed.pk), f'{prefix}-notes': '', f'{prefix}-shown_mark': ''}
        return data

    def fed(self):
        with sealing.system('the test counts the feedings as stored'):
            return FeedingRecord.objects.count()

    def test_the_trials_tanks_are_no_rows_and_nothing_says_so(self):
        """X's two tanks in work are left out; its team has them. The worker's page names nothing of X, in both looks."""
        self.assertEqual(sorted(self.rows(self.as_(self.member).get(self.url))), ['T-01', 'XQZ-1', 'XQZ-2', 'XQZ-3'])
        for look in ('classic', 'next'):
            with self.subTest(look=look), translation.override('en'):
                page = self.as_(self.worker).get(f'{self.url}&ui={look}')
                self.assertEqual(self.rows(page), ['T-01', 'XQZ-3'])                            # the third left X yesterday
                # the tank that left X yesterday was fed inside it: its people are told that, without the day, feed or kilos
                text = world.page_text(page)
                self.assertEqual(text.count('last fed in confidential work'), 1)
                text = text.replace('last fed in confidential work', '')
                for said in ('XQZ-1', 'XQZ-2', self.sealed_batch.code, self.second_batch.code, str(self.sealed_tanks[0].pk),
                             'confidential', 'not shared', '0.123', 'XQZ diet'):
                    self.assertNotIn(said, text.replace('XQZ loop', ''))

    def test_the_trials_care_instructions_stand_in_its_rows(self):
        """What everyone who works its tanks must read, said where a whole hall is worked from: to who may read it."""
        Experiment.objects.filter(pk=self.experiment.pk).update(care_instructions='Diet B only; gloves')
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                self.assertContains(self.as_(self.member).get(f'{self.url}&ui={look}'), 'Diet B only; gloves')
                self.assertNotContains(self.as_(self.worker).get(f'{self.url}&ui={look}'), 'Diet B only; gloves')

    def test_a_row_sent_for_a_sealed_tank_is_answered_as_one_that_does_not_exist(self):
        client, before = self.as_(self.worker), self.fed()
        answers = []
        for unit_id in (self.sealed_tanks[0].pk, uuid.uuid4()):
            answer = client.post(self.url, self.sent((unit_id, '0.2'), (self.open_tank.pk, '0.1')))
            answers.append((answer.status_code, self.rows(answer), answer.context['header'].non_field_errors()))
        self.assertEqual(answers[0], answers[1])
        self.assertEqual((answers[0][0], self.fed()), (422, before))

    def test_the_service_refuses_it_before_anything_else(self):
        """Whatever a page offers: the round asks the guard of every feeding first, with a day no one may record on."""
        with world.as_person(self.worker), self.assertRaises(ValidationError) as caught:
            services.record_feeding_round(self.worker, day=self.today + timedelta(days=9), rows=[
                services.FedRow(unit, PRODUCTION, self.feed, Decimal('0.1')) for unit in (self.open_tank, self.sealed_tanks[0])])
        self.assertEqual(caught.exception.messages, [str(GUARD)])

    def test_what_the_trial_fed_inside_the_past_cell_is_not_in_the_row(self):
        """Its team reads it in the row, as everyone reads what T-01 was fed; the worker's row has nothing of that day, and a record dated that day is refused as the
        dialog refuses it."""
        yesterday = self.today - timedelta(days=1)
        drawn = {**self.sent(day=yesterday), '_draft': 'date'}
        said = lambda page: {row.unit.code: (len(row.recorded), bool(row.ration)) for row in page.context['rows']}
        self.assertEqual(said(self.as_(self.member).post(self.url, drawn))['XQZ-3'], (1, True))
        page = self.as_(self.worker).post(self.url, drawn)
        self.assertEqual(said(page), {'T-01': (1, True), 'XQZ-3': (0, False)})
        before = self.fed()
        answer = self.as_(self.worker).post(self.url, self.sent((self.tank.pk, '0.1'), day=yesterday))
        self.assertEqual((answer.status_code, self.fed()), (422, before))
        self.assertEqual(answer.context['header'].non_field_errors(), [str(GUARD)])
        self.assertEqual(said(answer), {'T-01': (1, True), 'XQZ-3': (0, False)})

    def test_the_guard_of_confidential_work_is_asked_once_for_the_round(self):
        """First of its units and its day, last of the rows written; not once a row (services.Held): a row costs who is outside a
        trial no statement more than who may read it."""
        tanks = [make_unit(f'T-5{number}', self.hall) for number in range(6)]
        for tank in tanks:
            stock_fish(self.boss, tank, 1000, '50', days_ago=5, species=self.salmon)
        rows = [services.FedRow(tank, PRODUCTION, self.feed, Decimal('0.1')) for tank in tanks]
        cost = {}
        for user in (self.worker, self.member):
            for some in (rows[:2], rows[2:]):
                with world.as_person(user), CaptureQueriesContext(connection) as queries, mock.patch(
                        'farm.feeding.services.refuse_withheld', wraps=services.refuse_withheld) as guard:
                    written = services.record_feeding_round(user, day=self.today, rows=some)
                cost[user.username, len(some)] = len(queries)
                self.assertEqual([call.kwargs or call.args[2] for call in guard.call_args_list], [
                    {'dated': (FeedingRecord, self.today)}, [(FeedingRecord, [record.pk for record in written])]])
        row = {user: (cost[user, 4] - cost[user, 2]) / 2 for user in ('worker', 'member')}
        self.assertEqual(row['worker'], row['member'], cost)

    def test_the_dialog_neither_shows_nor_asks_about_what_the_trial_fed(self):
        """Record feeding in the tank that left the trial yesterday: its team is shown yesterday's 0.123 kg, the worker nothing, and
        their feeding of that day is refused as before, without a word of it."""
        url, yesterday = reverse('farm:feeding_record', args=[self.tank.pk]), (self.today - timedelta(days=1)).isoformat()
        typed = {'token': str(uuid.uuid4()), 'opened_on': self.today.isoformat(), 'date': yesterday, 'amount_kg': '0.1',
                 'feed': str(self.feed.pk), 'shown_mark': yesterday}
        self.assertContains(self.as_(self.member).post(url, {**typed, DRAFT: 'date'}), '0.123 kg')
        for data, status in (({**typed, DRAFT: 'date'}, 200), (typed, 422)):
            with self.subTest(status=status):
                page = self.as_(self.worker).post(url, data)
                self.assertEqual(page.status_code, status)
                for said in ('0.123', 'Recorded already', 'no longer what this page showed'):
                    self.assertNotContains(page, said, status_code=status)
        self.assertContains(self.as_(self.member).post(url, typed), 'Recorded now: 0.123 kg', status_code=422)
