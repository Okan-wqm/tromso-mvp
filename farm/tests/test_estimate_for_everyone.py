"""One density and capacity figure for a unit, whoever looks at it (REVIEW-1 of core-fixes-5, H1; the coordinator's call of
2026-12-12): the estimate (farm.feeding.read.Estimate), computed as the system, never as the person looking, so the units
list in both looks, the drawer, the monitoring card, the attention strip, a dialog's room and the capacity question of
fish arriving never disagree. Anyone who may see a unit's stock sees its estimated biomass, density and capacity with
the age of the measured weight they run from; the feed behind it (the feeding records, kilos, FCR, the count of feeding
days) stays hidden from a person without the feeding right.

Before, the estimate was made as the person looking, and only for a person who may read the feeding: someone with the
stock right alone saw the book's 5.0 kg/m³ and no Over on the list and the card, while the strip counted the same tank
Over and a transfer into it asked about an estimated biomass: three figures for one tank on one screen, the page's the
understated one.

The farm (EstimatedDensityTests, farm/tests/test_estimated_density.py): 10,000 salmon of 50 g in T-01 stocked 20 days
ago, 5 kg fed every day from 19 days ago to 2 days ago within the ration: 590 kg estimated against 500 kg in the book.
T-01's maximum here is 5.5 kg/m³ on 100 m³, 550 kg: 107 % and Over at the estimate, 91 % in the book. T-02 holds 1,000
salmon of 50 g fed on three days with no feeding table: its estimate is incomplete, and how many days is feed detail."""
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from alarms import read as alarms_read
from core import sealing
from core.island_props import props_of
from monitoring import read as monitoring_read
from monitoring.tests import chosen

from ..models import Tank
from ..stock import services as stock_services
from ..water import services as water_services
from .helpers import may_record, point_of, role
from .test_production_plan import shown
from .test_protocols import ProtocolTestCase
from .test_stock import STOCK_KEEPER

D = Decimal
# T-01 was never weighed: its estimate runs from the stocking's mean weight, said as such (7-G3)
SAID = 'Estimated from the weight as stocked {date}, 20 days ago, and the feed since'


class TwoViewersTests(ProtocolTestCase):
    """Kari may read the feeding records; Ola holds the stock right alone. They look at the same tanks."""

    def setUp(self):
        super().setUp()
        Tank.objects.filter(pk=self.t1.pk).update(max_density_kg_m3=D('5.5'))
        self.t1.refresh_from_db()
        self.assign(self.make_protocol(), unit=self.t1, days_ago=20)
        self.water('13', hours=24 * 21)
        for days_ago in range(19, 1, -1):
            self.record(kilos='5', days_ago=days_ago)
        self.blind = self.stock(self.t2, count=1000, weight='50', days_ago=20)
        for days_ago in (3, 2, 1):
            self.record(kilos='1', days_ago=days_ago, unit=self.t2)
        self.kari = self.user
        self.ola = get_user_model().objects.create_user('ola', 'ola@example.com', 'x')
        self.ola.groups.add(role('Stock alone', *STOCK_KEEPER))
        self.assertFalse(self.ola.has_perm('farm.view_feedingrecord'))
        self.assertTrue(self.kari.has_perm('farm.view_feedingrecord'))
        self.said = SAID.format(date=shown(self.day(20)))

    def client_of(self, user):
        client = Client()
        client.force_login(user)
        return client

    def test_the_units_list_and_the_drawer_say_one_figure_to_both(self):
        for user in (self.kari, self.ola):
            with self.subTest(user=user.username):
                page = self.client_of(user).get(reverse('farm:production_units'), {'unit': self.t1.pk,
                                                                                   'ui': 'classic'})
                self.assertContains(page, '5.9 kg/m³, 107 %')                    # the list's row
                self.assertContains(page, '5.9 kg/m³ · <strong>107 %</strong>')  # the drawer's capacity
                self.assertContains(page, 'Over capacity')
                self.assertContains(page, self.said)
                self.assertNotContains(page, '5.0 kg/m³')
                # no book biomass beside the estimated density: the list's and the drawer's biomass are the estimate's
                self.assertContains(page, '<span class="ui-sub">Biomass: 590 kg</span>')
                self.assertContains(page, '<dt>Biomass</dt><dd>590 kg</dd>')

    def test_the_new_look_says_one_figure_to_both(self):
        for user in (self.kari, self.ola):
            with self.subTest(user=user.username):
                html = self.client_of(user).get(reverse('farm:production_units'), {'ui': 'next'}).content.decode()
                row = next(each for each in props_of(html, 'list-page')['table']['rows']
                           if each['cells']['unit']['text'] == 'T-01')
                self.assertEqual(row['cells']['density']['text'], '5.9 kg/m³')
                self.assertIn('Biomass: 590 kg', row['cells']['fish']['sub'])
                self.assertIn('Over', str(row['cells']['density']))

    def test_the_card_and_the_strip_say_one_figure_to_both(self):
        # a fresh oxygen value, so the stocked tank is not critical for its silent oxygen: its rung is the Over warning
        may_record(self.user, 'add_watermeasurement')
        water_services.record(self.user, point=point_of(self.t1), measured_at=timezone.now(), source='manual',
                              values={'oxygen_mg_l': D('9')})
        for user in (self.kari, self.ola):
            with self.subTest(user=user.username), sealing.as_viewer(user):
                units = monitoring_read.units_for(monitoring_read.Params())
                cards = monitoring_read.cards(units, user, chosen({unit.pk: 'detailed' for unit in units}))
                card = next(each for each in cards if each.unit == self.t1)
                self.assertEqual((card.stock.held_kg, card.stock.density, card.stock.over_capacity),
                                 (D(590), D('5.9'), True))
                _alarms, rungs = alarms_read._snapshot(None)
                rung = next(each for unit, _site, each, _watered in rungs if unit == self.t1.pk)
                self.assertEqual(rung, monitoring_read.WARNING)

    def test_a_dialogs_room_and_the_capacity_question_say_one_figure_to_both(self):
        for user in (self.kari, self.ola):
            with self.subTest(user=user.username):
                page = self.client_of(user).get(reverse('farm:stock_input'), headers={'X-Modal': '1'})
                self.assertContains(page, 'T-01 · Unit T-01 — 0 kg free')
                with sealing.as_viewer(user):
                    errors = self.refused(stock_services.record_input, user, species=self.salmon, input_stage='smolt',
                                          origin='purchased', day=self.today, lines=[(self.t1, 100, D(50))],
                                          supplier=self.supplier)
                [message] = errors['over_capacity_ack']
                self.assertIn('T-01 would hold an estimated 595 kg on', message)

    def test_the_feed_behind_the_estimate_is_said_only_to_a_person_who_may_read_it(self):
        kari = self.client_of(self.kari).get(reverse('farm:production_units'), {'unit': self.t2.pk, 'ui': 'classic'})
        ola = self.client_of(self.ola).get(reverse('farm:production_units'), {'unit': self.t2.pk, 'ui': 'classic'})
        age = f'The weight as stocked {shown(self.day(20))}, 20 days ago, with no estimate since'
        self.assertContains(kari, f'{age}; Estimate incomplete: 3 feeding days without an expected FCR')
        self.assertContains(ola, f'{age}; Estimate incomplete: feeding days without an expected FCR')
        for text in ('3 feeding days', 'bFCR', 'eFCR'):
            self.assertNotContains(ola, text)


OUTSIDE = 'Fed outside the table on 18 feeding days: counted as growth at the table’s nearest temperature, no more'
CAPPED = 'Density at the ration-capped estimate: feed above the ration at a stand-in temperature not counted on 1 feeding day'


class OutsideTheTableTests(ProtocolTestCase):
    """REVIEW-1 M2: fish fed while their water is outside the feeding table (10 °C against columns from 12 °C) are
    credited up to the ration of the table's nearest column (core-fixes-4, 8-G1), and the figure density reads says so,
    never in silence: with the count of feeding days to a person who may read the feeding, without it to anyone else.
    It is said wherever that estimate is read (REVIEW-1 of core-fixes-4, L3): the weighing dialog's estimate, the
    weighing's correction, and the 10 % and size questions."""

    def setUp(self):
        super().setUp()
        self.assign(self.make_protocol(), unit=self.t1, days_ago=20)
        self.water('10', hours=24 * 21)
        for days_ago in range(19, 1, -1):
            self.record(kilos='5', days_ago=days_ago)
        self.ola = get_user_model().objects.create_user('ola', 'ola@example.com', 'x')
        self.ola.groups.add(role('Stock alone', *STOCK_KEEPER))

    def test_the_estimate_says_it_was_fed_outside_the_table(self):
        page = self.client.get(reverse('farm:production_units'), {'unit': self.t1.pk, 'ui': 'classic'})
        self.assertContains(page, f'{SAID.format(date=shown(self.day(20)))}; {OUTSIDE}')
        client = Client()
        client.force_login(self.ola)
        page = client.get(reverse('farm:production_units'), {'unit': self.t1.pk, 'ui': 'classic'})
        self.assertContains(page, f'{SAID.format(date=shown(self.day(20)))}; Estimate partly at the feeding table’s '
                                  f'nearest temperature')
        self.assertNotContains(page, '18 feeding days')

    def test_the_weighing_dialog_and_the_weighings_correction_say_it(self):
        dialog = self.client.get(reverse('farm:stock_weighing', args=[self.t1.pk]), {'batch': self.batch.pk},
                                 headers={'X-Modal': '1'})
        self.assertContains(dialog, OUTSIDE)
        stock_services.record_weighing(self.user, unit=self.t1, batch=self.batch, day=self.today, avg_weight_g=D(55))
        drawer = self.client.get(reverse('farm:production_units'), {'unit': self.t1.pk, 'ui': 'classic'})
        self.assertContains(drawer, OUTSIDE)

    def test_the_ten_percent_and_the_size_questions_say_it(self):
        errors = self.refused(self.record, kilos='60', days_ago=0)        # 60 kg of about 590 kg
        # Asked once the feeding is saved and its guard has passed (REVIEW-2 H1), so its days are counted with the
        # feeding asked about, as its kilos are ("this feeding included"): today is the 19th day fed outside the table.
        self.assertIn(OUTSIDE.replace('18 feeding days', '19 feeding days'), errors['high_rate_ack'][0])
        self.salmon.max_weight_ratio = D(3)
        self.salmon.save()
        errors = self.refused(self.stock, self.t1, count=100, weight='15', days_ago=0)
        self.assertIn(OUTSIDE, errors['size_mix_ack'][0])

    def test_a_writer_without_the_feeding_right_is_told_the_questions_and_the_weighing_without_the_count(self):
        """REVIEW-2 M2: the count of feeding days is the feed behind the figure, the feeding right's (the coordinator's
        call of 2026-12-12). Ola, who may record stock and not read the feeding, is asked the capacity and the size
        questions with the uncounted wording, and the weighing dialog's estimate line says it the same way."""
        Tank.objects.filter(pk=self.t1.pk).update(max_density_kg_m3=D('5.5'))
        self.salmon.max_weight_ratio = D(3)
        self.salmon.save()
        with sealing.as_viewer(self.ola):
            errors = self.refused(stock_services.record_input, self.ola, species=self.salmon, input_stage='smolt',
                                  origin='purchased', day=self.today, lines=[(self.t1, 100, D(15))],
                                  supplier=self.supplier)
        for name in ('over_capacity_ack', 'size_mix_ack'):
            with self.subTest(question=name):
                [message] = errors[name]
                self.assertIn('Estimate partly at the feeding table’s nearest temperature', message)
                self.assertNotIn('18 feeding days', message)
        client = Client()
        client.force_login(self.ola)
        dialog = client.get(reverse('farm:stock_weighing', args=[self.t1.pk]), {'batch': self.batch.pk},
                            headers={'X-Modal': '1'})
        self.assertContains(dialog, 'Estimate partly at the feeding table’s nearest temperature')
        self.assertNotContains(dialog, '18 feeding days')


class TwoEstimatesAtAStandInTests(ProtocolTestCase):
    """REVIEW-1 L8, and REVIEW-1 of core-fixes-4 F2: no temperature measured and no profile, so the ration is read at a
    stand-in. The pages' estimate credits all the feed recorded there (the owner's rule of 2026-12-01), the one density
    and capacity read never more than the day's ration: the drawer says why the two differ, with the capped track's own
    count of days (`ShareDay.capped_days`), which "Fed outside the table" (a measured or a profile's temperature only)
    never counts."""

    def setUp(self):
        super().setUp()
        from core.models import PlatformSettings
        self.settings = PlatformSettings

    def test_the_drawer_says_why_density_reads_another_estimate(self):
        """13 °C: 1.20 %, 6 kg on 500 kg; 10 kg fed yesterday: 51.0 g on the batch's line, 506 kg beside density."""
        self.settings.objects.update(ration_default_temperature_c=D('13'))
        self.assign(self.make_protocol(), unit=self.t1, days_ago=20)
        self.record(kilos='10', days_ago=1)
        page = self.client.get(reverse('farm:production_units'), {'unit': self.t1.pk, 'ui': 'classic'})
        self.assertContains(page, 'estimated 51.0 g (measured 50.0 g)')
        self.assertContains(page, '<dt>Biomass</dt><dd>506 kg</dd>')
        self.assertContains(page, CAPPED)

    def test_a_stand_in_outside_the_table_is_said_by_the_capped_track(self):
        """10 °C, the default, against columns from 12 °C: the stand-in is outside the table. The pages' estimate credits
        all 10 kg; the capped one the nearest column's ration (1.10 %, 5.5 kg). "Fed outside the table" counts nothing
        here (it is a measured or a profile's temperature's), so only the capped track's words say it."""
        self.assign(self.make_protocol(), unit=self.t1, days_ago=20)
        self.record(kilos='10', days_ago=1)
        page = self.client.get(reverse('farm:production_units'), {'unit': self.t1.pk, 'ui': 'classic'})
        self.assertContains(page, '<dt>Biomass</dt><dd>506 kg</dd>')       # 505.5 kg, shown to the kilo
        self.assertContains(page, CAPPED)
        self.assertNotContains(page, 'Fed outside the table on')


class OneSizeBasisTests(ProtocolTestCase):
    """REVIEW-1 of core-fixes-4, L11: "very different sizes" is read at the one estimate everywhere, the units list and the
    cards as the meal board and the write's question: 18 × 5 kg within the ration grew T-01's fish to an estimated 59 g;
    100 fish of 25 g stocked beside them are 2.0 times lighter than the book's 50 g, 2.36 times than the estimate, above
    the limit of 2.2."""

    def test_the_units_list_warns_of_the_mix_the_estimate_shows(self):
        self.assign(self.make_protocol(), unit=self.t1, days_ago=20)
        self.water('13', hours=24 * 21)
        for days_ago in range(19, 1, -1):
            self.record(kilos='5', days_ago=days_ago)
        self.salmon.max_weight_ratio = D('2.2')
        self.salmon.save()
        self.stock(self.t1, count=100, weight='25', days_ago=0, size_mix_ack=True)
        page = self.client.get(reverse('farm:production_units'), {'ui': 'classic'})
        self.assertContains(page, 'Mixed sizes: 59.0 g est.')
