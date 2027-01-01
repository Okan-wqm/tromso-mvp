"""8-G1 (the owner, 2026-12-06): feed given while the water is outside the feeding table counts toward growth at the rate
of the table's NEAREST temperature column (6 °C water against columns from 8 °C: the 8 °C column), and no more: the
cap of Q4 at the ration that column would give, as a cell of 0 % ("do not feed at this temperature") caps it at 0.
Before, such feed counted in full, so a cold week raised the estimate, and with it the next rations, until the next
weighing. The ration itself stays none outside the table (Q1: never extrapolated); a stand-in temperature (nothing
measured, no profile) still caps nothing (the owner, 2026-12-01); a temperature profile's caps as a measured one does
(Q4). Every page that shows the feeding and its growth says "Fed outside the table": the meal board, the unit's drawer,
Records (the list and By unit and day), the growth plan, the batch plan, Production plans and the monitoring card, in
both looks.

The walk below (feeding-protocols §6.7's worked example): 12,000 fish weighed at 85.0 g on 20 Oct, in the 50–100 g band
(FCR 1.00, nothing uneaten), columns 12 °C (1.10 %) and 14 °C (1.30 %); 20 kg fed on 21 Oct. The book biomass then is
12,000 × 85 g = 1,020 kg."""
from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase
from django.urls import reverse

from ..feeding import ration, read as feeding_read
from ..feeding.ration import SPECIES_OPTIMUM, Policy, Profile, StandIn, Table
from . import test_production_plan as plans
from .test_protocols import WEIGHED, Row, band, fed, oct_, project, protocol, temperature

D = Decimal
DAY = oct_(21)
CELLS = ((12, '1.10'), (14, '1.30'))


def table(cells=CELLS):
    return Table(protocol(), (band(0, 50, fcr='0.90', pk=0, table=cells), band(50, 100, table=cells),
                              band(100, None, pk=2, table=cells)))


def day_of(temp=None, cells=CELLS, kilos='20', **policy):
    """The ShareDay of 21 Oct, fed `kilos`, the water at `temp` (a measured Temperature, or None)."""
    found = Policy([Row('P', unit_id='T1')], {'P': table(cells)}, {'B1': 'S'}, lambda unit_id, day: temp, **policy)
    _walked, projector = project(WEIGHED, [fed(DAY, kilos)], [('T1', DAY)], found)
    return projector.days[('T1', DAY)].shares[0]


class CreditTests(SimpleTestCase):
    def test_below_the_table_the_feed_counts_at_the_first_column_and_no_more(self):
        # 10 °C, below the 12 °C column: 1,020 kg × 1.10 % = 11.22 kg counted, 11.22 kg ÷ 12,000 fish = 0.935 g a fish
        share = day_of(temperature('10.0'))
        self.assertEqual(share.credited_kg, D('11.22'))
        self.assertEqual(share.end_g, D('85.935'))
        # no ration outside the table (Q1): the board still says why, and the day is said as fed outside it
        self.assertEqual((share.end.missing, share.ration_kg, share.calculated_kg), (ration.OUTSIDE_TABLE, None, None))
        self.assertEqual((share.outside_kg, share.over_kg, share.outside_days), (D(20), D('8.78'), 1))
        self.assertEqual(share.end.nearest.temperature_c, D(12))
        self.assertEqual(share.outside_said, 'Fed outside the table: 20 kg, counted as growth up to the ration at '
                                             '12.0 °C, the table’s nearest temperature; 8.78 kg not counted')
        self.assertEqual(share.estimate_outside_said, 'Fed outside the table on 1 feeding day: counted as growth at '
                                                      'the table’s nearest temperature, no more')

    def test_above_the_table_the_feed_counts_at_the_last_column(self):
        # 16 °C, above the 14 °C column: 1,020 kg × 1.30 % = 13.26 kg, 13.26 kg ÷ 12,000 = 1.105 g a fish
        share = day_of(temperature('16.0'))
        self.assertEqual(share.credited_kg, D('13.26'))
        self.assertEqual(share.end_g, D('86.105'))
        self.assertEqual(share.end.nearest.temperature_c, D(14))

    def test_a_nearest_cell_of_nothing_counts_nothing(self):
        # the 12 °C cell is 0 % ("do not feed at this temperature"): 10 °C reads it, as 12 °C itself would
        share = day_of(temperature('10.0'), cells=((12, '0.00'), (14, '1.30')))
        self.assertEqual((share.credited_kg, share.end_g, share.over_kg), (D(0), D(85), D(20)))
        inside = day_of(temperature('12.0'), cells=((12, '0.00'), (14, '1.30')))
        self.assertEqual((inside.credited_kg, inside.end_g), (D(0), D(85)))

    def test_feed_within_the_nearest_columns_ration_all_counts(self):
        share = day_of(temperature('10.0'), kilos='6')
        self.assertEqual((share.credited_kg, share.over_kg, share.outside_kg), (D(6), D(0), D(6)))
        self.assertEqual(share.end_g, D(85) + D(6000) / 12000)

    def test_a_temperature_profiles_temperature_outside_the_table_caps_as_a_measured_one(self):
        # no water measured; the profile "Hall" says 10 °C at every weight (Q4: a profile's caps growth)
        hall = SimpleNamespace(name='Hall', species_id='S')
        rows = [SimpleNamespace(unit_id='T1', batch_id=None, profile_id='H', covers=lambda day: True)]
        share = day_of(None, profile_rows=rows, profiles={'H': Profile(hall, ((D(0), D(10)),))})
        self.assertEqual((share.end.missing, share.credited_kg), (ration.OUTSIDE_TABLE, D('11.22')))
        self.assertEqual(share.outside_kg, D(20))

    def test_a_stand_in_outside_the_table_still_caps_nothing(self):
        # nothing measured and no profile: the species' optimum, 10 °C (the owner, 2026-12-01: a stand-in caps nothing)
        share = day_of(None, stand_in=lambda batch_id: StandIn(D(10), SPECIES_OPTIMUM))
        self.assertEqual((share.end.missing, share.credited_kg), (ration.OUTSIDE_TABLE, D(20)))
        self.assertEqual(share.end_g, D(1040000) / 12000)              # (1,020 kg + 20 kg) over 12,000 fish
        self.assertEqual((share.outside_kg, share.outside_days, share.outside_said), (D(0), 0, ''))


class PagesTests(plans.PlanTestCase):
    """The production plan's TemperatureProfileTests farm (farm/tests/test_production_plan.py): one protocol for the
    whole batch, columns 10 °C (SFR 1 %) and 12 °C (2 %), FCR 1.00, nothing uneaten; T-02 holds 4,000 fish graded in
    at 60 g five days ago (240 kg). T-02's water is 8 °C, measured three days ago, below the table; 3 kg fed yesterday:
    the 10 °C column's ration is 240 kg × 1 % = 2.4 kg, so 2.4 kg is growth (0.6 g a fish: 60.6 g) and 0.6 kg is not."""

    setUp = plans.TemperatureProfileTests.setUp
    ration_pages = plans.TemperatureProfileTests.ration_pages
    monitor_cards = plans.TemperatureProfileTests.monitor_cards
    assert_says = plans.TemperatureProfileTests.assert_says

    def fed_cold(self):
        plans.ProtocolTestCase.water(self, '8', unit=self.t2, hours=72)
        self.record(kilos='3', days_ago=1, unit=self.t2)

    def test_the_estimate_counts_the_cold_days_feed_at_the_nearest_column(self):
        self.fed_cold()
        walked = feeding_read.project([self.t2.pk], [(self.t2.pk, self.day(1)), (self.t2.pk, self.today)])
        yesterday = walked.days[(self.t2.pk, self.day(1))].production[0]
        self.assertEqual((yesterday.credited_kg, yesterday.over_kg), (D('2.4'), D('0.6')))
        self.assertEqual(yesterday.outside_kg, D(3))
        today = walked.days[(self.t2.pk, self.today)].production[0]
        self.assertEqual(today.end_g, D('60.6'))
        self.assertEqual((today.end.missing, today.outside_days), (ration.OUTSIDE_TABLE, 1))

    def test_every_page_that_shows_the_feeding_and_its_growth_says_fed_outside_the_table(self):
        self.fed_cold()
        self.set_target('70')
        # of the pages with a ration, the meal's dialog and the feeding round show neither the fish's weight nor its growth
        pages = {key: html for key, html in self.ration_pages(self.t2).items() if key[0] not in ('record meal', 'feeding round')}
        for look in ('classic', 'next'):
            response = self.client.get(reverse('farm:feeding_records'), {'unit': self.t2.pk, 'ui': look})
            self.assertEqual(response.status_code, 200)
            pages[('feeding records', look)] = response.content.decode()
        self.assert_says(pages, {name: 'Fed outside the table' for name, _look in pages})
