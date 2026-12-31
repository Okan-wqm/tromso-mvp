"""The places that wait for a water sample today (farm/water/due.py; the owner's suggestions, C7 and A2): by the farm's own interval
for each parameter, only what is measured at the place, on the site's clock; the list, its way into the sample form and back, and the
rows of the round, in both looks."""
import re
from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal as D
from html import unescape
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils.http import urlencode

from core.models import AuditLog
from core.testing import assert_reads_do_not_grow, reads
from farm import withdrawal_gate
from farm.models import Site, WaterFreshness, WaterMeasurement
from farm.water import due, freshness, sources

from .helpers import ReadAnew, role
from .test_stock import make_unit
from .test_water import WaterTestCase


class Probe:
    """A live source with one value of one parameter at one target."""

    def __init__(self, target, code, at, seconds=3600):
        self.target, self.value = target, sources.SensorValue(code, 9.0, at, seconds, sources.PRIMARY, 1)

    def latest(self, targets, now):
        return {self.target: {self.value.code: [self.value]}} if self.target in targets else {}

    def bound(self, targets, code, since, until):
        return set()


class WaitingTests(ReadAnew, WaterTestCase):
    def setUp(self):
        super().setUp()
        self.noon = datetime(2026, 11, 10, 12, 0, tzinfo=dt_timezone.utc)
        for unit in (self.t1, self.t2):
            self.stock(unit)

    def every(self, **days):
        for code, count in days.items():
            WaterFreshness.objects.filter(parameter=code).update(sample_days=count)
        freshness.forget()

    def taken(self, place, days=0, hour=8, **values):
        """A sample `days` days ago, straight in the table: the dates are the test's own."""
        with withdrawal_gate.opened('test fixture: a sample of a day of the test’s own'):
            return WaterMeasurement.objects.create(
                point=self.point(place), measured_at=self.noon.replace(hour=hour) - timedelta(days=days), source='manual',
                **{code: D(str(value)) for code, value in values.items()})

    def void(self, point):
        with withdrawal_gate.opened('test fixture: the samples of a point voided'):
            for sample in WaterMeasurement.objects.filter(point=point):
                sample.is_deleted, sample.deleted_at, sample.deleted_by, sample.void_reason = True, self.now, self.user, 'wrong'
                sample.save()

    def waits(self, sites=None, now=None):
        found = due.waiting(sites or [self.bergen], now or self.noon)
        return {place.owner.code: [wait.parameter.code for wait in place.waits] for place in found.places}

    def test_a_new_farm_is_asked_for_the_temperature_and_the_oxygen_alone(self):
        self.assertEqual(dict(WaterFreshness.objects.exclude(sample_days=None).values_list('parameter', 'sample_days')),
                         {'temperature_c': 1, 'oxygen_mg_l': 1})
        self.assertEqual(self.waits(), {'T-01': ['temperature_c', 'oxygen_mg_l'], 'T-02': ['temperature_c', 'oxygen_mg_l']})

    def test_every_day_means_a_value_of_today_on_the_sites_clock(self):
        self.taken(self.t1, days=1, hour=23, temperature_c=8, oxygen_mg_l=9)
        self.taken(self.t2, temperature_c=8, oxygen_mg_l=9)
        self.assertEqual(self.waits(), {'T-01': ['temperature_c', 'oxygen_mg_l']})
        Site.objects.filter(pk=self.bergen.pk).update(timezone='Europe/Oslo')           # 23:00 UTC is 00:00 of today there
        self.assertEqual(self.waits(), {})

    def test_a_longer_interval_of_a_parameter_that_is_measured_there(self):
        self.every(temperature_c=None, oxygen_mg_l=None, ph=7)
        self.taken(self.t1, days=6, ph=7)
        self.taken(self.t2, days=7, ph=7)
        self.assertEqual(self.waits(), {'T-02': ['ph']})
        self.every(ph=None)
        self.assertEqual(self.waits(), {})

    def test_what_is_never_measured_at_a_unit_is_not_asked_of_it(self):
        self.every(alkalinity_mg_l=7)
        self.taken(self.t1, temperature_c=8, oxygen_mg_l=9)
        self.taken(self.t2, days=20, alkalinity_mg_l=90)
        self.taken(self.t2, temperature_c=8)
        self.assertEqual(self.waits(), {'T-02': ['alkalinity_mg_l']})

    def test_either_oxygen_unit_is_the_oxygen(self):
        self.taken(self.t1, temperature_c=8, oxygen_saturation_pct=90)
        self.taken(self.t2, days=1, oxygen_saturation_pct=90)
        self.assertEqual(self.waits(), {'T-02': ['oxygen_mg_l']})

    def test_a_unit_whose_water_is_measured_at_its_loop_is_asked_there(self):
        self.taken(self.ras, days=1, temperature_c=8, oxygen_mg_l=9)
        self.taken(self.t2, temperature_c=8, oxygen_mg_l=9)
        self.assertEqual(self.waits(), {'R1': ['temperature_c', 'oxygen_mg_l']})
        self.taken(self.ras, temperature_c=8, oxygen_mg_l=9)
        self.assertEqual(self.waits(), {})
        self.taken(self.t1, days=1, temperature_c=8)                    # measured in the tank too, yesterday: not today
        self.assertEqual(self.waits(), {'T-01': ['temperature_c']})
        self.void(self.mid1)
        self.taken(self.t1, days=60, temperature_c=8)                   # once, long ago: it is the loop's
        self.assertEqual(self.waits(), {})

    def test_an_empty_unit_and_its_loop_wait_for_nothing(self):
        make_unit('T-03', self.hall)
        self.assertNotIn('T-03', self.waits())

    def test_a_voided_sample_is_none(self):
        for unit in (self.t1, self.t2):
            self.taken(unit, temperature_c=8, oxygen_mg_l=9)
        self.assertEqual(self.waits(), {})
        self.void(self.mid2)
        self.assertEqual(list(self.waits()), ['T-02'])

    def test_a_fresh_sensor_value_is_a_sample_and_one_of_yesterday_is_not(self):
        self.taken(self.t1, temperature_c=8)
        self.taken(self.t2, temperature_c=8, oxygen_mg_l=9)
        for ago, waits in ((timedelta(minutes=5), {}), (timedelta(days=1), {'T-01': ['oxygen_mg_l']})):
            with self.subTest(ago=ago), mock.patch.object(sources, '_providers', [
                    Probe((sources.POINT, self.mid1.pk), 'oxygen_mg_l', self.noon - ago)]):
                self.assertEqual(self.waits(), waits)

    def test_a_source_that_cannot_be_read_is_said(self):
        broken = mock.Mock(latest=mock.Mock(side_effect=RuntimeError), bound=mock.Mock(return_value=set()))
        with mock.patch.object(sources, '_providers', [broken]), self.assertLogs('farm.water.sources', 'ERROR'):
            self.assertTrue(due.waiting([self.bergen], self.noon).sensors_failed)

    def test_whether_a_unit_was_measured_today_whatever_the_interval(self):
        """`measured_today`, which the overview asks where a degree-day withdrawal waits."""
        self.every(temperature_c=None)
        self.taken(self.t1, days=1, hour=23, temperature_c=8)
        units = [self.t1, self.t2]

        def today(code='temperature_c'):
            found = due.measured_today(units, code, self.noon)
            return [found.units[unit.pk] for unit in units]
        self.assertEqual(today(), [False, False])                                               # yesterday's is not today's
        self.taken(self.t1, temperature_c=8, oxygen_saturation_pct=90)
        self.assertEqual((today(), today('oxygen_mg_l')), ([True, False], [True, False]))
        self.taken(self.ras, temperature_c=8)                                                   # its loop's water is the unit's
        self.assertEqual(today(), [True, True])

    def test_the_reads_do_not_grow_with_the_units(self):
        def reads():
            freshness.forget()
            with CaptureQueriesContext(connection, ) as log:
                self.waits()
            return len(log)
        few = reads()
        for number in range(10, 16):
            self.stock(make_unit(f'T-{number}', self.hall, system=self.ras))
        self.assertEqual((reads(), few <= 10), (few, True), few)

    def test_the_rows_read_do_not_grow_with_the_year(self):
        """Latest asks who waits, and the overview who was measured today, on every opening: the newest value of each, never the samples of
        the year behind it."""
        hours = iter((3, 5, 7, 9))

        def grow():
            hour = next(hours)
            with withdrawal_gate.opened('test fixture: a sample a day for a year'):
                WaterMeasurement.objects.bulk_create([
                    WaterMeasurement(point=point, measured_at=self.noon.replace(hour=hour) - timedelta(days=days), source='manual',
                                     temperature_c=D('8'), oxygen_mg_l=D('9'), tan_mg_l=D('0.5') if days % 7 == 3 else None)
                    for point in (self.mid1, self.mid2) for days in range(1, 365)])
            return 2 * 364

        def asked(answer):
            with reads() as found:
                answer()
            # the samples lie in the hypertable's chunks, each a table of its own to the counters
            found.counted['public.water_measurements'] = sum(
                rows for table, rows in found.counted.items() if table.split('.')[-1].startswith('_hyper_'))
            return found
        self.every(tan_mg_l=7)
        for what, answer in (('the list', self.waits),
                             ('today', lambda: due.measured_today([self.t1, self.t2], 'temperature_c', self.noon))):
            assert_reads_do_not_grow(self, grow, lambda answer=answer: asked(answer), ['water_measurements'], what)


class WaitingPageTests(ReadAnew, WaterTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        for unit in (self.t1, self.t2):
            self.stock(unit)
        self.list = f"{reverse('farm:water')}?view=waiting&site={self.bergen.pk}"

    def look(self, address, look):
        page = unescape(self.client.get(f'{address}&ui={look}').content.decode())
        return re.sub(r'\\u([0-9a-f]{4})', lambda found: chr(int(found[1], 16)), page)         # the island's JSON, as it is read

    def test_the_list_leads_into_the_sample_form_and_back(self):
        self.sample(self.t2, hours=0, temperature_c=8, oxygen_mg_l=9)
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                here = f'{self.list}&ui={look}'
                page = self.look(self.list, look)
                self.assertIn('Temp. (°C): none in the last year', page)
                self.assertIn('Temp. (°C) every day, O₂ (mg/L) every day.', page)
                form = f"{reverse('farm:water_record')}?{urlencode({'next': here, 'point': self.mid1.pk})}"
                self.assertIn(form, page)
                self.assertNotIn(f'point={self.mid2.pk}', page)                         # sampled today
                opened = self.client.get(form)
                self.assertEqual((opened.context['point'], opened.context['back_url']), (self.mid1, here))

    def test_none_waits_and_no_interval_is_said(self):
        for unit in (self.t1, self.t2):
            self.sample(unit, hours=0, temperature_c=8, oxygen_mg_l=9)
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                self.assertIn('No unit waits for a sample today.', self.look(self.list, look))
        WaterFreshness.objects.update(sample_days=None)
        freshness.forget()
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                self.assertIn('No parameter has a sampling interval', self.look(self.list, look))

    def test_the_rounds_rows_say_what_they_wait_for(self):
        self.sample(self.t1, hours=0, temperature_c=8, oxygen_mg_l=9)
        rows = {row.point.owner.code: row.waits for row in self.client.get(
            f"{reverse('farm:water_round')}?site={self.bergen.pk}").context['rows']}
        self.assertEqual(rows, {'T-01': (), 'R1': (), 'T-02': ('Temp. (°C): none in the last year',
                                                              'O₂ (mg/L): none in the last year')})

    def test_a_reader_is_shown_the_list_without_the_button(self):
        reader = get_user_model().objects.create_user('leser', 'leser@example.com')
        reader.groups.add(role('Reader', 'view_watermeasurement'))
        self.client.force_login(reader)
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                page = self.look(self.list, look)
                self.assertIn('Temp. (°C): none in the last year', page)
                self.assertNotIn(reverse('farm:water_record'), page)


class IntervalFormTests(ReadAnew, WaterTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(get_user_model().objects.create_superuser('su', 'su@example.com', 'x'))

    def edit(self, code, **data):
        row = WaterFreshness.objects.get(parameter=code)
        response = self.client.post(reverse('farm:waterfreshness_edit', args=[row.pk]),
                                    {'version': row.version, 'fresh_hours': row.fresh_hours, **data})
        row.refresh_from_db()
        return response, row

    def test_the_farm_sets_and_empties_it_and_the_log_says_so(self):
        response, row = self.edit('ph', sample_days=7)
        self.assertEqual((response.status_code, row.sample_days), (302, 7))
        self.assertEqual(AuditLog.objects.get(entity_id=str(row.pk)).changes['Sampled every (days)'], [None, '7'])
        self.assertEqual(due.intervals()['ph'], 7)
        self.assertEqual(self.edit('ph', sample_days='')[1].sample_days, None)
        self.assertNotIn('ph', due.intervals())

    def test_nonsense_is_refused_and_a_worked_out_value_has_no_interval(self):
        for days in (0, 366):
            with self.subTest(days=days):
                self.assertEqual(self.edit('ph', sample_days=days)[0].status_code, 200)
        row = WaterFreshness.objects.get(parameter='nh3_n_mg_l')
        self.assertNotIn('sample_days', self.client.get(reverse('farm:waterfreshness_edit', args=[row.pk])).context['form'].fields)
