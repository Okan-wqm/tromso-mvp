"""What a water limit would change now, said before it is saved (farm/water/effect.py; the owner's suggestions, A10): by the pages' own
read and judge, on fresh values, the old and the missing ones counted apart, in the form as it is typed and once at the save."""
from datetime import timedelta
from decimal import Decimal as D

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from farm import withdrawal_gate
from farm.models import WaterLimit, WaterMeasurement
from farm.water import effect

from .helpers import role
from .test_stock import make_unit
from .test_water import WaterTestCase


class EffectTests(WaterTestCase):
    """T-01 at 78 % and T-02 at 95 % of air saturation, T-03 with a value of last week, T-04 with none; T-05 is empty."""

    def setUp(self):
        super().setUp()
        self.t3, self.t4, self.t5 = (make_unit(code, self.hall) for code in ('T-03', 'T-04', 'T-05'))
        for unit in (self.t1, self.t2, self.t3, self.t4):
            self.stock(unit)
        self.sample(self.t1, oxygen_saturation_pct=78)
        self.sample(self.t2, oxygen_saturation_pct=95)
        self.sample(self.t5, oxygen_saturation_pct=10)
        with withdrawal_gate.opened('test fixture: a sample of last week'):
            WaterMeasurement.objects.create(point=self.point(self.t3), measured_at=self.now - timedelta(days=7), source='manual',
                                            oxygen_saturation_pct=D('40'))

    def draft(self, **bounds):
        return WaterLimit(species=self.salmon, parameter='oxygen_saturation_pct', water_type='any',
                          **{key: D(str(value)) for key, value in bounds.items()})

    def codes(self, found):
        return {str(status): [unit.code for unit in units] for status, units in found.after.items()}

    def test_the_units_are_counted_as_their_pages_would_say_them(self):
        found = effect.of(self.draft(critical_low=80, warning_low=96))
        self.assertEqual(self.codes(found), {'critical': ['T-01'], 'warning': ['T-02'], 'old': ['T-03'], 'not_measured': ['T-04']})
        self.assertEqual((found.changed, found.critical_before, found.warning_before), (2, 0, 0))
        self.assertEqual(found.said(), (
            'With this limit, by the water as it is now: 1 unit critical (T-01), 0 until now; 1 unit with a warning (T-02), 0 until '
            'now. Not judged: 1 unit whose last value is too old, 1 unit without a value.'))
        self.assertFalse(WaterLimit.objects.exists())                                       # asked, never saved
        # and saved, the pages say what was foretold
        self.draft(critical_low=80, warning_low=96).save()
        self.assertEqual([str(self.unit_water(unit).readings['oxygen_saturation_pct'].status) for unit in (self.t1, self.t2)],
                         ['critical', 'warning'])

    def test_a_change_is_read_against_the_limit_as_it_stands(self):
        stored = self.limit('oxygen_saturation_pct', critical_low=80)
        looser = self.draft(critical_low=70)
        found = effect.of(looser, stored)
        self.assertEqual((self.codes(found)['ok'], found.critical_before, found.changed), (['T-01', 'T-02'], 1, 1))
        self.assertIn('0 units critical, 1 until now', found.said())
        looser.water_type = 'saltwater'                                                     # the units are freshwater: theirs no more
        self.assertIn('would have no limit for it: T-01, T-02.', effect.of(looser, stored).said())
        self.assertEqual(effect.of(stored, stored).changed, 0)

    def test_the_other_unit_of_the_oxygen_is_the_same_quantity(self):
        self.sample(self.t1, hours=0.5, temperature_c=12, salinity_ppt=0, oxygen_saturation_pct=78)
        limit = WaterLimit(species=self.salmon, parameter='oxygen_mg_l', water_type='any', critical_low=D('9'))
        self.assertEqual(self.codes(effect.of(limit))['critical'], ['T-01'])                # 78 % at 12 °C is 8.4 mg/L

    def test_as_many_statements_for_one_unit_as_for_many(self):
        def asked(units):
            for unit in units:
                self.stock(unit)
            with CaptureQueriesContext(connection, ) as queries:
                effect.of(self.draft(critical_low=80))
            return len(queries)
        one, *more = [make_unit(f'T-1{number}', self.hall, system=self.ras) for number in range(6)]
        few = asked([one])
        self.assertEqual(asked(more), few)


class FormTests(EffectTests):
    url = reverse('farm:waterlimit_create')

    def data(self, **changes):
        return {'species': self.salmon.pk, 'parameter': 'oxygen_saturation_pct', 'water_type': 'any', 'critical_low': '80',
                'warning_low': '', 'warning_high': '', 'critical_high': '', 'reference': 'Vet', **changes}

    def test_it_is_said_while_the_limit_is_typed(self):
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                page = self.client.post(f'{self.url}?ui={look}', self.data(_draft='critical_low'))
                self.assertContains(page, 'by the water as it is now: 1 unit critical (T-01), 0 until now')
                half = self.client.post(f'{self.url}?ui={look}', self.data(_draft='parameter', critical_low=''))
                self.assertNotContains(half, 'by the water as it is now')
        self.assertFalse(WaterLimit.objects.exists())

    def test_a_limit_sent_unseen_is_said_once_and_then_kept(self):
        page = self.client.post(self.url, self.data())
        self.assertContains(page, 'Not saved yet. With this limit, by the water as it is now: 1 unit critical (T-01)')
        self.assertFalse(WaterLimit.objects.exists())
        mark = page.context['form'].fields['effect_shown'].widget.shown
        self.assertContains(page, f'name="effect_shown" value="{mark}"')
        other = self.client.post(self.url, self.data(critical_low='79', effect_shown=mark))         # another limit than the one shown
        self.assertContains(other, 'Not saved yet.')
        self.sample(self.t2, hours=0.1, oxygen_saturation_pct=60)                                   # the water moves, the mark stays
        self.assertEqual(self.client.post(self.url, self.data(effect_shown=mark)).status_code, 302)
        self.assertEqual(WaterLimit.objects.get().critical_low, D('80'))

    def test_what_changes_nothing_now_is_saved_at_once(self):
        limit = self.limit('oxygen_saturation_pct', critical_low=80)
        edit = reverse('farm:waterlimit_edit', args=[limit.pk])
        self.assertEqual(self.client.post(edit, self.data(critical_low='79', version='1')).status_code, 302)
        self.assertEqual(self.client.post(edit, self.data(critical_low='79', reference='Vet, May', version='2')).status_code, 302)

    def test_a_person_who_may_not_read_the_water_is_not_told_of_it(self):
        self.user.groups.set([role('Reference data', 'view_waterlimit', 'add_waterlimit', 'view_species')])
        self.assertNotContains(self.client.post(self.url, self.data(_draft='critical_low')), 'by the water as it is now')
        self.assertEqual(self.client.post(self.url, self.data()).status_code, 302)
