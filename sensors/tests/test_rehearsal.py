"""What an alarm rule's form says the rule would have done on the last days (sensors/rehearsal.py, sensors/tryout.py): the
same events as the passes open and close over the same readings; named where that cannot be known; within a budget of
statements and of readings; nothing of a channel a confidential trial hides; nothing written."""
import random
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.island_props import props_of
from core.models import AuditLog
from core.testing import DialogPages, reads
from experiments.tests import world
from farm.models import System
from farm.tests.helpers import point_of, role
from sensors import alarms, bindings, rehearsal, tryout
from sensors.models import AlarmEvent, AlarmRule, AlarmRuleWatch, Binding, Channel, Reading
from sensors.quality import BAD_MASK

from . import make_channel
from .reduced import Ingest
from .test_alarms import AlarmCase

SWEEP = 15                                       # settings.ALARM_WORKER['sweep']
LENGTH = 900                                     # of a random scene, s: at some 150 passes
SEEDS = (6, 16, 17, 21, 29, 37)                 # of each kind, both reductions, moved and not


class Played(AlarmCase):
    """A probe's readings of the last hour or so, and the passes over them."""

    def setUp(self):
        AlarmRule.objects.filter(is_default=True).update(is_active=False, off_reason='not in this test')
        self.start = timezone.now().replace(microsecond=0) - timedelta(hours=3)
        self.channel_as()

    def at(self, second):
        return self.start + timedelta(seconds=second)

    def channel_as(self, **fields):
        Channel.objects.filter(pk=self.flow.pk).update(**{
            'reduction': 'all', 'heartbeat_s': 60, 'fresh_heartbeats': 1, **fields})
        self.flow.refresh_from_db()
        return self.flow

    def another(self, number):
        """One more channel of the quantity, on a system of its own."""
        channel = make_channel(self.device, 'flow_m3_h', code=f'FLOW-{number}', reduction='all')
        bindings.move(self.user, channel, self.at(-500), system=System.objects.create(
            name=f'Loop {number}', code=f'L{number}', site=self.site, production_department=self.hall))
        return channel

    def write(self, samples):
        """(second, value[, received]) each, as the ingest stores them."""
        ingest = Ingest(self.flow)
        for second, value, *received in samples:
            ingest.take(self.at(second), value, self.at(*received) if received else None)
        ingest.write(ingest.stored)
        return ingest

    def rehearsed(self, rule, until, delay=0, **given):
        found = rehearsal.rehearse(rule, self.at(until), timedelta(seconds=delay), **given)
        return found, [tuple(moment and round((moment - self.start).total_seconds())
                             for moment in (each.opened_at, each.closed_at)) for each in found.played[0].openings]

    def rule(self, **fields):
        return AlarmRule(**{'kind': 'high', 'severity': 'warning', 'channel': self.flow, 'threshold': 50, 'for_s': 0,
                            'hysteresis': 0, **fields})


class EqualTests(Played):
    """Random readings (gaps, resends, bad ones, a deadband, a move) and random rules: the passes themselves
    (alarms.evaluate) at every stored reading and every sweep, and the rehearsal of the same rule over the same time."""

    def scene(self, seed):
        r = random.Random(seed)
        kind = ('high', 'low', 'rate')[seed % 3]
        channel = {'reduction': r.choice(['all', 'all', 'deadband']), 'deadband': r.choice([1, 5]),
                   'heartbeat_s': r.choice([30, 60])}
        rule = {'kind': kind, 'severity': 'warning', 'for_s': r.choice([0, 20, 60, 120]), 'hysteresis': r.choice([0, 2, 8]),
                'threshold': r.choice([10, 20]) if kind == 'rate' else r.choice([40, 50, 60])}
        samples, second, level, gap = [], -200, 50.0, -1
        while second < LENGTH:
            if r.random() < 0.02:
                gap = second + r.choice([40, 100, 200])
            if r.random() < 0.1:
                level = r.choice([10, 30, 48, 50, 52, 60, 75, 90])
            message = (second, round(level + r.uniform(-2, 2), 2), 16 if r.random() < 0.02 else 0)
            if second >= gap:
                samples += [message] * (2 if r.random() < 0.05 else 1)                        # sent twice
            second += r.choice([5, 10, 10, 20])
        return channel, rule, r.choice([0, 30, 60]), samples, r.choice([None, 300, 500])

    def passes(self, rule, samples, moved, delay):
        """Every event the passes make of the rule, (opened, closed) each."""
        probe, ingest, rows = Ingest(self.flow), Ingest(self.flow), []
        times = {*range(0, LENGTH + 1, SWEEP), *([moved] if moved else [])}
        for second, value, quality in samples:
            times |= {round((row[0] - self.start).total_seconds()) for row in probe.take(
                self.at(second), value, quality=quality) if not row[3] & BAD_MASK}
        for second in sorted(each for each in times if 0 <= each <= LENGTH):
            while samples and samples[0][0] <= second:
                at, value, quality = samples.pop(0)
                rows += ingest.take(self.at(at), value, quality=quality)
            if ingest.high is not None:
                ingest.write(rows)
                rows = []
            if second == moved:
                bindings.move(self.user, self.flow, self.at(second), system=self.other)
            alarms.evaluate(self.at(second), off_delay=lambda severity: timedelta(seconds=delay))
        return list(AlarmEvent.objects.filter(rule=rule).order_by('opened_at').values_list('opened_at', 'closed_at'))

    def test_what_the_form_says_is_what_the_passes_do(self):
        self.other = System.objects.create(name='RAS 2', code='R2', site=self.site, production_department=self.hall)
        compared = 0
        for seed in SEEDS:
            with self.subTest(seed=seed), transaction.atomic():
                channel, asked, delay, samples, moved = self.scene(seed)
                self.channel_as(**channel)
                rule = AlarmRule.objects.create(channel=self.flow, **asked)
                events = self.passes(rule, samples, moved, delay)
                # slices of a minute: the stretches left out and read again are in these 15 minutes too
                with mock.patch.object(rehearsal, 'SLICE', timedelta(minutes=1)):
                    found = rehearsal.rehearse(AlarmRule(channel=self.flow, **asked), self.at(LENGTH), timedelta(seconds=delay),
                                               saved=rule, spans=(timedelta(seconds=LENGTH),))
                played, = found.played
                self.assertEqual(played.opened, len(events))
                self.assertEqual((played.unsure, sorted((each.opened_at, each.closed_at) for each in played.openings)),
                                 (set(), events))
                compared += len(events)
                transaction.set_rollback(True)                       # the next scene begins without this one's
        self.assertGreater(compared, 12, 'the scenes open events')


class RehearsalTests(Played):
    def test_a_long_calm_is_not_read_unless_an_event_is_still_open_in_it(self):
        self.channel_as(heartbeat_s=300)
        self.write([(second, 90 if 1800 <= second < 3600 else 49 if 3600 <= second < 7200 else 10) for second in range(0, 20000, 10)])

        def played(**rule):
            with mock.patch.object(rehearsal, '_rows', side_effect=rehearsal._rows) as asked:
                _found, openings = self.rehearsed(self.rule(for_s=60, **rule), 20000, delay=30)
            return openings, asked.call_count, sum(
                len(each) for call in asked.call_args_list for each in rehearsal._rows(*call.args))

        openings, asked, rows = played()
        self.assertEqual((openings, asked), ([(1860, 3630)], 1))
        self.assertLess(rows, 1000, 'of 2,000 readings')
        # under the threshold, but inside the hysteresis: the event stands on in the calm, which is read after all
        openings, asked, _rows = played(hysteresis=5)
        self.assertEqual((openings, asked), ([(1860, 7230)], 2))

    def test_what_is_open_when_the_days_end_or_the_probe_leaves(self):
        self.write([(second, 90) for second in range(0, 3000, 10)])
        self.assertEqual(self.rehearsed(self.rule(), 3000)[1], [(0, None)])
        bindings.unbind(self.user, self.flow, self.at(1000))
        self.assertEqual(self.rehearsed(self.rule(), 3000)[1], [(0, 1000)])

    def test_a_crossing_between_two_stored_values_is_named(self):
        """A deadband probe at 49.5 goes to 50.4 and back between two heartbeats: the passes saw it, no reading keeps when."""
        self.channel_as(reduction='deadband', deadband=1)
        self.write([(second, 50.4 if 900 <= second < 930 else 49.5) for second in range(0, 1800, 10)])
        found, _openings = self.rehearsed(self.rule(), 1800)
        self.assertEqual(found.played[0].unsure, {rehearsal.UNSTORED})
        found, openings = self.rehearsed(self.rule(threshold=55), 1800)
        self.assertEqual((found.played[0].unsure, openings), (set(), []))

    def test_so_is_one_after_the_last_stored_value(self):
        """60 was crossed at 600 s by a value only the channel's state knows, and once it is taken out no reading of the place."""
        self.channel_as(reduction='deadband', deadband=5, heartbeat_s=900)
        samples = [(0, 40), (300, 57), (600, 61), (660, 59)]
        with transaction.atomic():
            self.write(samples)
            for threshold, unsure in ((60, {rehearsal.UNSTORED}), (70, set())):
                self.assertEqual(self.rehearsed(self.rule(threshold=threshold), 700)[0].played[0].unsure, unsure)
            transaction.set_rollback(True)
        self.write([*samples, (800, 45)])
        bindings.unbind(self.user, self.flow, self.at(700))
        for threshold, unsure in ((60, {rehearsal.UNSTORED}), (70, set())):
            self.assertEqual(self.rehearsed(self.rule(threshold=threshold), 900)[0].played[0].unsure, unsure)

    def test_a_late_reading_on_the_other_side_is_named(self):
        self.write([*((second, 40) for second in range(0, 600, 10)), (900, 40), (700, 90, 900),
                    *((second, 40) for second in range(910, 1800, 10))])
        self.assertEqual(self.rehearsed(self.rule(), 1800)[0].played[0].unsure, {rehearsal.CAME_LATE})
        self.assertEqual(self.rehearsed(self.rule(threshold=95), 1800)[0].played[0].unsure, set())

    def test_fewer_days_when_too_many_readings_lie_near_the_threshold(self):
        self.write([(second, 50 + (second // 10) % 2) for second in range(0, 9000, 10)])
        with mock.patch.object(rehearsal, 'READINGS', 500):
            found, openings = self.rehearsed(self.rule(threshold=50.5), 9000)
        self.assertEqual(found.until - found.since, timedelta(hours=1))
        self.assertTrue(openings and all(opened >= 9000 - 3600 for opened, _closed in openings))
        self.assertEqual(self.rehearsed(self.rule(threshold=50.5), 9000)[0].since, self.at(9000) - timedelta(days=7))

    def test_a_quantity_says_it_for_each_channel_and_no_more_than_fit(self):
        for number in range(3):
            self.another(number)
        rule = self.rule(channel=None, quantity='flow_m3_h')
        found, _openings = self.rehearsed(rule, 600)
        self.assertEqual((len(found.played), found.left_out), (4, 0))
        with mock.patch.object(rehearsal, 'SUMMED', 2 * 7 * 86_400):               # the device sends once a second
            found, _openings = self.rehearsed(rule, 600)
        self.assertEqual((len(found.played), found.left_out), (2, 2))

    def test_the_statements_do_not_grow_with_the_readings_or_the_channels(self):
        rule = self.rule(channel=None, quantity='flow_m3_h')
        counted = []
        for number in (0, 1, 2):
            if number:
                self.flow = self.another(number)
            self.write([(second, 90 if second % 1000 < 300 else 10) for second in range(0, 2000 * (number + 1), 10)])
            with CaptureQueriesContext(connection) as asked:
                self.rehearsed(rule, 2000 * (number + 1), saved=rule)
            counted.append(len(asked))
        self.assertEqual(counted, [counted[0]] * 3)
        self.assertLessEqual(counted[0], 9)

    def test_what_it_reads_does_not_grow_with_other_channels_readings_or_older_ones(self):
        """Joined to the stretches, every channel's readings of the whole time were read for one channel's."""
        self.write([(second, 90 if second % 600 < 30 else 10) for second in range(0, 9000, 10)])
        others = [self.another(number).channel_no for number in range(6)]

        def measured():
            with mock.patch.object(rehearsal, 'SLICE', timedelta(minutes=1)):                # so, stretches left out
                self.rehearsed(self.rule(), 9000)                                            # the planner's first looks
                with reads() as found:
                    self.rehearsed(self.rule(), 9000)
            return sum(count for name, count in found.reads().items() if '_hyper_' in name)       # the readings' chunks

        before = measured()
        with connection.cursor() as cursor:
            for channels, start, end in ((others, self.at(-40_000), self.at(9000)),
                                         ([self.flow.channel_no], self.at(0) - timedelta(days=9), self.at(0) - timedelta(days=8))):
                cursor.execute("INSERT INTO sensors_reading (channel_no, ts, value) SELECT c, at, 10 FROM unnest(%s::int[]) c, "
                               "generate_series(%s, %s, interval '10 seconds') at", [channels, start, end])
                self.assertGreater(cursor.rowcount, 8000)
            cursor.execute('ANALYZE sensors_reading')
        self.assertLess(before, 1500, 'of 900 readings: once summed up, once played')
        self.assertLessEqual(abs(measured() - before), 100)


class FormTests(DialogPages, Played):
    def setUp(self):
        super().setUp()
        self.signed_in = get_user_model().objects.create_user('keeper', 'keeper@example.com', 'x')
        self.signed_in.groups.add(role('Alarm keeper', 'view_alarmrule', 'add_alarmrule', 'change_alarmrule', 'view_channel'))
        self.client.force_login(self.signed_in)
        self.channel_as(heartbeat_s=300)
        now = timezone.now().replace(microsecond=0)
        self.start = now - timedelta(seconds=7200)
        self.write([(second, 90 if 1800 <= second < 3600 else 10) for second in range(0, 7200, 10)])

    def typed(self, **changes):
        return {'scope': 'channel', 'channel': self.flow.pk, 'quantity': '', 'kind': 'high', 'threshold': '50', 'for_s': '60',
                'hysteresis': '2', 'severity': 'warning', 'is_active': 'on', '_draft': tryout.TRY, **changes}

    def pages(self, url=None, **changes):
        """The form's answer to the button in the classic and the new look, and the new look's blocks after the fields."""
        url = url or reverse('sensors:alarmrule_create')
        old = self.client.post(f'{url}?ui=classic', self.typed(**changes))
        new = self.client.post(f'{url}?ui=next', self.typed(**changes))
        self.assertEqual((old.status_code, new.status_code), (200, 200))
        return old, props_of(new.content.decode(), 'record-form')

    def words(self, props):
        return ' '.join(str(block) for block in props['after'])

    def test_the_button_says_it_beside_the_form_and_writes_nothing(self):
        before = [model.objects.count() for model in (AlarmRule, AlarmEvent, AlarmRuleWatch, AuditLog)]
        old, props = self.pages()
        table = next(block for block in props['after'] if block['kind'] == 'table')
        self.assertEqual([column['key'] for column in table['columns']], ['channel', 'would', 'stood', 'last', 'days'])
        self.assertEqual([table['rows'][0]['cells'][key]['text'] for key in ('would', 'stood')], ['1', '29 min'])
        for text in ('Would have opened', 'FLOW-M3-H', '29 min'):
            self.assertContains(old, text)
            self.assertIn(text, self.words(props))
        self.assertContains(old, 'value="50"')                                                       # what is typed stays
        self.assertEqual([model.objects.count() for model in (AlarmRule, AlarmEvent, AlarmRuleWatch, AuditLog)], before)

    def test_a_saved_rule_says_what_it_did_open_beside_it(self):
        rule = self.rule(threshold=5)
        rule.save()
        for hours in (1, 30, 24 * 9):
            AlarmEvent.objects.create(rule=rule, channel_no=self.flow.channel_no, binding=self.bound, closed_at=timezone.now(),
                                      opened_at=timezone.now() - timedelta(hours=hours))
        old, props = self.pages(reverse('sensors:alarmrule_edit', args=[rule.pk]))
        cells = next(block for block in props['after'] if block['kind'] == 'table')['rows'][0]['cells']
        self.assertEqual((cells['would']['text'], cells['did']['text']), ('1', '2'))
        self.assertContains(old, 'Did open (times)')
        rule.refresh_from_db()
        self.assertEqual(rule.threshold, 5)

    def test_what_is_not_certain_says_why_and_what_the_stored_values_give(self):
        """A deadband probe crosses 50 slowly: when it did lies between two stored values, so the count is theirs and says so."""
        self.channel_as(heartbeat_s=300, reduction='deadband', deadband=3)
        Reading.objects.filter(channel_no=self.flow.channel_no).delete()
        self.write([(second, 40 + min(second, 6000) / 400) for second in range(0, 7200, 10)])
        old, props = self.pages()
        cells = next(block for block in props['after'] if block['kind'] == 'table')['rows'][0]['cells']
        self.assertEqual((cells['would']['text'], cells['would']['chip']['text'], cells['would']['sub'][0]),
                         (None, 'Not certain', 'By the stored values: 1'))
        self.assertIn('deadband', cells['would']['sub'][1])
        self.assertEqual((cells['stood']['text'], cells['last']['text']), ('—', '—'))
        for text in ('Not certain', 'By the stored values: 1'):
            self.assertContains(old, text)

    def test_a_channel_with_no_place_then_says_so(self):
        """Its readings are judged by no pass: no number, and not "no readings" either."""
        loose = make_channel(self.device, 'flow_m3_h', code='LOOSE', reduction='all')
        old, props = self.pages(channel=loose.pk)
        cells = next(block for block in props['after'] if block['kind'] == 'table')['rows'][0]['cells']
        self.assertEqual((cells['would']['text'], cells['days']['text']), ('—', 'Not placed in these days'))
        self.assertContains(old, 'Not placed in these days')

    def test_what_cannot_be_tried_says_why(self):
        for changes, text in (({'kind': 'no_data', 'threshold': ''}, 'cannot be tried'),
                              ({'threshold': ''}, 'cannot be tried yet')):
            with self.subTest(text=text):
                old, props = self.pages(**changes)
                self.assertContains(old, text)
                self.assertIn(text, self.words(props))
                self.assertFalse([block for block in props['after'] if block['kind'] == 'table'])
        default = AlarmRule.objects.filter(is_default=True).first()
        page = self.client.get(reverse('sensors:alarmrule_edit', args=[default.pk]), {'ui': 'classic'})
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, tryout.TRY)


class SealedTests(TestCase):
    """A rule on a kind of channels names no channel of a confidential trial to a person outside it, nor that one is left out."""

    def test_an_outsiders_answer_is_the_same_with_the_trial_as_without_it(self):
        world.build_open(self)
        outsider = world.person('tuner')
        outsider.groups.add(role('Alarm keeper', 'view_alarmrule', 'add_alarmrule', 'view_channel'))
        typed = {'scope': 'quantity', 'quantity': 'temperature_c', 'channel': '', 'kind': 'rate', 'threshold': '5', 'for_s': '60',
                 'hysteresis': '0', 'severity': 'warning', 'is_active': 'on', '_draft': tryout.TRY}
        now = timezone.now().replace(microsecond=0)

        def probe(channel, point):
            Binding.objects.create(channel=channel, point=point, valid_from=now - timedelta(days=1))
            ingest = Ingest(channel)
            for ago in range(7200, 0, -10):
                ingest.take(now - timedelta(seconds=ago), 30 if ago <= 3600 else 10)
            ingest.write(ingest.stored)

        def answers(user):
            self.client.force_login(user)
            url = reverse('sensors:alarmrule_create')
            page = self.client.post(f'{url}?ui=classic', typed).content.decode()
            new = self.client.post(f'{url}?ui=next', typed).content.decode()
            return page.split('data-worked-out', 1)[1].split('</form>', 1)[0], str(props_of(new, 'record-form')['after'])

        with mock.patch('django.utils.timezone.now', return_value=now):
            probe(self.open_channel, point_of(self.open_tank))
            before = answers(outsider)
            self.assertIn(self.open_channel.code, before[0])
            world.build_sealed(self)
            probe(make_channel(self.device, name='XQZ temperature', code='XQZ-T', reduction='all'), self.sealed_point)
            self.assertEqual(answers(outsider), before)
            self.lead.groups.add(*outsider.groups.all())
            for inside in answers(self.lead):
                self.assertIn('XQZ-T', inside)
