"""A tank's density is one figure whoever looks at it, also where a trial's cell hid some of its feed (REVIEW-1 of
core-fixes-5, H1, its second scenario). Batch E is stocked into T-05 twenty days ago and fed every day; T-05 was a cell
of trial X from 15 to 8 days ago, over since (the trial still runs). The feedings dated inside the cell are X's: hidden from whoever is not
in X's team. Today T-05 is open again, and E with it.

The estimate density and capacity read is computed as the system (farm.feeding.read.with_estimates; the coordinator's
call of 2026-12-12), so X's lead and a person outside X read the same figure for T-05. Before, each read it through
their own seal: the outsider's walk credited no growth for the cell's days, and two people saw two densities for one
visible tank. Nothing of the cell's feed is shown to the outsider: the figure only."""
from datetime import timedelta
from decimal import Decimal

from django.test import Client, TestCase
from django.urls import reverse

from core.codes import next_code
from core.island_props import props_of
from farm import withdrawal_gate
from farm.models import FeedingProtocol, FeedingRecord, ProtocolAssignment, ProtocolBand, ProtocolRate
from farm.tests.helpers import stock_fish
from farm.tests.test_stock import make_unit

from ..models import Experiment, ExperimentGroup, Factor, GroupLevel, Level, Member, Replicate, ReplicateUnit
from . import world

D = Decimal
CELL_FROM, CELL_UNTIL = 15, 8          # days ago


class PastCellTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        world.build_open(cls)
        cls.tank = make_unit('T-05', cls.hall)
        cls.batch = stock_fish(cls.boss, cls.tank, 1000, '50', days_ago=20, species=cls.salmon, name='E')
        protocol = FeedingProtocol.objects.create(name='Grow-out', species=cls.salmon, expected_fcr=D('1.00'),
                                                  status='active')
        band = ProtocolBand.objects.create(protocol=protocol, min_weight_g=0, max_weight_g=None, feed=cls.feed,
                                           meals_per_day=4)
        for column, sfr in (('4', '1.00'), ('20', '2.00')):
            ProtocolRate.objects.create(band=band, temperature_c=D(column), sfr_pct=D(sfr))
        ProtocolAssignment.objects.create(protocol=protocol, batch=cls.batch,
                                          valid_from=cls.today - timedelta(days=20))
        began, ended = cls.today - timedelta(days=CELL_FROM), cls.today - timedelta(days=CELL_UNTIL)
        experiment = Experiment.objects.create(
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
        with withdrawal_gate.opened('test fixture: feedings written straight in the database'):
            for days_ago in range(19, 0, -1):
                FeedingRecord.objects.create(unit=cls.tank, date=cls.today - timedelta(days=days_ago), feed=cls.feed,
                                             amount_kg=D('0.4'), notes='E fed')

    def row_of(self, user):
        client = Client()
        client.force_login(user)
        html = client.get(reverse('farm:production_units'), {'ui': 'next'}).content.decode()
        row = next(each for each in props_of(html, 'list-page')['table']['rows']
                   if each['cells']['unit']['text'] == 'T-05')
        return row['cells']['biomass']['text'], row['cells']['density']['text']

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
