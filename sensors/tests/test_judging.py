"""The judging of an alarm rule (sensors/judging.py) by itself: asked with a history that is no table, in a test that may
ask the database nothing. What the passes do with it: test_alarms, test_rule_times; what a rule's form does: test_rehearsal."""
from datetime import datetime, timedelta, timezone

from django.test import SimpleTestCase

from sensors import judging, read
from sensors.models import AlarmRule, Binding, Channel

START = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


class History(list):
    """Readings, (second, value) each."""

    def value_at(self, moment, since):
        return next(((at(second), value) for second, value in reversed(self) if since <= at(second) <= moment), None)

    def last_inside(self, rule, after, until):
        return max((at(second) for second, value in self if after < at(second) <= until and not judging.past(rule, value)),
                   default=None)


def at(second):
    return START + timedelta(seconds=second)


class JudgingTests(SimpleTestCase):
    def walk(self, rule, values, delay=0):
        """What opens and closes, (second, 'opens' | 'closes'), when a pass asks at each of the (second, value)."""
        channel = Channel(heartbeat_s=60)
        binding = Binding(channel=channel, valid_from=START)
        seen = clear_since = None
        opened, history, said = False, History(), []
        for second, value in values:
            if value is not None:
                history.append((second, value))
            last, known = history[-1]
            state = read.State(1, known, at(last), at(last), at(last), 0, 60, at(second))
            judged = judging.holds(rule, judging.there(state, binding), True, at(second), opened, binding, None, seen, history)
            step = judging.step(judged.holds, opened, clear_since, at(second), timedelta(seconds=delay))
            seen, clear_since = judged.seen, step.clear_since
            said += [(second, 'closes')] if step.closes else []
            said += [(second, 'opens')] if step.opens else []
            opened = step.opens or opened and not step.closes
        return said

    def test_above_for_a_time_with_a_hysteresis_and_a_wait_before_it_clears(self):
        rule = AlarmRule(kind='high', threshold=50, hysteresis=5, for_s=60)
        values = [(0, 40), (30, 60), (60, 60), (75, 40), (90, 60), (120, 60), (150, 60), (180, 48), (210, 44), (230, 44), (240, 44)]
        self.assertEqual(self.walk(rule, values, delay=30), [(150, 'opens'), (240, 'closes')])

    def test_below_and_a_rate(self):
        self.assertEqual(self.walk(AlarmRule(kind='low', threshold=50, hysteresis=0, for_s=0), [(0, 50), (10, 49.9), (20, 50)]),
                         [(10, 'opens'), (20, 'closes')])
        self.assertEqual(self.walk(AlarmRule(kind='rate', threshold=10, hysteresis=0, for_s=60),
                                   [(0, 20), (30, 31), (60, 31), (90, 31), (120, 31)]), [(60, 'opens'), (90, 'closes')])

    def test_a_silent_channel_keeps_what_is_open_and_opens_nothing(self):
        rule = AlarmRule(kind='high', threshold=50, hysteresis=0, for_s=0)
        self.assertEqual(self.walk(rule, [(0, 60), (100, None), (200, None), (210, 40)]), [(0, 'opens'), (210, 'closes')])
        self.assertEqual(self.walk(AlarmRule(kind='high', threshold=50, hysteresis=0, for_s=120),
                                   [(0, 60), (130, None), (300, None)]), [])
