"""The raw data of an experiment as one CSV for its team (owner 2026-11-24, experiments/rawdata.py): every value recorded
on its tanks on their days, dates dd.mm.yyyy, voided records out; whoever reads its data downloads it, each download in
the read log; a grantee of another part is refused (logged), and for an outsider the address answers as an unknown one."""
import csv
import io
import uuid
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from core import sealing
from core.models import AccessEvent
from farm import withdrawal_gate
from farm.feeding import read as feeding_read, services as feeding_services
from farm.handling import check
from farm.models import Feed, FeedingRecord, SamplingPoint, Tank, WaterMeasurement
from farm.models.handling import KIND_OF_OPERATION
from farm.models.stock import OperationKind
from farm.stock import services as stock_services

from farm.tests.helpers import always_in

from .. import rawdata, read
from ..models import ExperimentShare, ReplicateUnit
from . import world
from .test_overview import RanTrialCase, design_replicate


def address(experiment_id):
    return reverse('experiments:experiment_raw_data', args=[experiment_id])


class RawDataTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        world.build_sealed(cls)

    def download(self, user, experiment_id=None):
        client = Client()
        client.force_login(user)
        return client.get(address(experiment_id or self.experiment.pk))

    def table(self, response):
        text = response.getvalue().decode('utf-8-sig')
        return list(csv.reader(io.StringIO(text)))

    def test_the_team_downloads_every_value_of_its_tanks_with_dates_as_the_farm_writes_them(self):
        response = self.download(self.lead)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'text/csv; charset=utf-8')
        self.assertIn(f'{self.experiment.code}-raw-data-', response['Content-Disposition'])
        header, *rows = self.table(response)
        self.assertEqual(tuple(header), rawdata.HEADER)
        rows = [row[:9] for row in rows]                                          # the last is the date again (DailyRowsTests)
        yesterday = (self.today - timedelta(days=1)).strftime('%d.%m.%Y')
        tank = self.sealed_tanks[0].code
        self.assertIn([yesterday, '', 'XQZ group SQZ DQZ', 'R1', tank, 'feeding', 'GR-4', 'amount_kg', '1.500'], rows)
        self.assertIn([yesterday, '', 'XQZ group SQZ DQZ', 'R1', tank, 'lice', '', 'adult_females', '2'], rows)
        self.assertTrue(any(row[4] == tank and row[5] == 'water' and row[7] == 'ph' and row[8] == '7.30' for row in rows))
        self.assertTrue(any(row[4] == tank and row[5] == 'stock' and row[7] == 'count_delta' for row in rows))
        self.assertFalse([row for row in rows if row[4] not in {each.code for each in self.sealed_tanks}])

    def test_a_name_is_no_formula_in_it(self):
        """HRP-C5: the names of its groups, feeds and sampling points are typed by a person; a number keeps its sign."""
        Feed.objects.filter(code='GR-4').update(code='-GR-4')             # a feed's code may begin with a hyphen (chk_feeds_code)
        rows = self.table(self.download(self.lead))[1:]
        self.assertEqual({row[6] for row in rows if row[5] == 'feeding'}, {"'-GR-4"})
        self.assertFalse([row for row in rows if row[8].startswith("'")])

    @withdrawal_gate.opened('test: a feeding voided straight in the database')
    def test_a_voided_record_is_not_in_it(self):
        FeedingRecord.objects.filter(pk=self.feeding.pk).update(is_deleted=True, void_reason='Typed twice')
        rows = self.table(self.download(self.lead))[1:]
        self.assertFalse([row for row in rows if row[5] == 'feeding'])

    def test_a_loops_sample_is_a_tanks_while_the_tank_was_in_the_loop(self):
        """FAC-1: a tank taken out of its loop keeps the loop's water of before, and gets none of after."""
        def measured(moment, value):
            WaterMeasurement.objects.create(point=loop, measured_at=moment, source='manual', temperature_c=value,
                                            created_by=self.lead)
        moved = self.sealed_tanks[2]                    # booked by itself, so a loop outside the trial can hold it
        with sealing.system('test fixture'), withdrawal_gate.opened('test fixture'):
            loop, _made = SamplingPoint.objects.get_or_create(system=self.open_system, kind='middle',
                                                              defaults={'name': 'Loop'})
        always_in(self.open_system, moved)
        with sealing.system('test fixture'), withdrawal_gate.opened('test fixture'):
            measured(timezone.now() - timedelta(days=1), '11.3')
            Tank.objects.filter(pk=moved.pk).update(system=None)
            measured(timezone.now(), '12.7')
        rows = self.table(self.download(self.lead))[1:]
        found = {(row[4], row[8]) for row in rows if row[5] == 'water' and row[7] == 'temperature_c'}
        self.assertIn((moved.code, '11.3'), found)
        self.assertNotIn((moved.code, '12.7'), found)

    def test_every_download_is_in_the_read_log_the_teams_too(self):
        self.download(self.lead)
        event = AccessEvent.objects.get(entity_id=str(self.experiment.pk), kind=AccessEvent.Kind.EXPORT)
        self.assertEqual((event.user_id, event.part), (self.lead.pk, 'data'))

    def test_a_grantee_of_the_data_downloads_it_a_grantee_of_the_water_is_refused_and_logged(self):
        until = timezone.now() + timedelta(days=5)
        ExperimentShare.objects.create(experiment=self.experiment, user=self.researcher, part='water', reason='Audit',
                                       valid_until=until)
        self.assertEqual(self.download(self.researcher).status_code, 403)
        self.assertTrue(AccessEvent.objects.filter(user_id=self.researcher.pk, kind=AccessEvent.Kind.DENIED,
                                                   part='data').exists())
        ExperimentShare.objects.create(experiment=self.experiment, user=self.researcher, part='data', reason='Analysis',
                                       valid_until=until)
        self.assertEqual(self.download(self.researcher).status_code, 200)

    def test_for_an_outsider_the_address_answers_as_an_unknown_one(self):
        sealed, unknown = self.download(self.researcher), self.download(self.researcher, uuid.UUID(int=0xFEED))
        self.assertEqual((sealed.status_code, unknown.status_code), (404, 404))
        self.assertFalse(AccessEvent.objects.filter(user_id=self.researcher.pk).exists())

    def test_the_data_tab_offers_it(self):
        client = Client()
        client.force_login(self.lead)
        page = client.get(reverse('experiments:experiment_detail', args=[self.experiment.pk]) + '?tab=data')
        self.assertContains(page, address(self.experiment.pk))


class DailyRowsTests(RanTrialCase):
    """E4: the fish and their estimated biomass at the end of every day a tank was in the trial, and the date in the form a
    script sorts by."""

    def table(self):
        response = self.client.get(address(self.trial.pk))
        self.assertTrue(response.streaming)
        header, *rows = csv.reader(io.StringIO(response.getvalue().decode('utf-8-sig')))
        self.assertEqual((header[:9], header[9:]), (['date', 'time', 'group', 'replicate', 'tank', 'record', 'source',
                                                     'variable', 'value'], ['date_iso']))
        return rows

    def daily(self, tank, variable):
        """{day (as date_iso says it): (source, value)} of a tank's daily rows of one variable."""
        rows = [row for row in self.table() if row[4:6] == [tank.code, 'daily'] and row[7] == variable]
        found = {row[9]: (row[6], row[8]) for row in rows}
        self.assertEqual(len(found), len(rows))                                                 # one a day
        return found

    def test_the_source_tells_fish_taken_as_samples_from_the_other_culls(self):
        """Both were `cull cull`, so an analysis of the file counted the fish taken as samples as lost."""
        for reason, count in (('sampling', 7), ('sick', 3)):
            stock_services.record_cull(self.user, unit=self.tanks[0], batch=self.batches[0], day=self.day(3), count=count,
                                       reason=reason)
        code = self.batches[0].code
        found = {(row[6], row[8]) for row in self.table() if row[5] == 'stock' and row[7] == 'count_delta'}
        self.assertLessEqual({(f'cull sampling {code}', '-7'), (f'cull cull {code}', '-3'),
                              (f'mortality mortality {code}', '-20')}, found)

    def test_every_row_ends_with_its_date_as_a_script_sorts_it(self):
        rows = self.table()
        self.assertEqual({(row[0], row[9]) for row in rows},
                         {(f'{day:%d.%m.%Y}', day.isoformat()) for day in (self.day(ago) for ago in range(1, 21))})
        self.assertEqual([row[9] for row in rows], sorted(row[9] for row in rows))

    def test_a_tanks_fish_and_estimated_biomass_of_every_day_that_is_over(self):
        tank = self.tanks[0]
        fish, kilos = self.daily(tank, 'count'), self.daily(tank, 'biomass_kg_estimated')
        days = [self.day(ago).isoformat() for ago in range(20, 0, -1)]                          # today is not over
        self.assertEqual((list(fish), list(kilos)), (days, days))
        self.assertEqual((fish[self.day(6).isoformat()], fish[self.day(5).isoformat()]), (('', '1000'), ('', '980')))
        stocked, weighed = (f'estimated from the weight of {self.day(ago)}' for ago in (20, 6))
        self.assertEqual((kilos[self.day(20).isoformat()], kilos[self.day(6).isoformat()], kilos[self.day(5).isoformat()]),
                         ((stocked, '50.000'), (weighed, '70.000'), (weighed, '68.600')))
        # between them the drawer's own estimate, grown by the feed
        day = self.day(7)
        shown = feeding_read.project([tank.pk], [(tank.pk, day)]).days[(tank.pk, day)].shares[0].biomass_kg
        self.assertGreater(shown, 60)
        self.assertEqual(kilos[day.isoformat()], (stocked, f'{shown:.3f}'))

    def test_the_days_are_the_same_however_many_tanks_are_read_at_once(self):
        """The feeding is read a few tanks at a time (memory), each with what its fish ate before they came: fish moved from
        one of the trial's tanks to another keep their estimate."""
        source, destination, day = self.tanks[2], self.tanks[3], self.day(8)
        seen = check.assess(KIND_OF_OPERATION[OperationKind.TRANSFER], source, day, self.batches[2],
                            with_earliest=False).fingerprint
        stock_services.record_transfer(self.user, source=source, batch=self.batches[2], day=day, legs=[(destination, 400)],
                                       reason='split', handling_ack=seen)
        with patch.object(read, 'TANKS_AT_ONCE', 100):
            whole = read.daily(self.trial)
        moved = {(row.cell.unit.pk, row.day): row for row in whole}
        self.assertEqual([moved[tank.pk, day].fish for tank in (source, destination)], [600, 1400])
        self.assertGreater(moved[destination.pk, day].biomass_kg, 70)            # 1,400 of 50 g, and what they grew
        with patch.object(read, 'TANKS_AT_ONCE', 1), \
                patch.object(read.feeding_read, 'project', wraps=feeding_read.project) as walk:
            self.assertEqual(read.daily(self.trial), whole)
        self.assertEqual([len(call.args[0]) for call in walk.call_args_list], [1] * len({row.cell.unit.pk for row in whole}))

    def test_a_day_without_an_estimate_says_so_and_an_empty_tank_has_no_fish(self):
        replicate, fed, empty = design_replicate(self.trial, 'Control', 1), self.tanks[4], self.tanks[5]
        for tank in (fed, empty):                                       # past the services: no diet is assigned to them
            ReplicateUnit.objects.create(replicate=replicate, unit=tank, from_on=self.day(4), until_on=self.end)
        self.stock(fed, count=800, weight='60', days_ago=4)
        feeding_services.record_feeding(self.user, unit=fed, day=self.day(2), feed=self.feed, amount_kg=Decimal(3))
        since = f'the weight of {self.day(4)}'
        nothing = (f'no estimate: 1 feeding day without an expected FCR since {since}', '')
        self.assertEqual(list(self.daily(fed, 'biomass_kg_estimated').values()),
                         [(f'estimated from {since}', '48.000')] * 2 + [nothing] * 2)
        self.assertEqual(list(self.daily(fed, 'count').values()), [('', '800')] * 4)
        self.assertEqual(list(self.daily(empty, 'biomass_kg_estimated').values()), [('no fish', '0.000')] * 4)
        self.assertEqual(list(self.daily(empty, 'count').values()), [('', '0')] * 4)
