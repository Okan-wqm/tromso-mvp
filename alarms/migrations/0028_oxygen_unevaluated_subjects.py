"""The dissolved oxygen's "cannot be evaluated" subjects are one per quantity (review 2 of water-owner-keys, R2-4):
`system:unit:<unit>:value_unevaluated:oxygen`, no longer one per unit of it (`…:oxygen_mg_l`, `…:oxygen_saturation_pct`).
An old row is never visited again, so its open alarm would never close (review 3, R3-7). Each unit's old rows become
the one new row: the alarm opened first is its open alarm, every other open one is cleared now "merged" (the
append-only record says why, nothing is deleted), the timers merged the safe way (the latest bad value's time, the
earliest pending time where no alarm is open, no clear timer running: the off-delay starts again from evidence), as
0007 merged the water subjects. Going back gives the row the key of its open alarm's unit of oxygen (else mg/L)."""
from collections import defaultdict

from django.db import migrations
from django.utils import timezone

OLD = ('oxygen_mg_l', 'oxygen_saturation_pct')
TAG = ':value_unevaluated:'


def one_oxygen_subject(apps, schema_editor):
    State = apps.get_model('alarms', 'AlarmSubjectState')
    Clearance = apps.get_model('alarms', 'AlarmClearance')
    groups = defaultdict(list)
    for state in State.objects.select_related('open_alarm').filter(key__startswith='system:unit:',
                                                                    key__contains=TAG):
        head, _tag, code = state.key.rpartition(TAG)
        if code in OLD:
            groups[f'{head}{TAG}oxygen'].append(state)
    now = timezone.now()
    for key, states in groups.items():
        existing = State.objects.filter(key=key).first()
        if existing is not None:
            states.append(existing)
        open_ = sorted((state for state in states if state.open_alarm_id),
                       key=lambda state: (state.open_alarm.opened_at, state.open_alarm_id))
        kept = open_[0].open_alarm_id if open_ else None
        Clearance.objects.bulk_create([Clearance(alarm_id=state.open_alarm_id, cleared_at=now, cause='merged')
                                       for state in open_[1:]])
        pending = [state.pending_since for state in states if state.pending_since]
        bad = [state.last_bad_at for state in states if state.last_bad_at]
        State.objects.filter(pk__in=[state.pk for state in states]).delete()
        State.objects.create(key=key, open_alarm_id=kept, pending_since=min(pending) if pending and not kept else None,
                             clear_since=None, last_bad_at=max(bad) if bad else None)


def per_unit_of_oxygen(apps, schema_editor):
    State = apps.get_model('alarms', 'AlarmSubjectState')
    for state in State.objects.select_related('open_alarm').filter(key__startswith='system:unit:',
                                                                    key__endswith=f'{TAG}oxygen'):
        code = state.open_alarm.parameter if state.open_alarm_id and state.open_alarm.parameter in OLD else OLD[0]
        State.objects.filter(pk=state.pk).delete()
        State.objects.create(key=f'{state.key.rpartition(TAG)[0]}{TAG}{code}', open_alarm_id=state.open_alarm_id,
                             pending_since=state.pending_since, clear_since=state.clear_since,
                             last_bad_at=state.last_bad_at, own_held=state.own_held)


class Migration(migrations.Migration):

    dependencies = [
        ('alarms', '0027_queue_repairs'),
    ]

    operations = [
        migrations.RunPython(one_oxygen_subject, per_unit_of_oxygen),
    ]
