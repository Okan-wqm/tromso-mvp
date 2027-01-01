"""A probe in a tank is a standing fact of it, and a confidential trial takes it from nobody on the days the tank is open
(sensors/sealing.py): its binding, its channel, its rule and its values of the days before and after are the farm's as if
there were no trial. What it measured on the trial's days is for the trial's people alone, ever: no value, lowest or
highest, last value, calibration or message of then reaches anybody else, and every page, chart, table and file says so in
words over that time (sensors/withheld.py, farm/water/unshown.py)."""
import csv
import io
from datetime import UTC, datetime, time, timedelta

from django.core.exceptions import ValidationError
from django.db import connection
from django.urls import reverse
from django.utils import timezone

from core import sealing
from farm import withdrawal_gate
from farm.models import WaterMeasurement
from farm.models.site import zone_of
from farm.tests.helpers import may_record, point_of, role
from farm.water import read as water_read
from sensors import bindings, heard, read, rehearsal, withheld
from sensors.models import (AlarmRule, Binding, Calibration, Channel, ChannelState, DeadLetter, Device, DeviceState)
from sensors.tests import make_channel

from . import world
from .test_standing_rows import StandingCase

WORDS = 'Not shown: confidential work'
FARMS, TRIALS = 11.0, 17.77                # what the probe measures on the tank's open days, and on the trial's
RIGHTS = ('view_channel', 'change_channel', 'view_binding', 'add_binding', 'change_binding', 'delete_binding', 'view_alarmrule',
          'change_alarmrule', 'view_reading', 'view_device', 'change_device', 'view_deadletter', 'view_watermeasurement')


class ProbeCase(StandingCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.midnight = datetime.combine(cls.today, time(), zone_of(cls.site)).astimezone(UTC)
        cls.point = point_of(cls.standing_tank)
        cls.probe = make_channel(cls.device, code='T07-TEMP', name='Tank seven temperature')
        cls.binding = Binding.objects.create(channel=cls.probe, role='primary', point=cls.point, valid_from=cls.at(-40))
        cls.rule = AlarmRule.objects.create(channel=cls.probe, kind='no_data', severity='warning')
        keeps = role('Keeps the probes', *RIGHTS)
        for person in (cls.lead, cls.researcher):
            person.groups.add(keeps)
            may_record(person, *RIGHTS)

    @classmethod
    def at(cls, days, hours=0):
        """The start of the day that many days from today on the site's clock, and hours after it."""
        day = datetime.combine(cls.today + timedelta(days=days), time(), zone_of(cls.site))
        return day.astimezone(UTC) + timedelta(hours=hours)

    def store(self, rows, channel=None):
        """(time, value[, n, sum, lowest, highest]) rows, and the channel's state after the last of them."""
        number = (channel or self.probe).channel_no
        with connection.cursor() as cursor:
            cursor.executemany('INSERT INTO sensors_reading (channel_no, ts, value, n, run_sum, run_min, run_max) '
                               'VALUES (%s, %s, %s, %s, %s, %s, %s)',
                               [(number, *row, *(1, None, None, None)[len(row) - 2:]) for row in rows])
        at, value = rows[-1][:2]
        ChannelState.objects.update_or_create(channel_no=number, defaults={
            'last_value': value, 'last_value_ts': at, 'last_good_at': at, 'last_seen_at': at, 'last_quality': 0,
            'anchor_ts': at, 'anchor_value': value, 'anchor_quality': 0, 'high_ts': at})

    def measured(self, first, last, until=0):
        """A value an hour for twenty days up to the day `until`: the trial's on its days; the first one after them closes a
        run that began inside (twenty values of the trial's last minutes it alone tells of)."""
        rows = []
        for hour in range(-20 * 24, until * 24):
            at = self.midnight + timedelta(hours=hour)
            inside = self.at(first) <= at < self.at(last + 1)
            rows.append((at, TRIALS if inside else FARMS))
        after = self.at(last + 1)
        rows = [(at, value, 20, value + 19 * TRIALS, FARMS, TRIALS) if at == after else (at, value) for at, value in rows]
        self.store(rows)

    def get(self, name, query=None, user=None, args=(), **headers):
        self.client.force_login(user or self.researcher)
        return self.client.get(reverse(name, args=args), query or {}, **headers)

    def hides(self, text):
        """No value of the trial's in a page's text, as any page writes it."""
        for figure in ('17.77', '17,77', '17.8', '17,8'):
            self.assertNotIn(figure, text)


class BindingTests(ProbeCase):
    """Who reads the binding, its channel and its rule, and when."""

    def found(self, user=None):
        with sealing.as_viewer(user or self.researcher):
            return (Binding.objects.filter(pk=self.binding.pk).exists(), Channel.objects.filter(pk=self.probe.pk).exists(),
                    AlarmRule.objects.filter(pk=self.rule.pk).exists())

    def assertPages(self, there):
        for name, pk in (('sensors:channel_edit', self.probe.pk), ('sensors:alarmrule_edit', self.rule.pk),
                         ('sensors:binding_edit', self.binding.pk)):
            for look in ('classic', 'next'):
                with self.subTest(name, look=look):
                    self.assertEqual(self.get(name, {'ui': look}, args=[pk]).status_code, 200 if there else 404)

    def test_they_are_the_farms_before_a_trial_and_after_it_and_gone_with_the_tank_during_it(self):
        for first, last, there in ((3, 9, True), (-2, 2, False), (-10, -4, True)):
            with self.taken_back(first=first, last=last):
                self.trial(first, last)
                self.assertEqual(self.found(), (there,) * 3)
                self.assertEqual(self.found(self.lead), (True,) * 3)
                self.assertPages(there)

    def test_a_farm_without_confidential_work_asks_nothing_for_it(self):
        with sealing.as_viewer(self.researcher):
            self.assertTrue(self.probe.bindings.exists())           # a page's first read asks who is looking
            with self.assertNumQueries(0):
                self.assertEqual((withheld.times(), withheld.said(self.probe)), ({}, ''))

    def test_a_probe_of_the_trials_own_stays_its_own(self):
        own = make_channel(self.device, code='XQZ-TEMP', name='XQZ temperature')
        Binding.objects.create(channel=own, role='backup', point=self.point, valid_from=self.at(-10, 5), valid_to=self.at(-4, 5))
        AlarmRule.objects.create(channel=own, kind='no_data', severity='warning')
        self.trial(-10, -4)
        with sealing.as_viewer(self.researcher):
            self.assertFalse(Channel.objects.filter(pk=own.pk).exists())
            self.assertFalse(Binding.objects.filter(channel=own).exists())
            self.assertFalse(AlarmRule.objects.filter(channel=own).exists())
        for look in ('classic', 'next'):
            for name in ('sensors:channel_list', 'sensors:binding_list', 'sensors:live'):
                response = self.get(name, {'ui': look})
                self.assertEqual(response.status_code, 200)
                self.assertNotIn('XQZ', world.page_text(response))

    def test_a_probe_lent_to_the_trial_keeps_its_other_days(self):
        """Two days of the trial's in a tank it was brought to, then back: a start and an end inside are said in words."""
        lent = make_channel(self.device, code='LENT', name='Lent temperature')
        before = Binding.objects.create(channel=lent, role='primary', point=point_of(self.open_tank), valid_from=self.at(-40),
                                        valid_to=self.at(-9))
        inside = Binding.objects.create(channel=lent, role='backup', point=self.point, valid_from=self.at(-9),
                                        valid_to=self.at(-6))
        Binding.objects.create(channel=lent, role='primary', point=point_of(self.open_tank), valid_from=self.at(-6))
        self.trial(-10, -4)
        self.store([(self.at(-12), FARMS), (self.at(-8), TRIALS), (self.at(-5), FARMS), (self.at(-1), FARMS)], lent)
        with sealing.as_viewer(self.researcher):
            self.assertFalse(Binding.objects.filter(pk=inside.pk).exists())
            self.assertEqual(withheld.times()[lent.channel_no], [(self.at(-9), self.at(-6))])
            self.assertFalse(Binding.objects.get(pk=before.pk).withheld)     # its own days are the open tank's
            self.assertEqual([value for _at, value in self.values(lent)], [FARMS] * 3)
        self.assertEqual([value for _at, value in self.values(lent)], [FARMS, TRIALS, FARMS, FARMS])

    def values(self, channel):
        found = [read.value_at(channel.channel_no, self.at(day, 1)) for day in (-12, -8, -5, -1)]
        return [each for each in found if each is not None]

    def test_a_start_inside_the_trial_is_said_in_words(self):
        late = make_channel(self.device, code='T07-LATE', name='Later temperature')
        Binding.objects.create(channel=late, role='backup', point=self.point, valid_from=self.at(-7, 3))
        self.trial(-10, -4)
        for look in ('classic', 'next'):
            with self.subTest(look):
                page = world.page_text(self.get('sensors:binding_list', {'ui': look}))
                self.assertIn('T07-LATE', page)
                self.assertIn('start not shown', page)
                self.assertNotIn(f'{timezone.localtime(self.at(-7, 3), zone_of(self.site)):%d.%m.%Y %H:%M}', page)


class ReadingTests(ProbeCase):
    """What the probe measured in the trial, after it: every reader of it, for who is told of it and who is not."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        world.build_standing_trial(cls, cls.today - timedelta(days=10), cls.today - timedelta(days=4))

    def setUp(self):
        self.measured(-10, -4)
        self.begins, self.ends = self.at(-10), self.at(-3)

    def window(self, **changes):
        def wall(moment):
            return f'{timezone.localtime(moment, zone_of(self.site)):%Y-%m-%dT%H:%M}'
        return {'target': f'point:{self.point.pk}', 'quantity': 'temperature_c', 'start': wall(self.at(-15)),
                'end': wall(self.at(0)), **changes}

    def test_a_chart_draws_the_farms_days_and_says_the_rest_in_words(self):
        answer = self.get('sensors:charts', self.window(ui='next'))
        self.assertEqual(answer.status_code, 200)
        drawn = answer.context['props']['chart']
        self.hides(world.page_text(answer))
        self.assertEqual(drawn['withheld'], [[int(self.begins.timestamp()), int(self.ends.timestamp())]])
        self.assertEqual(drawn['withheld_text'], WORDS)
        self.assertTrue(all(end <= self.begins.timestamp() or start >= self.ends.timestamp() for start, end in drawn['gaps']))
        self.assertEqual(set(drawn['buckets']['max']) | set(drawn['buckets']['min']), {FARMS})
        self.assertTrue(all(end <= self.begins.timestamp() or start >= self.ends.timestamp()
                            for start, end in zip(drawn['buckets']['start'], drawn['buckets']['end'])))
        # the run that began inside counts as the one value its row was stored with
        after = drawn['buckets']['start'].index(int(self.ends.timestamp()))
        self.assertEqual(drawn['buckets']['max'][after], FARMS)
        for look in ('classic', 'next'):
            with self.subTest(look):
                page = world.page_text(self.get('sensors:charts', self.window(ui=look)))
                self.hides(page)
                self.assertIn(WORDS, page)
        seen = self.get('sensors:charts', self.window(ui='next'), user=self.lead).context['props']['chart']
        self.assertEqual((max(seen['buckets']['max']), 'withheld' in seen), (TRIALS, False))

    def test_the_farms_days_are_drawn_as_without_a_trial(self):
        with sealing.as_viewer(self.researcher):
            found = read.series(self.point, 'temperature_c', self.at(-15), self.at(0))
        plain = read.series(self.point, 'temperature_c', self.at(-15), self.at(0))      # as the system

        def drawn(buckets):
            return [(each.start, each.end, each.n, each.avg, each.vmin, each.vmax) for each in buckets]
        outside = [bucket for bucket in plain.buckets if bucket.end <= self.begins or bucket.start > self.ends]
        self.assertTrue(outside)
        self.assertEqual(drawn(bucket for bucket in found.buckets if bucket.start != self.ends), drawn(outside))

    def test_the_file_says_it_too(self):
        text = world.page_text(self.get('sensors:chart_csv', self.window()))
        self.hides(text)
        rows = list(csv.reader(io.StringIO(text)))
        said = [row for row in rows if WORDS in row]
        self.assertEqual([tuple(datetime.fromisoformat(cell) for cell in row[:2]) for row in said], [(self.begins, self.ends)])
        self.assertIn('17.77', world.page_text(self.get('sensors:chart_csv', self.window(), user=self.lead)))

    def test_the_tanks_water_history_says_it_over_its_charts(self):
        query = {'ui': 'next', 'start': self.window()['start'], 'end': self.window()['end']}
        answer = self.get('farm:tank_water', query, args=[self.standing_tank.pk])
        self.assertEqual(answer.status_code, 200)
        self.hides(world.page_text(answer))
        (place,) = answer.context['props']['places']
        self.assertTrue(place['withheld'].startswith(WORDS))
        self.assertTrue(place['charts'][0]['withheld'])
        self.assertNotIn('withheld', self.get('farm:tank_water', query, args=[self.standing_tank.pk], user=self.lead)
                         .context['props']['places'][0])

    def test_a_past_moment_inside_has_no_value_and_none_before_it_stands_for_it(self):
        number = self.probe.channel_no
        with sealing.as_viewer(self.researcher):
            for moment in (self.begins, self.begins + timedelta(hours=1), self.ends - withheld.INSTANT):
                self.assertIsNone(read.value_at(number, moment))
            self.assertEqual(read.value_at(number, self.begins - withheld.INSTANT)[1], FARMS)
            self.assertEqual(read.value_at(number, self.ends)[1], FARMS)
            water = water_read.latest([self.point], at=self.at(-6))[self.point.pk]
            self.assertIsNone(water.get('temperature_c'))
        self.assertEqual(read.value_at(number, self.at(-6, 1))[1], TRIALS)

    def test_a_last_value_of_the_trials_is_said_in_words_until_the_probe_sends_again(self):
        ChannelState.objects.filter(channel_no=self.probe.channel_no).delete()
        with connection.cursor() as cursor:
            cursor.execute('DELETE FROM sensors_reading WHERE channel_no = %s AND ts >= %s', [self.probe.channel_no, self.ends])
        last = self.ends - timedelta(hours=1)
        ChannelState.objects.create(channel_no=self.probe.channel_no, last_value=TRIALS, last_value_ts=last, last_good_at=last,
                                    last_seen_at=last, anchor_ts=last, anchor_value=TRIALS, run_n=3, run_sum=3 * TRIALS,
                                    run_min=TRIALS, run_max=TRIALS)
        DeviceState.objects.update_or_create(device_id=self.device.pk, defaults={'last_message_at': last})
        for look in ('classic', 'next'):
            for name, args in (('sensors:live', ()), ('sensors:device_edit', (self.device.pk,))):
                with self.subTest(name, look=look):
                    page = world.page_text(self.get(name, {'ui': look}, args=args))
                    self.hides(page)
                    self.assertIn(WORDS, page)
        with sealing.as_viewer(self.researcher):
            rows = heard.said(Device.objects.get(pk=self.device.pk), self.researcher, timezone.now())['rows']
            self.assertIn(WORDS, [row['state'][1] if isinstance(row['state'], tuple) else row['state'] for row in rows])
            self.assertEqual(read.latest([self.probe.channel_no])[self.probe.channel_no].value, None)

    def test_a_rule_tried_on_those_days_says_so_and_finds_nothing_of_them(self):
        rule = AlarmRule(channel=self.probe, kind='high', threshold=15, severity='warning')
        until, spans = self.at(-2), (timedelta(days=13),)
        plain = rehearsal.rehearse(rule, until, timedelta(0), spans=spans)
        self.assertTrue(plain.played[0].openings)              # above it from the trial's first hour to its last
        with sealing.as_viewer(self.researcher):
            found = rehearsal.rehearse(rule, until, timedelta(0), spans=spans)
        self.assertEqual((found.played[0].openings, bool(found.played[0].withheld)), ([], True))

    def test_a_calibration_of_the_trials_is_not_listed_and_the_page_says_what_time_is_not_shown(self):
        Calibration.objects.create(channel=self.probe, valid_from=self.at(-20), gain=1.01)
        inside = Calibration.objects.create(channel=self.probe, valid_from=self.at(-6), gain=1.777)
        Channel.objects.filter(pk=self.probe.pk).update(calibrate_every_days=90)
        with sealing.as_viewer(self.researcher):
            self.assertEqual(Calibration.objects.filter(pk=inside.pk).count(), 0)
            self.assertEqual(self.probe.calibrations.count(), 1)
        self.assertEqual(sealing.works_of(Calibration, [inside.pk])[str(inside.pk)] != set(), True)
        for look in ('classic', 'next'):
            with self.subTest(look):
                page = world.page_text(self.get('sensors:channel_edit', {'ui': look}, args=[self.probe.pk]))
                self.assertNotIn('1.777', page)
                self.assertIn(WORDS, page)
                self.assertIn('1.777', world.page_text(
                    self.get('sensors:channel_edit', {'ui': look}, args=[self.probe.pk], user=self.lead)))

    def test_a_refused_message_of_then_is_kept_from_them(self):
        letter = DeadLetter.objects.create(
            connection_id=self.device.connection_id, device_id=self.device.pk, topic=self.device.topic, reason='not_json',
            payload_sha256='a' * 64, payload=b'{"temperature_c": 17.77', payload_len=23, first_at=self.at(-6), last_at=self.at(-6))
        for look in ('classic', 'next'):
            page = world.page_text(self.get('sensors:dead_letters', {'ui': look}))
            self.hides(page)
            self.assertIn(WORDS, page)
        self.assertEqual(self.get('sensors:dead_letter_payload', args=[letter.pk]).status_code, 404)
        self.assertEqual(self.get('sensors:dead_letter_payload', args=[letter.pk], user=self.lead).status_code, 200)

    @withdrawal_gate.opened('test fixture: a sample written straight in the database')
    def test_the_samples_table_and_its_file_say_it(self):
        WaterMeasurement.objects.create(point=self.point, measured_at=self.at(-6, 9), source='manual', temperature_c='17.77',
                                        notes='XQZ sample')
        WaterMeasurement.objects.create(point=self.point, measured_at=self.at(-12, 9), source='manual', temperature_c='11')
        query = {'view': 'history', 'unit': str(self.standing_tank.pk), 'from': str(self.today - timedelta(days=15))}
        for look in ('classic', 'next'):
            with self.subTest(look):
                page = world.page_text(self.get('farm:water', {**query, 'ui': look}))
                self.hides(page)
                self.assertIn(WORDS, page)
        text = world.page_text(self.get('farm:water', {**query, 'format': 'csv'}))
        self.hides(text)
        self.assertIn(WORDS, text)
        self.assertNotIn(WORDS, world.page_text(self.get('farm:water', {**query, 'format': 'csv'}, user=self.lead)))


class WriteTests(ProbeCase):
    """Where the channel was on the trial's days is changed by nobody who may not read them: a change would take the trial's
    values from its tank, or give them to a place where everybody reads them."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        world.build_standing_trial(cls, cls.today - timedelta(days=10), cls.today - timedelta(days=4))

    def refusal(self, user, at):
        other = point_of(self.open_tank)
        try:
            with sealing.as_viewer(user):
                bindings.move(user, self.probe, point=other, at=at, role='backup')
        except ValidationError as error:
            return ' '.join(error.messages)
        return ''

    def test_a_move_dated_into_the_trial_is_refused_to_who_may_not_read_it(self):
        self.assertIn('lies in confidential work', self.refusal(self.researcher, self.at(-6)))
        self.assertIn('lies in confidential work', self.refusal(self.researcher, self.at(-12)))
        self.assertEqual(Binding.objects.filter(channel=self.probe).count(), 1)
        self.assertEqual(self.refusal(self.researcher, self.at(-2)), '')
        self.assertEqual(Binding.objects.filter(channel=self.probe).count(), 2)

    def test_so_is_an_end_or_a_deletion(self):
        self.client.force_login(self.researcher)
        url = reverse('sensors:binding_edit', args=[self.binding.pk])
        form = self.client.get(url, headers={'X-Modal': '1'}).context['form']
        wall = timezone.localtime(self.at(-6), zone_of(self.site)).replace(tzinfo=None)
        answer = self.client.post(url, {**world.sent(form), 'valid_to': f'{wall:%Y-%m-%dT%H:%M}'}, headers={'X-Modal': '1'})
        self.assertIn('lies in confidential work', str(answer.context['form'].errors))
        self.client.post(reverse('sensors:binding_delete', args=[self.binding.pk]))
        self.binding.refresh_from_db()
        self.assertEqual((self.binding.valid_to, self.binding.is_deleted), (None, False))

    def test_a_trial_ahead_refuses_nothing_and_tells_nothing(self):
        world.build_standing_trial(self, self.today + timedelta(days=3), self.today + timedelta(days=9), tank=self.open_tank)
        self.assertEqual(self.refusal(self.researcher, self.at(-2)), '')
