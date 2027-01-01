"""What a dose is weighed for and from (the owner's suggestions, C9): the calculator is given the water volume of the unit or the system
chosen, and the strength of the product on the shelf, both seen and changed by the person; what nobody said stays empty and is said.
The pure amount stays the core's."""
from decimal import Decimal as D

from django.urls import reverse

from farm.models import Tank
from farm.water import calculation, dosing

from .test_water import WaterTestCase


class VolumeTests(WaterTestCase):
    url = reverse('farm:water_calculator')

    def setUp(self):
        super().setUp()
        Tank.objects.filter(pk=self.t1.pk).update(water_depth=D('1.5'))                     # 10 m by 5 m by 2 m, filled to 1.5 m
        self.t1.refresh_from_db()

    def choose(self, owner, kind='tank', look='classic', **query):
        return self.client.get(self.url, {'point': f'{kind}:{owner.pk}', 'ui': look, **query}, follow=True)

    def test_a_unit_gives_the_water_it_holds_never_what_it_holds_full(self):
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                page = self.choose(self.t1, look=look)
                self.assertEqual(page.context['form'].cleaned_data['volume_m3'], D('75.00'))
                self.assertContains(page, 'the unit’s own water volume, from its size and water depth: the water of its system is more')
                self.assertEqual(page.context['result'].volume_m3, 75.0)
        Tank.objects.filter(pk=self.t1.pk).update(system=None)
        self.assertEqual(calculation.offers(Tank.objects.get(pk=self.t1.pk))['volume_m3'].said,
                         'the unit’s water volume, from its size and water depth')

    def test_one_nobody_stated_is_empty_and_said_and_the_volume_before_is_not_left_for_it(self):
        page = self.choose(self.t2, volume_m3='75', drawn='1', temperature_c='12', ph='7', salinity_ppt='1', alkalinity_mg_l='80')
        self.assertIsNone(page.context['form'].cleaned_data['volume_m3'])
        self.assertContains(page, 'Its water volume is not stated')
        self.assertNotIn('volume_m3', calculation.offers(self.t2))

    def test_a_system_gives_the_volume_stated_for_it(self):
        self.assertNotIn('volume_m3', calculation.offers(self.ras))
        self.ras.total_volume_m3 = D('120.50')
        self.ras.save()
        page = self.choose(self.ras, 'system')
        self.assertEqual(page.context['form'].cleaned_data['volume_m3'], D('120.50'))
        self.assertContains(page, 'the total volume stated for the system')

    def test_a_volume_changed_by_the_person_is_kept_and_marked(self):
        page = self.choose(self.t1)
        address = {name: page.wsgi_request.GET[name] for name in page.wsgi_request.GET}
        changed = self.client.get(self.url, {**address, 'volume_m3': '60', 'reagents': ['nahco3', 'naoh']})
        self.assertEqual(changed.context['result'].volume_m3, 60.0)
        [row] = [row for row in changed.context['source']['rows'] if row['offer'].field == 'volume_m3']
        self.assertTrue(row['changed'])


class StrengthTests(WaterTestCase):
    url = reverse('farm:water_calculator_results')
    values = {'temperature_c': '12', 'ph': '7', 'salinity_ppt': '1', 'alkalinity_mg_l': '80', 'volume_m3': '1', 'target_ph': '7.5',
              'target_alkalinity_mg_l': '100', 'drawn': '1', 'reagents': ['nahco3', 'naoh']}

    def doses(self, **changes):
        response = self.client.get(self.url, {**self.values, **changes})
        [recipe] = response.context['result'].recipes
        return {dose.reagent.key: dose for dose in recipe.doses}, response

    def test_what_to_weigh_of_the_product_is_said_beside_the_pure_amount_which_stays(self):
        pure, plain = self.doses()
        said, page = self.doses(strength_naoh='30')
        self.assertEqual({key: dose.grams for key, dose in said.items()}, {key: dose.grams for key, dose in pure.items()})
        self.assertAlmostEqual(said['naoh'].product, pure['naoh'].grams / 0.3, places=9)
        self.assertIsNone(said['nahco3'].product)                                       # not said: the pure amount alone
        self.assertContains(page, 'as a 30.0 % product: ', count=1)
        self.assertNotContains(plain, '% product: ')
        without, page = self.doses(strength_naoh='30', volume_m3='')
        self.assertAlmostEqual(without['naoh'].product, without['naoh'].mg_l / 0.3, places=9)
        self.assertContains(page, ' g/m³', html=False)

    def test_a_strength_is_a_part_of_the_product_and_a_gas_has_none(self):
        for wrong in ('0', '101'):
            response = self.client.get(self.url, {**self.values, 'strength_naoh': wrong})
            self.assertIn('strength_naoh', response.context['form'].errors)
        self.assertEqual({reagent.key for reagent in dosing.REAGENTS} - {reagent.key for reagent in dosing.WEIGHED}, {'co2', 'degas'})
