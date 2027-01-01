"""A water the core refuses to work out is said in words at every door, never a server error (the independent review of
2026-11-16, R1). The review's water: a fresh unit's sample of 12.0 °C, S 0.0, alkalinity 80, pH 7.20, TAN 1.000 and a
conductivity of 40 000 µS/cm (inside the parameter's range, so it is stored): its ionic strength is past the Davies
equation's range (0.5), and the core refuses it. The water page and the history said so already (read._ammonia); the
unit's chart, the calculator with the values typed and the calculator loaded from the unit raised. One gate answers for
all of them: deffeyes.why_impossible, which every door asks before it works a water out, gives the core's refusal as
its reason (deffeyes.unworkable), so a water with no reason there is never refused behind it."""
import re
from decimal import Decimal as D
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase
from django.urls import reverse
from django.utils import translation

from ..models import Tank
from ..water import calculation, deffeyes, messages, native, read, services
from .test_water import WaterTestCase

WHY = ('Cannot be worked out: ionic strength above 0.5, outside what the fresh-water formulas hold for: check the '
       'conductivity and its unit (µS/cm), and give the salinity if it is sea water.')
WATER = {'temperature_c': '12', 'salinity_ppt': '0', 'alkalinity_mg_l': '80', 'ph': '7.2', 'tan_mg_l': '1',
         'conductivity_25_us_cm': '40000', 'drawn': '1'}


class GateTests(SimpleTestCase):
    def test_the_core_refuses_the_water(self):
        with self.assertRaises(ValueError):
            native.water_equilibria(12.0, 0.0, 80.0, 40000.0)

    def test_the_gate_says_the_cores_reason(self):
        self.assertEqual(deffeyes.unworkable(12.0, 0.0, 80.0, conductivity_25_us_cm=40000.0), WHY)
        self.assertEqual(deffeyes.why_impossible(12.0, 0.0, 7.2, 80.0, conductivity_25_us_cm=40000.0), WHY)
        self.assertFalse(deffeyes.possible(12.0, 0.0, 7.2, 80.0, conductivity_25_us_cm=40000.0))

    def test_on_both_sides_of_the_range(self):
        """The review's thresholds: 31 250 µS/cm with the origin not said (1.6e-5 per µS/cm), 59 524 salt-added."""
        for origin, last, first in (('', 31250.0, 31251.0), ('salt_added', 59523.0, 59525.0)):
            with self.subTest(origin=origin):
                self.assertEqual(deffeyes.unworkable(12.0, 0.0, 80.0, conductivity_25_us_cm=last, water_origin=origin), '')
                self.assertEqual(deffeyes.unworkable(12.0, 0.0, 80.0, conductivity_25_us_cm=first, water_origin=origin),
                                 WHY)

    def test_a_water_that_can_be_worked_out_has_no_reason_and_the_floor_is_said_as_before(self):
        self.assertEqual(deffeyes.unworkable(12.0, 0.0, 80.0), '')
        self.assertEqual(deffeyes.why_impossible(12.0, 0.0, 7.2, 80.0), '')
        self.assertIn('At this pH the alkalinity is above', deffeyes.why_impossible(10.0, 0.0, 12.4, 100.0))

    def test_a_value_that_is_no_number_is_a_reason_too(self):
        self.assertIn('Cannot be worked out: ', deffeyes.why_impossible(float('nan'), 0.0, 7.2, 80.0))
        self.assertIn('Cannot be worked out: ', deffeyes.why_impossible(12.0, -1.0, 7.2, 80.0))


class WordsTests(SimpleTestCase):
    """Every refusal of the core has words of the application's, said in the reader's language, which name what to look
    at; the core's own text (English, for its readers) is on no page. A Norwegian or a Turkish page said the core's."""

    # Every ChemError of the core (chemcore/core/src/num.rs) and the class whose words say it. A new one is added here
    # with its words in messages.CORE_REFUSALS; UnknownFormula is a programmer's error no page can make.
    SAID_AS = {'Domain': ValueError, 'ZeroDivision': ArithmeticError, 'Overflow': ArithmeticError,
               'NonFinite': native.NonFiniteError, 'OutOfRange': native.OutOfRangeError, 'UnknownFormula': ValueError,
               'ImpossibleWater': native.ImpossibleWaterError, 'SeawaterScale': native.SeawaterScaleError}

    def test_every_error_of_the_core_is_one_the_application_has_words_for(self):
        source = (Path(settings.BASE_DIR) / 'chemcore' / 'core' / 'src' / 'num.rs').read_text(encoding='utf-8')
        variants = re.findall(r'^    (\w+),$', source.partition('pub enum ChemError {')[2].partition('\n}')[0], re.M)
        self.assertEqual(sorted(variants), sorted(self.SAID_AS))
        self.assertLessEqual(set(self.SAID_AS.values()), set(messages.CORE_REFUSALS))

    def test_every_class_of_refusal_the_module_has_has_words_of_its_own(self):
        """Its own, never those of the class it is one of: a new class would else be said as any ValueError."""
        classes = {found for found in vars(native.chemcore).values()
                   if isinstance(found, type) and issubclass(found, Exception)}
        self.assertGreater(len(classes), 4)
        self.assertEqual({found.__name__ for found in classes - set(messages.CORE_REFUSALS)}, set())

    def test_each_refusal_a_page_can_meet_is_said_by_its_class(self):
        sea, fresh = native.water_equilibria(12.0, 34.0), native.water_equilibria(12.0, 0.0)
        for made, kind in ((lambda: native.water_equilibria(12.0, 0.0, 80.0, 40000.0), native.OutOfRangeError),
                           (lambda: fresh.dic(0.1, 12.4), native.ImpossibleWaterError),
                           (lambda: fresh.ph_nbs(7.5, 'total'), native.SeawaterScaleError),
                           (lambda: sea.dic(float('nan'), 8.0), native.NonFiniteError),
                           (lambda: native.water_equilibria(12.0, -1.0), ValueError)):
            with self.subTest(kind=kind.__name__):
                with self.assertRaises(ValueError) as caught:
                    made()
                self.assertIs(next(each for each in type(caught.exception).__mro__ if each in messages.CORE_REFUSALS),
                              kind)
                self.assertEqual(messages.why_refused(caught.exception), messages.CORE_REFUSALS[kind])
        for error in (ZeroDivisionError('float division by zero'), OverflowError('math range error')):
            self.assertEqual(messages.why_refused(error), messages.CORE_REFUSALS[ArithmeticError])

    def test_no_page_says_the_cores_own_text_in_any_language(self):
        """The reported one: "Kan ikke regnes ut: ionic strength above 0.5: outside the range of the Davies equation"."""
        with self.assertRaises(ValueError) as caught:
            native.water_equilibria(12.0, 0.0, 80.0, 40000.0)
        said = set()
        for language in ('en', 'nb', 'tr'):
            with self.subTest(language=language), translation.override(language):
                why = deffeyes.why_impossible(12.0, 0.0, 7.2, 80.0, conductivity_25_us_cm=40000.0)
                self.assertNotIn(str(caught.exception), why)
                self.assertIn('µS/cm', why)                     # what to look at
                said.add(why.partition(': ')[2])
        self.assertEqual(len(said), 3)                          # the reason too, not only the words before it


class BasisTests(SimpleTestCase):
    """What a refused water's NH₃ is judged on (read.Context.nh3_basis_share; the re-check of 2026-11-18, RC-3): the
    basis the limits were set on, which the core works out from the temperature, the salinity and the origin alone
    (chemcore/core/src/fresh.rs `limits_basis`). Held here: over a grid of waters the core works out, the basis taken
    without the alkalinity, the conductivity and the hardness is exactly the basis of the same water with them, and
    never above the judged share (`nh3_share`, the larger of it and the activity-corrected)."""

    IONS = ({}, {'alkalinity_mg_l': 80.0}, {'alkalinity_mg_l': 80.0, 'conductivity_25_us_cm': 500.0},
            {'conductivity_25_us_cm': 20000.0, 'hardness_mg_l': 300.0}, {'hardness_mg_l': 1000.0})

    def test_the_basis_without_the_ions_is_the_basis_with_them(self):
        compared = 0
        for temperature in (0.5, 12.0, 25.0):
            for salinity in (0.0, 0.5, 1.0, 3.0, 5.0, 12.0, 30.0, 35.0):
                for origin in ('', 'seawater', 'salt_added'):
                    for ions in self.IONS:
                        try:
                            water = native.water_equilibria(temperature, salinity, water_origin=origin, **ions)
                        except (ValueError, ArithmeticError):
                            continue
                        for ph in (6.5, 7.2, 8.0, 9.0):
                            share = read.Context.nh3_basis_share(D(str(temperature)), D(str(salinity)), D(str(ph)),
                                                                 origin)
                            with self.subTest(t=temperature, s=salinity, origin=origin, ions=ions, ph=ph):
                                self.assertEqual(share, D(water.nh3_share_limits(ph)))
                                self.assertLessEqual(share, D(water.nh3_share(ph)))
                            compared += 1
        self.assertGreater(compared, 500)

    def test_the_refused_water_has_its_basis(self):
        share = read.Context.nh3_basis_share(D('12.0'), D('0.0'), D('9.00'), '')
        self.assertEqual(share, D(native.water_equilibria(12.0, 0.0).nh3_share_limits(9.0)))
        self.assertGreater(D('5.000') * share, D('0.025'))               # past the critical limit on its basis alone


class DoorTests(WaterTestCase):
    def setUp(self):
        super().setUp()
        self.stored = services.record(
            self.user, point=self.mid1, measured_at=self.ago(hours=1), source='manual',
            values={'ph': D('7.20'), 'temperature_c': D('12.0'), 'salinity_ppt': D('0.0'), 'alkalinity_mg_l': D('80'),
                    'tan_mg_l': D('1.000'), 'conductivity_25_us_cm': D('40000')})

    def test_the_sample_is_stored(self):
        self.assertEqual(self.stored.conductivity_25_us_cm, D('40000'))

    def test_the_units_chart_is_refused_with_the_reason(self):
        found = calculation.chart_of(Tank.objects.get(pk=self.t1.pk))
        self.assertIsInstance(found, calculation.Refusal)
        self.assertEqual(found.impossible, WHY)
        self.assertEqual(found.missing, [])

    def test_the_units_chart_page_says_why_there_is_no_chart(self):
        page = self.client.get(reverse('farm:water_unit_chart', args=[self.t1.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'Cannot be worked out: ionic strength above 0.5')
        self.assertIsNone(page.context['chart'])
        page = self.client.get(reverse('farm:water_system_chart', args=[self.ras.pk]))
        self.assertEqual(page.status_code, 200)

    def test_the_calculator_with_the_values_typed_says_why_there_is_no_result(self):
        for name in ('farm:water_calculator', 'farm:water_calculator_results', 'farm:water_calculator_report'):
            with self.subTest(page=name):
                page = self.client.get(reverse(name), WATER)
                self.assertEqual(page.status_code, 200)
                self.assertIsNone(page.context['result'])
                self.assertEqual(page.context['form'].non_field_errors(), [WHY])
        self.assertContains(self.client.get(reverse('farm:water_calculator'), WATER),
                            'Cannot be worked out: ionic strength above 0.5')

    def test_the_calculator_with_another_ph_scale_says_it_too(self):
        page = self.client.get(reverse('farm:water_calculator'), {**WATER, 'ph_scale': 'total'})
        self.assertEqual(page.status_code, 200)
        self.assertIsNone(page.context['result'])
        self.assertEqual(page.context['form'].non_field_errors(), [WHY])

    def test_the_calculator_loaded_from_the_unit_says_why_there_is_no_result(self):
        page = self.client.get(reverse('farm:water_calculator'), {'point': f'tank:{self.t1.pk}'}, follow=True)
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.context['form'].cleaned_data['conductivity_25_us_cm'], D('40000'))
        self.assertIsNone(page.context['result'])
        self.assertEqual(page.context['form'].non_field_errors(), [WHY])
        self.assertContains(page, 'Cannot be worked out: ionic strength above 0.5')

    def test_the_water_page_and_the_history_say_it_as_before(self):
        for query in ({'unit': self.t1.pk}, {'unit': self.t1.pk, 'view': 'history'}):
            with self.subTest(query=query):
                page = self.client.get(reverse('farm:water'), query)
                self.assertEqual(page.status_code, 200)
                self.assertContains(page, 'Cannot be worked out: ionic strength above 0.5')

    def test_in_three_languages(self):
        from core.models import Profile
        for language, words in (('nb', 'Kan ikke regnes ut: '), ('tr', 'Hesaplanamıyor: ')):
            with self.subTest(language=language):
                Profile.objects.update_or_create(user=self.user, defaults={'language': language})
                self.assertContains(self.client.get(reverse('farm:water_unit_chart', args=[self.t1.pk])), words)
                self.assertContains(self.client.get(reverse('farm:water_calculator'),
                                                    {**WATER, 'ph': '7,2'}), words)


class ArithmeticRefusalTests(WaterTestCase):
    """A sample's NH₃ catches what the gate catches (verification V-G): an arithmetic error of the core (a division by
    zero, an overflow) is a refusal said in words, as a ValueError is, never a page that fails."""
    SAID = ('Cannot be worked out: these values give no result together: check the temperature, the salinity, the pH and '
            'the alkalinity.')

    def test_an_arithmetic_error_of_the_core_is_said_in_the_place_of_the_nh3(self):
        from unittest import mock
        from ..water import chemistry
        self.sample(self.t1, ph='7.20', temperature_c='12.0', salinity_ppt='0.0', tan_mg_l='1.000')
        for error in (ZeroDivisionError('float division by zero'), OverflowError('math range error')):
            with self.subTest(error=error), mock.patch.object(chemistry, 'water_equilibria', side_effect=error):
                reading = read.unit_water([self.t1])[self.t1.pk].get('nh3_n_mg_l')
                self.assertIsNone(reading.value)
                self.assertEqual(str(reading.note), self.SAID)

    def test_an_arithmetic_error_of_the_core_is_a_refused_scale_at_the_sample_door_and_the_calculator(self):
        """The siblings of the NH₃'s catch (the re-check of 2026-11-18, V-G): the pH-scale rule of the sample door
        (services.on_nbs) and of the calculator (CalculatorForm._ph_scale) asked the core inside a catch of ValueError
        only. An arithmetic error is a scale refused with the reason, as a ValueError is, never a failed page. The
        reason is the core's own, never "not sea water" (the review of the water-chemistry audit, C5)."""
        from unittest import mock
        from django.core.exceptions import ValidationError
        from ..water import chemistry
        for error in (ZeroDivisionError('float division by zero'), OverflowError('math range error')):
            said = self.SAID
            with self.subTest(error=error), mock.patch.object(chemistry, 'water_equilibria', side_effect=error):
                with self.assertRaises(ValidationError) as caught:
                    services.record(self.user, point=self.mid1, measured_at=self.ago(hours=1), source='manual',
                                    values={'ph': D('7.95'), 'temperature_c': D('12.0'), 'salinity_ppt': D('34.0')},
                                    ph_scale='total')
                self.assertEqual(caught.exception.message_dict, {'ph_scale': [said]})
                page = self.client.get(reverse('farm:water_calculator'), {
                    'temperature_c': '12', 'salinity_ppt': '34', 'alkalinity_mg_l': '115', 'ph': '7.95',
                    'ph_scale': 'total', 'tan_mg_l': '1', 'drawn': '1'})
                self.assertEqual(page.status_code, 200)
                self.assertEqual(page.context['form'].errors['ph_scale'], [said])
