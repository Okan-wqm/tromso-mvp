"""The "cannot be evaluated" subjects of the dissolved oxygen were one per unit of it, `value_unevaluated:oxygen_mg_l`
and `…:oxygen_saturation_pct`; they are one per quantity now, `…:oxygen` (review 2 of water-owner-keys, R2-4). An old
row would never be visited again and its open alarm never closed (review 3, R3-7): migration 0028 makes each unit's
old rows the one new row, the alarm opened first its open alarm, every other open one cleared "merged" (the append-only
record says why), the timers merged the safe way; going back gives the row the key of its open alarm's unit."""
from datetime import timedelta
from importlib import import_module

from django.apps import apps
from django.test import TestCase
from django.utils import timezone

from ..models import Alarm, AlarmClearance, AlarmSubjectState

MIGRATION = import_module('alarms.migrations.0028_oxygen_unevaluated_subjects')
UNIT = '0b6b8c1e-9a51-4f7b-8f1e-3c2f6c1d9a01'
OLD_MG_L, OLD_PCT = (f'system:unit:{UNIT}:value_unevaluated:{code}' for code in ('oxygen_mg_l', 'oxygen_saturation_pct'))
NEW = f'system:unit:{UNIT}:value_unevaluated:oxygen'


class OneOxygenSubjectTests(TestCase):
    def alarm(self, parameter, hours):
        return Alarm.objects.create(source='system', parameter=parameter, severity='warning',
                                    opened_at=timezone.now() - timedelta(hours=hours), summary=f'T-01: {parameter}')

    def test_the_two_old_rows_of_a_unit_become_one_and_the_later_alarm_is_merged(self):
        first, later = self.alarm('oxygen_saturation_pct', 3), self.alarm('oxygen_mg_l', 1)
        now = timezone.now()
        AlarmSubjectState.objects.create(key=OLD_MG_L, open_alarm=later, last_bad_at=now - timedelta(hours=1))
        AlarmSubjectState.objects.create(key=OLD_PCT, open_alarm=first, last_bad_at=now - timedelta(hours=2),
                                         pending_since=now - timedelta(hours=4))
        AlarmSubjectState.objects.create(key=f'system:unit:{UNIT}:value_unevaluated:nh3_n_mg_l')
        MIGRATION.one_oxygen_subject(apps, None)
        self.assertEqual(sorted(AlarmSubjectState.objects.values_list('key', flat=True)),
                         sorted([NEW, f'system:unit:{UNIT}:value_unevaluated:nh3_n_mg_l']))
        state = AlarmSubjectState.objects.get(key=NEW)
        self.assertEqual((state.open_alarm_id, state.last_bad_at, state.pending_since, state.clear_since),
                         (first.pk, now - timedelta(hours=1), None, None))
        self.assertEqual(AlarmClearance.objects.get(alarm=later).cause, 'merged')
        self.assertFalse(AlarmClearance.objects.filter(alarm=first).exists())

    def test_going_back_gives_the_row_its_open_alarms_unit_key(self):
        open_ = self.alarm('oxygen_saturation_pct', 1)
        AlarmSubjectState.objects.create(key=NEW, open_alarm=open_)
        AlarmSubjectState.objects.create(key=f'system:unit:{UNIT}:value_unevaluated:other')
        MIGRATION.per_unit_of_oxygen(apps, None)
        self.assertEqual(sorted(AlarmSubjectState.objects.values_list('key', flat=True)),
                         sorted([OLD_PCT, f'system:unit:{UNIT}:value_unevaluated:other']))
