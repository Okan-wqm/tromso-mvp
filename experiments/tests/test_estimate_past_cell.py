"""A tank's density is one figure whoever looks at it, also where a trial's cell hid some of its feed (REVIEW-1 of
core-fixes-5, H1, its second scenario). Batch E is stocked into T-05 twenty days ago and fed every day; T-05 was a cell
of trial X from 15 to 8 days ago, over since (the trial still runs). The feedings dated inside the cell are X's: hidden from whoever is not
in X's team. Today T-05 is open again, and E with it.

The estimate density and capacity read is computed as the system (farm.feeding.read.with_estimates; the coordinator's
call of 2026-12-12), so X's lead and a person outside X read the same figure for T-05. Before, each read it through
their own seal: the outsider's walk credited no growth for the cell's days, and two people saw two densities for one
visible tank. Nothing of the cell's feed is shown to the outsider: the figure only."""
import re
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from core.codes import next_code
from core.island_props import props_of
from farm import withdrawal_gate
from farm.models import (FeedingProtocol, FeedingRecord, ProtocolAssignment, ProtocolBand, ProtocolRate, Species,
                         WaterMeasurement)
from farm.tests.helpers import point_of, stock_fish
from farm.tests.test_stock import make_unit

from ..models import Experiment, ExperimentGroup, Factor, GroupLevel, Level, Member, Replicate, ReplicateUnit
from . import world

D = Decimal
CELL_FROM, CELL_UNTIL = 15, 8          # days ago


def build(cls, until=CELL_UNTIL):
    """T-05, batch E fed 0.4 kg every day for 19 days, and trial X's cell on T-05 from 15 to `until` (8) days ago;
    `cls.protocol` is E's table (FCR 1.00, 4 and 20 °C), `cls.experiment` X."""
    world.build_open(cls)
    cls.tank = make_unit('T-05', cls.hall)
    cls.batch = stock_fish(cls.boss, cls.tank, 1000, '50', days_ago=20, species=cls.salmon, name='E')
    cls.protocol = protocol = FeedingProtocol.objects.create(name='Grow-out', species=cls.salmon,
                                                             expected_fcr=D('1.00'), status='active')
    band = ProtocolBand.objects.create(protocol=protocol, min_weight_g=0, max_weight_g=None, feed=cls.feed,
                                       meals_per_day=4)
    for column, sfr in (('4', '1.00'), ('20', '2.00')):
        ProtocolRate.objects.create(band=band, temperature_c=D(column), sfr_pct=D(sfr))
    ProtocolAssignment.objects.create(protocol=protocol, batch=cls.batch, valid_from=cls.today - timedelta(days=20))
    began, ended = cls.today - timedelta(days=CELL_FROM), cls.today - timedelta(days=until)
    cls.experiment = experiment = Experiment.objects.create(
        code=next_code(Experiment, f'E-{cls.today.year}-'), name='Diet trial', site=cls.site, species=cls.salmon,
        duration_days=(ended - began).days, starts_on=began, hypothesis='More protein', primary_endpoint='bfcr')
    factor = Factor.objects.create(experiment=experiment, name='Protein', kind='other', unit='%')
    level = Level.objects.create(factor=factor, label='High')
    group = ExperimentGroup.objects.create(experiment=experiment, name='High protein')
    GroupLevel.objects.create(experiment=experiment, group=group, factor=factor, level=level)
    replicate = Replicate.objects.create(group=group, number=1)
    ReplicateUnit.objects.create(replicate=replicate, unit=cls.tank, from_on=began, until_on=ended)
    Experiment.objects.filter(pk=experiment.pk).update(status='running', allocation_method='manual',
                                                       allocation_note='by hand')     # its cell is over all the same
    Member.objects.create(experiment=experiment, user=cls.lead, role='lead')
    fed(cls, cls.tank)


def fed(cls, tank):
    """0.4 kg every day for 19 days, to yesterday."""
    with withdrawal_gate.opened('test fixture: feedings written straight in the database'):
        for days_ago in range(19, 0, -1):
            FeedingRecord.objects.create(unit=tank, date=cls.today - timedelta(days=days_ago), feed=cls.feed,
                                         amount_kg=D('0.4'), notes='fed')


class PastCellTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        build(cls)

    def row_of(self, user):
        client = Client()
        client.force_login(user)
        html = client.get(reverse('farm:production_units'), {'ui': 'next'}).content.decode()
        row = next(each for each in props_of(html, 'list-page')['table']['rows']
                   if each['cells']['unit']['text'] == 'T-05')
        [biomass] = [line.removeprefix('Biomass: ') for line in row['cells']['fish']['sub'] if line.startswith('Biomass: ')]
        return biomass, row['cells']['density']['text']

    def test_xs_lead_and_an_outsider_read_one_density(self):
        lead, outsider = self.row_of(self.lead), self.row_of(self.staff)
        self.assertEqual(outsider, lead)
        self.assertNotEqual(lead[0], '50 kg')               # the book: E grew from the feed, the cell's days included

    def test_xs_lead_and_an_outsider_read_one_ten_percent(self):
        """The 10 % acknowledgement reads the same estimate (REVIEW-1 of core-fixes-4, M4): the same biomass whoever
        records, so the gap between an outsider's and the system's reading never shows in its sentence."""
        from core import sealing
        from farm.feeding import read as feeding_read
        found = []
        for user in (self.lead, self.staff):
            with sealing.as_viewer(user):
                book = feeding_read.book_on(self.tank, self.today).production
                found.append(feeding_read.threshold_biomass_kg(self.tank, self.today, book))
        self.assertEqual(found[0], found[1])
        self.assertGreater(found[0], 50)


# What an estimate's sentences say of feeding days fed outside the table: with their count, and without it (REVIEW-2 M1).
COUNTED = re.compile(r'Fed outside the table on \d+ feeding days?: counted as growth at the table’s nearest temperature')
UNCOUNTED = 'Estimate partly at the feeding table’s nearest temperature'


class PastCellCountsTests(TestCase):
    """REVIEW-2 M1 (the coordinator's call: "no number", the 12-07 precedent): the estimate is computed as the system, so
    its counts of feeding days took in the days of a past cell; a person who may read the feeding but not the cell read
    the count, and beside it, on the meal board, the count of their own walk: the cell's days were the difference. Now
    the days are counted as the person: where a feeding on a counted day is hidden from them, every sentence of that
    estimate says it without the number (the units list and the drawer, the cards, the 10 % question, the capacity and
    size questions). The figures stay the system's. A tank with no history in the trial keeps its counts.

    T-05's water was measured at 2 °C fourteen days ago, inside the cell, below E's table (4 to 20 °C): E's feeding since
    is credited at the table's nearest column, and counted. T-06, never in a cell, is the same without the trial."""

    @classmethod
    def setUpTestData(cls):
        build(cls)
        cls.other = make_unit('T-06', cls.hall)
        cls.other_batch = stock_fish(cls.boss, cls.other, 1000, '50', days_ago=20, species=cls.salmon, name='F')
        ProtocolAssignment.objects.create(protocol=cls.protocol, batch=cls.other_batch,
                                          valid_from=cls.today - timedelta(days=20))
        fed(cls, cls.other)
        with withdrawal_gate.opened('test fixture: water samples written straight in the database'):
            for tank in (cls.tank, cls.other):
                WaterMeasurement.objects.create(point=point_of(tank), measured_at=timezone.now() - timedelta(days=14),
                                                source='manual', temperature_c=D('2.0'))
        rights = world.area_perms(actions=('view', 'add'), exclude_apps=('reports',))
        cls.writer = world.person('writer', *rights)                    # outside X, with the feeding and stock rights
        cls.member = world.person('member', *rights, *world.EXPERIMENT_RIGHTS)
        Member.objects.create(experiment=cls.experiment, user=cls.member)       # X's team (X has its lead)

    def drawer(self, user, tank):
        """The estimate's sentence in the tank's drawer, as `user` reads it (the capacity notes: the batch's own line
        beside them is their own walk's, of the feedings they read)."""
        client = Client()
        client.force_login(user)
        response = client.get(reverse('farm:production_units'), {'unit': tank.pk, 'ui': 'classic'})
        self.assertEqual(response.status_code, 200)
        notes = re.findall(r'<p class="capacity-note">(.*?)</p>', response.content.decode(), re.S)
        self.assertTrue(notes, f'no capacity notes in the drawer of {tank.code} for {user.username}')
        return ' | '.join(notes)

    def refused(self, call, *args, **kwargs):
        with self.assertRaises(ValidationError) as caught:
            call(*args, **kwargs)
        return caught.exception.message_dict

    def says(self, message, counted):
        if counted:
            self.assertRegex(message, COUNTED)
        else:
            self.assertIn(UNCOUNTED, message)
            self.assertNotRegex(message, COUNTED)

    def test_the_estimate_says_no_number_to_a_person_from_whom_a_counted_day_is_hidden(self):
        self.assertTrue(self.staff.has_perm('farm.view_feedingrecord'))
        self.says(self.drawer(self.lead, self.tank), counted=True)
        self.says(self.drawer(self.staff, self.tank), counted=False)

    def test_a_tank_with_no_history_in_the_trial_keeps_its_counts(self):
        self.says(self.drawer(self.staff, self.other), counted=True)

    def test_the_ten_percent_question_says_no_number_either(self):
        from farm.feeding import services as feeding_services
        for user, counted in ((self.writer, False), (self.member, True)):
            with self.subTest(user=user.username):
                [message] = self.refused(feeding_services.record_feeding, user, unit=self.tank, day=self.today,
                                         feed=self.feed, amount_kg=D('20'))['high_rate_ack']
                self.says(message, counted)

    def test_the_size_question_says_no_number_either(self):
        Species.objects.filter(pk=self.salmon.pk).update(max_weight_ratio=D(2))
        for user, counted in ((self.writer, False), (self.member, True)):
            with self.subTest(user=user.username):
                [message] = self.refused(stock_fish, user, self.tank, 100, '10', days_ago=0,
                                         species=Species.objects.get(pk=self.salmon.pk))['size_mix_ack']
                self.says(message, counted)
