"""One rule for a place's readings (sensors/read.py `place_rows`, `order_of`, `now_of`): a reading belongs to where the
probe was at its time, and a place has one order of its probes. Every reader that turns channels into a place's figures is
asked: the chart in every window (its mean, lowest, highest, gaps, marks, notes and CSV), its "now", the Deffeyes trail,
the salted-water history of the alarms and Live values; for a probe moved, taken out, lifted, replaced or dead, a unit
with probes at two points, a backup, and a pH channel on another scale. All values are the test's own arithmetic."""
import csv
import io
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from alarms.sources import _probe_history
from farm.tests.helpers import point_of
from sensors import bindings, chart, read, trail
from sensors.models import Binding, Channel, ChannelState, Device

from . import make_channel, make_device
from .test_read import ReadCase, insert

H, M = timedelta(hours=1), timedelta(minutes=1)
D = timedelta(days=1)


def every(start, end, value, step=10 * M):
    found, at = [], start
    while at < end:
        found.append((at, value))
        at += step
    return found


class PlaceCase(ReadCase):
    """T-01's middle point holds the case's temperature probe since 1 October 2026; the readings are of the days before the
    test's own now, so every window of the page (5 h to a year) can be asked."""

    def setUp(self):
        self.now = timezone.now().replace(minute=30, second=0, microsecond=0)
        self.day = (self.now - 5 * D).replace(hour=0, minute=0)
        Binding.objects.filter(channel=self.temp).delete()
        bindings.move(self.user, self.temp, self.now - 100 * D, point=self.mid1)

    def another(self, code='P2', quantity='temperature_c', **fields):
        return make_channel(make_device(self.connection, self.format, self.site, code=code), quantity, code=f'{code}-T', **fields)

    def state(self, channel, value, at):
        ChannelState.objects.update_or_create(channel_no=channel.channel_no, defaults={
            'last_value': value, 'last_value_ts': at, 'last_good_at': at, 'last_seen_at': at})

    def drawn(self, days, target=None, quantity='temperature_c'):
        return read.series(target or self.t1, quantity, self.now - timedelta(days=days), self.now, now=self.now)

    def day_of(self, moment, days=365):
        return next(bucket for bucket in self.drawn(days).buckets if bucket.start <= moment < bucket.end)

    def signed_in(self):
        self.client.force_login(get_user_model().objects.create_superuser('su', 'su@example.com', 'x'))

    def page(self, **query):
        return self.client.get(reverse('sensors:chart_data'), {
            'target': f'unit:{self.t1.pk}', 'quantity': 'temperature_c', 'range': '24h', **query}).json()


class NowTests(PlaceCase):
    """MON-1: what a chart calls "now" was measured at its place."""

    def setUp(self):
        super().setUp()
        self.signed_in()
        self.just = timezone.now() - timedelta(seconds=10)

    def test_a_probe_moved_away_gives_the_old_place_no_now(self):
        at = self.now - 2 * H
        insert(self.temp.channel_no, every(self.now - 20 * H, at, 9.0) + every(at, self.now, 15.0))
        bindings.move(self.user, self.temp, at, point=self.mid2)
        self.state(self.temp, 15.0, self.just)
        body = self.page(compare=f'unit:{self.t2.pk}')
        self.assertEqual(max(body['chart']['buckets']['max']), 9.0)
        self.assertIsNone(body['now'])                                     # "Nothing is bound here now."
        self.assertEqual((body['compare']['now']['value'], body['compare']['now']['fresh']), (15.0, True))

    def test_a_probe_out_of_the_water_gives_its_place_no_now(self):
        insert(self.temp.channel_no, every(self.now - 20 * H, self.now, 9.0))
        bindings.unbind(self.user, self.temp, self.now - 2 * H)
        self.state(self.temp, 21.0, self.just)
        self.assertIsNone(self.page()['now'])

    def test_a_new_probe_that_has_not_sent_has_no_value_never_the_old_ones(self):
        new, at = self.another(), self.now - H
        insert(self.temp.channel_no, every(self.now - 20 * H, self.now, 9.0))
        bindings.move(self.user, self.temp, at, point=self.mid2)
        bindings.move(self.user, new, at, point=self.mid1)
        self.state(self.temp, 9.9, self.just)
        self.assertEqual(self.page()['now'], {'value': None, 'at': None, 'fresh': False, 'channel': new.channel_no})
        # a value it measured before it came here is not this place's either
        self.state(new, 21.0, at - M)
        self.assertIsNone(self.page()['now']['value'])

    def test_the_first_fresh_probe_speaks_else_the_newest_value(self):
        backup, drain = self.another('P2'), self.another('P3')
        bindings.move(self.user, backup, self.now - 30 * H, role=Binding.Role.BACKUP, point=self.mid1)
        bindings.move(self.user, drain, self.now - 40 * H, point=point_of(self.t1, 'bottom_drain'))
        for channel, value in ((self.temp, 9.0), (backup, 8.0), (drain, 7.0)):
            self.state(channel, value, self.just)
        now = timezone.now()
        self.assertEqual(read.now_of(self.t1, 'temperature_c', now).value, 9.0)        # the middle's primary
        self.state(self.temp, 9.0, now - 3 * H)
        self.assertEqual(read.now_of(self.t1, 'temperature_c', now).value, 8.0)        # its backup
        self.state(backup, 8.0, now - 2 * H)
        self.assertEqual(read.now_of(self.t1, 'temperature_c', now).value, 7.0)        # the drain
        self.state(drain, 7.0, now - 4 * H)
        stale = read.now_of(self.t1, 'temperature_c', now)
        self.assertEqual((stale.value, stale.fresh), (8.0, False))                      # none fresh: the newest, said stale
        Channel.objects.filter(pk=backup.pk).update(state='maintenance')               # in maintenance: used nowhere
        self.assertEqual(read.now_of(self.t1, 'temperature_c', now).value, 9.0)


class TwoPointsTests(PlaceCase):
    """MON-2: a unit's line is the same point in every window, the middle first, and what the others measured is said."""

    def two(self, middle_days, drain_days):
        drain = self.another()
        bindings.unbind(self.user, self.temp, self.now - 60 * D)
        bindings.move(self.user, self.temp, self.now - middle_days * D, point=self.mid1)
        bindings.move(self.user, drain, self.now - drain_days * D, point=point_of(self.t1, 'bottom_drain'))
        insert(self.temp.channel_no, every(self.now - 40 * D, self.now, 9.0, 20 * M))
        insert(drain.channel_no, every(self.now - 40 * D, self.now - 10 * D, 4.2, 20 * M)
               + every(self.now - 10 * D, self.now, 4.0, 20 * M))
        return drain

    def the_middle_in_every_window(self, middle):
        for days in (0.2, 1, 7, 9):
            found = self.drawn(days)
            self.assertEqual({bucket.channel_no for bucket in found.buckets}, {self.temp.channel_no}, days)
            self.assertIn('Drawn: Middle. Also measured, not drawn: Bottom drain, 4.0 °C.', chart.notes(found))
        for days in (30, 365):                                                          # the middle wherever it was
            for bucket in self.drawn(days).buckets:
                if bucket.start >= self.now - middle * D:
                    self.assertEqual(set(bucket.channels), {self.temp.channel_no}, days)

    def test_the_middle_is_drawn_in_every_window_when_it_was_bound_first(self):
        self.two(20, 10)
        self.the_middle_in_every_window(20)

    def test_the_middle_is_drawn_in_every_window_when_the_drain_was_bound_first(self):
        self.two(10, 20)
        self.the_middle_in_every_window(10)

    def test_what_was_left_out_is_said_with_its_lowest_and_highest(self):
        self.two(30, 30)
        found = self.drawn(20)
        self.assertEqual(chart.notes(found)[0], 'Drawn: Middle. Also measured, not drawn: Bottom drain, 4.0 °C to 4.2 °C.')
        self.assertFalse(any(bucket.other for bucket in found.buckets))

    def test_a_backup_beside_its_primary_is_no_other_place(self):
        backup = self.another()
        bindings.move(self.user, backup, self.now - 30 * H, role=Binding.Role.BACKUP, point=self.mid1)
        for channel, value in ((self.temp, 9.0), (backup, 8.0)):
            insert(channel.channel_no, every(self.now - 20 * H, self.now, value))
        self.assertFalse([note for note in chart.notes(self.drawn(1)) if 'Also measured' in note])

    def test_the_drain_fills_where_the_middle_is_silent_and_is_marked(self):
        drain = self.another()
        bindings.move(self.user, drain, self.now - 30 * D, point=point_of(self.t1, 'bottom_drain'))
        insert(self.temp.channel_no, every(self.now - 10 * H, self.now - 5 * H, 9.0))
        insert(drain.channel_no, every(self.now - 10 * H, self.now, 4.0))
        found = chart.data(self.drawn(1), 'T-01')
        silent = int((self.now - 5 * H).timestamp())
        self.assertEqual(found['buckets']['other'], [start >= silent for start in found['buckets']['start']])
        self.assertEqual(found['other_text'], 'From another point, the backup or the system’s channel')
        self.assertIn('Drawn: Middle, Bottom drain. Also measured, not drawn: Bottom drain, 4.0 °C.', found['notes'])

    def test_the_trails_hour_is_the_middles(self):
        self.two(30, 20)
        end = self.now.replace(minute=0)
        means = trail.hourly_means(self.t1, read.tiers(self.t1)[0][0], 'temperature_c', end - 6 * H, end)
        self.assertEqual([mean for mean, *_rest in means.values()], [9.0] * 6)


class ChangeOfProbeTests(PlaceCase):
    """MON-3: every reading of a bucket counts, whichever probe or stay it is from."""

    def test_a_probe_replaced_during_a_day_keeps_the_days_low(self):
        new, cut = self.another(), self.day + 6 * H + 20 * M
        Channel.objects.update(fresh_heartbeats=20)                                    # 20 min: readings come every 10
        insert(self.temp.channel_no, every(self.day - 2 * D, self.day + D, 10.0))
        insert(new.channel_no, every(self.day, self.day + 3 * D, 3.0))
        bindings.unbind(self.user, self.temp, cut)
        bindings.move(self.user, new, cut, point=self.mid1)
        day = self.day_of(self.day)
        self.assertEqual((day.n, day.vmin, day.vmax), (144, 3.0, 10.0))
        self.assertEqual(day.channels, (self.temp.channel_no, new.channel_no))
        self.assertAlmostEqual(day.avg, (38 * 10 + 106 * 3) / 144, places=9)
        hours = self.day_of(cut, 30)                                                   # 3 h buckets: 06:00 to 09:00
        self.assertEqual((hours.end - hours.start, hours.n, hours.vmin, hours.vmax), (3 * H, 18, 3.0, 10.0))
        half = self.day_of(cut, 7)                                                     # half an hour: 06:00 to 06:30
        self.assertEqual((half.end - half.start, half.n, half.vmin, half.vmax), (30 * M, 3, 3.0, 10.0))
        self.assertEqual([gap for gap in self.drawn(30).gaps if gap[0] > self.day - D and gap[1] < self.day + 2 * D], [])

    def test_a_probe_lifted_for_an_hour_keeps_the_rest_of_the_day(self):
        up, down = self.day + 6 * H, self.day + 7 * H
        insert(self.temp.channel_no, every(self.day, up, 10.0) + every(up, down, 21.0) + every(down, self.day + D, 3.0))
        bindings.unbind(self.user, self.temp, up)
        bindings.move(self.user, self.temp, down, point=self.mid1)
        day = self.day_of(self.day)
        self.assertEqual((day.n, day.vmin, day.vmax), (138, 3.0, 10.0))                 # never the air's 21.0

    def test_a_dead_primarys_day_goes_on_with_its_backup(self):
        backup = self.another()
        bindings.move(self.user, backup, self.day - 9 * D, role=Binding.Role.BACKUP, point=self.mid1)
        insert(self.temp.channel_no, every(self.day, self.day + 6 * H, 10.0))
        insert(backup.channel_no, every(self.day, self.day + D, 3.0))
        day = self.day_of(self.day)
        self.assertEqual((day.n, day.vmin, day.vmax), (144, 3.0, 10.0))
        self.assertTrue(day.other)
        self.assertAlmostEqual(day.avg, (36 * 10 + 108 * 3) / 144, places=9)

    def test_the_csv_names_every_probe_of_a_bucket(self):
        backup = self.another()
        bindings.move(self.user, backup, self.day - 9 * D, role=Binding.Role.BACKUP, point=self.mid1)
        insert(self.temp.channel_no, every(self.day, self.day + 6 * H, 10.0))
        insert(backup.channel_no, every(self.day, self.day + 2 * D, 3.0))
        self.signed_in()
        answer = self.client.get(reverse('sensors:chart_csv'), {
            'target': f'unit:{self.t1.pk}', 'quantity': 'temperature_c', 'range': '1y'})
        rows = [(row['messages'], row['lowest'], row['channel'], row['role'], row['source'])
                for row in csv.DictReader(io.StringIO(answer.content.decode()))]
        self.assertEqual(rows, [('144', '3.0', f'{self.temp.channel_no}+{backup.channel_no}', 'primary+backup', 'sensor'),
                                ('144', '3.0', str(backup.channel_no), 'backup', 'sensor')])

    def test_two_ph_scales_are_never_one_mean(self):
        nbs, total = self.another('P2', 'ph'), self.another('P3', 'ph')
        Channel.objects.filter(pk=total.pk).update(ph_scale='total')
        cut = self.day + 18 * H
        bindings.move(self.user, nbs, self.day - 9 * D, point=self.mid1)
        bindings.unbind(self.user, nbs, cut)
        bindings.move(self.user, total, cut, point=self.mid1)
        insert(nbs.channel_no, every(self.day, cut, 8.2))
        insert(total.channel_no, every(cut, self.day + 2 * D, 8.0))
        found = self.drawn(365, quantity='ph')
        self.assertEqual([(bucket.vmin, bucket.vmax) for bucket in found.buckets], [(8.2, 8.2), (8.0, 8.0)])
        self.assertIn('Drawn: Middle, Middle (total scale). Also measured, not drawn: Middle (total scale), 8.00 pH.',
                      chart.notes(found))

    def test_the_salted_history_and_the_trail_count_the_hour_of_a_change_whole(self):
        old, new = (self.another(code, 'conductivity_25_us_cm') for code in ('C1', 'C2'))
        hour = self.day + 6 * H
        cut = hour + 10 * M
        bindings.move(self.user, old, hour - 3 * H, point=self.mid1)
        bindings.unbind(self.user, old, cut)
        bindings.move(self.user, new, cut, point=self.mid1)
        insert(old.channel_no, every(hour - 3 * H, cut, 300.0, M))
        insert(new.channel_no, every(cut, hour + 3 * H, 9000.0, M))
        wanted = [300, 300, 300, (10 * 300 + 50 * 9000) / 60, 9000, 9000]
        with CaptureQueriesContext(connection, ) as queries:
            history = _probe_history([self.t1, self.t2], hour - 3 * H, hour + 3 * H)
        self.assertEqual(list(history[self.t1.pk].values()), wanted)
        self.assertEqual(history[self.t2.pk], {})
        self.assertEqual(len([query for query in queries if 'sensors_rollup_1h' in query['sql']]), 1)
        means = trail.hourly_means(self.t1, read.tiers(self.t1)[0][0], 'conductivity_25_us_cm', hour - 3 * H, hour + 3 * H)
        self.assertEqual([mean for mean, *_rest in means.values()], wanted)


class LiveValuesTests(PlaceCase):
    """MON-C4: Live values says nothing beside a place that was not measured there."""

    def test_a_value_from_before_the_move_is_not_shown_beside_the_new_place(self):
        self.signed_in()
        now = timezone.now()
        self.state(self.temp, 15.8, now - timedelta(seconds=40))
        bindings.move(self.user, self.temp, now - timedelta(seconds=10), point=self.mid2)
        for look in ('classic', 'next'):
            with self.subTest(look=look):
                page = self.client.get(reverse('sensors:live'), {'ui': look})
                self.assertContains(page, 'Nothing measured here yet')
                self.assertNotContains(page, '15.8')
        self.state(self.temp, 14.1, now)
        self.assertContains(self.client.get(reverse('sensors:live')), '14.1')


class GapTests(ReadCase):
    """MON-C3: a gap is counted from the freshness and one interval of the device."""

    def test_messages_that_came_in_time_shade_nothing(self):
        """Stored on change, a message every 7 s, fresh for one heartbeat of 60 s: a row every 63 s, and none was missed."""
        Channel.objects.filter(pk=self.temp.pk).update(fresh_heartbeats=1)
        Device.objects.filter(pk=self.device.pk).update(expected_interval_s=7)
        begin = self.start + timedelta(days=5)
        insert(self.temp.channel_no, [(begin + timedelta(seconds=63 * n), 9.0) for n in range(120)])
        end = begin + timedelta(seconds=63 * 120)
        self.assertEqual(read.series(self.t1, 'temperature_c', begin, end, now=end, max_points=2000).gaps, [])
        later = end + timedelta(seconds=68 - 63 + 60)                              # the next one never came
        found = read.series(self.t1, 'temperature_c', begin, later, now=later, max_points=2000)
        self.assertEqual(found.gaps, [(begin + timedelta(seconds=63 * 119), later)])
