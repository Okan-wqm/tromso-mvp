"""A unit never reads plain "OK" while a value it has is not judged (read.PointWater.not_judged): a value with no limit, an old one, one
that could not be worked out. The status says how many, each is named with its reason wherever the status is said, and a warning or a
critical value stays what it is. Water limits offers a start, with its source, for what has no limit: opened in the form, never saved."""
from decimal import Decimal

from django.urls import reverse

from monitoring import read as monitoring_read

from ..models import WaterLimit
from ..stock.units_next import POINT_CHIP
from ..water import parameters, read, starts
from ..water.evaluate import RANK, Status
from .helpers import role
from .test_water import WaterTestCase

NITRITE, TGP, TAN, PH = 'nitrite_n_mg_l', 'tgp_pct', 'tan_mg_l', 'ph'


class NotJudgedTestCase(WaterTestCase):
    def setUp(self):
        super().setUp()
        self.stock()
        self.limit('oxygen_mg_l', critical_low=6, warning_low=7)
        self.limit('temperature_c', warning_high=14, critical_high=18)
        self.limit(PH, warning_low='6.5', warning_high='7.8')

    def good(self, **values):
        """A sample of an hour ago whose every limited value is inside its limits, with `values` beside them."""
        return self.sample(oxygen_mg_l='9.5', temperature_c='12', ph='7.0', **values)


class NotJudgedTests(NotJudgedTestCase):
    def test_everything_judged_and_inside_its_limits_is_ok(self):
        self.good()
        water = self.unit_water()
        self.assertEqual((water.status, water.said, water.why_not_judged), (Status.OK, 'OK', []))

    def test_a_dangerous_value_with_no_limit_is_never_plain_ok(self):
        """The finding: nitrite-N 3.0 mg/L and a total gas of 115 % beside good values read "Water OK"."""
        self.good(nitrite_n_mg_l='3.0', tgp_pct='115')
        water = self.unit_water()
        self.assertEqual((water.status, water.point_status), (Status.PARTLY, Status.PARTLY))
        self.assertEqual(water.said, 'OK, 2 values not judged')
        self.assertEqual(water.why_not_judged, [f'{parameters.get(NITRITE).label}: no limit for these fish',
                                                f'{parameters.get(TGP).label}: no limit for these fish'])

    def test_an_old_value_is_not_judged_and_says_its_age(self):
        self.sample(hours=100, ph='7.0')                                # fresh for 72 h
        self.sample(oxygen_mg_l='9.5', temperature_c='12')
        water = self.unit_water()
        self.assertEqual((water.status, water.said), (Status.PARTLY, 'OK, 1 value not judged'))
        self.assertEqual(water.why_not_judged, [f'{parameters.get(PH).label}: old, 4\xa0days'])

    def test_a_value_that_could_not_be_worked_out_is_said_with_its_reason(self):
        """TAN with no pH: the NH₃ its limit judges is not known."""
        self.limit(TAN, warning_high=2)
        self.limit('nh3_n_mg_l', warning_high='0.0103')
        self.sample(oxygen_mg_l='9.5', temperature_c='12', tan_mg_l='1.5')
        water = self.unit_water()
        reading = water.get('nh3_n_mg_l')
        self.assertIsNone(reading.value)
        self.assertEqual((water.status, water.said), (Status.PARTLY, 'OK, 1 value not judged'))
        self.assertEqual(water.why_not_judged, [f'{reading.parameter.label}: cannot be worked out. {reading.note}'])

    def test_what_is_a_warning_or_critical_stays_and_still_names_what_is_not_judged(self):
        self.sample(oxygen_mg_l='5', temperature_c='12', ph='7.0', nitrite_n_mg_l='3.0')
        water = self.unit_water()
        self.assertEqual((water.status, water.said), (Status.CRITICAL, 'Critical'))
        self.assertEqual(len(water.why_not_judged), 1)
        self.sample(hours=0.5, oxygen_mg_l='6.5', temperature_c='12', ph='7.0')
        self.assertEqual(self.unit_water().status, Status.WARNING)

    def test_a_unit_without_fish_has_nothing_to_judge(self):
        self.sample(self.t2, oxygen_mg_l='9.5', nitrite_n_mg_l='3.0')
        water = self.unit_water(self.t2)
        self.assertEqual((water.status, water.why_not_judged), (Status.NO_LIMIT, []))

    def test_it_ranks_under_every_alarming_status_and_above_ok(self):
        self.assertTrue(RANK[Status.UNEVALUATED] < RANK[Status.PARTLY] < RANK[Status.OK])
        self.assertNotEqual(POINT_CHIP[Status.PARTLY], 'ok')

    def test_a_sample_of_the_history_is_not_plain_ok_either(self):
        self.good(nitrite_n_mg_l='3.0')
        self.assertEqual([row.status for row in read.history(list(read.samples_of(owner=self.t1)))], [Status.PARTLY])


class NotJudgedPagesTests(NotJudgedTestCase):
    SAID = 'OK, 2 values not judged'

    def setUp(self):
        super().setUp()
        self.good(nitrite_n_mg_l='3.0', tgp_pct='115')

    def test_the_lists_and_the_drawer_say_it_in_both_looks(self):
        for look in ('classic', 'next'):
            for name, asked in (('farm:production_units', {}), ('farm:water', {}), ('farm:production_units', {'unit': self.t1.pk})):
                with self.subTest(name, look=look, asked=asked):
                    page = self.client.get(reverse(name), {**asked, 'ui': look})
                    self.assertContains(page, self.SAID)

    def test_the_drawer_and_the_water_page_name_each_with_its_reason(self):
        for name, asked in (('farm:water', {}), ('farm:production_units', {'unit': self.t1.pk})):
            for look in ('classic', 'next'):
                with self.subTest(name, look=look):
                    self.assertContains(self.client.get(reverse(name), {**asked, 'ui': look}), 'no limit for these fish')

    def test_the_monitoring_card_counts_what_is_not_judged_as_the_status_does(self):
        rungs = monitoring_read.water_rungs(self.unit_water(), self.now)
        self.assertEqual((rungs.key, rungs.unjudged), (monitoring_read.UNJUDGED, tuple(self.unit_water().why_not_judged)))

    def test_the_monitoring_card_is_not_ok_over_an_old_ph(self):
        """Before: an OK card over a pH of four days ago, its own status "No limit" for values without one alone."""
        self.sample(self.t2, hours=100, ph='7.0')
        self.stock(self.t2)
        self.sample(self.t2, oxygen_mg_l='9.5', temperature_c='12')
        rungs = monitoring_read.water_rungs(self.unit_water(self.t2), self.now)
        self.assertEqual((rungs.key, rungs.unjudged), (monitoring_read.UNJUDGED, (f'{parameters.get(PH).label}: old, 4\xa0days',)))

    def test_the_overviews_do_not_say_that_nothing_needs_attention(self):
        for look in ('', '?ui=next'):
            page = self.client.get(reverse('production_home') + look)
            self.assertNotContains(page, 'Nothing needs attention')
            self.assertContains(page, 'Water values no limit says anything of now')


class StartsTests(NotJudgedTestCase):
    def test_every_start_is_a_limit_the_model_takes_and_names_its_source(self):
        for start in starts.STARTS:
            with self.subTest(start.parameter):
                WaterLimit(species=self.salmon, parameter=start.parameter, water_type=start.water_type, reference=start.reference,
                           **start.bounds).full_clean()
                self.assertTrue(start.reference)

    def test_the_page_offers_a_start_for_what_was_measured_and_has_no_limit(self):
        self.good(tgp_pct='115')
        offered = starts.offered()
        self.assertIn((self.salmon, TGP), [(offer.species, offer.start.parameter) for offer in offered])
        self.assertNotIn(PH, [offer.start.parameter for offer in offered])      # it has a limit
        self.assertContains(self.client.get(reverse('farm:waterlimit_list') + '?ui=next'), 'Start from')
        self.assertFalse(WaterLimit.objects.filter(parameter=TGP).exists())     # offered, never set

    def test_the_offer_opens_the_form_with_its_values_and_nothing_is_saved_until_a_person_saves(self):
        self.good(tgp_pct='115')
        offer = next(each for each in starts.offered() if each.start.parameter == TGP)
        page = self.client.get(offer.url)
        self.assertContains(page, offer.start.reference)
        form = page.context['form']
        self.assertEqual((form['species'].value(), form['parameter'].value(), form['critical_high'].value()),
                         (str(self.salmon.pk), TGP, Decimal('110')))
        self.assertFalse(WaterLimit.objects.filter(parameter=TGP).exists())

    def test_a_person_who_may_not_add_a_limit_is_offered_none(self):
        self.good(tgp_pct='115')
        self.user.groups.clear()
        self.user.groups.add(role('Reader of limits', 'view_waterlimit', 'view_species'))
        self.assertNotContains(self.client.get(reverse('farm:waterlimit_list') + '?ui=next'), 'Start from')
