"""A planned harvest or transport's time, and a handling rule's longest fast (REVIEW-06-08 L9).

- HandlingPlanItem.time: optional, on the site's clock; the plan's fast is counted to it (farm/handling/fasting.py).
- HandlingRule.max_fasting_hours: optional, 1 to 720 hours and always above the rule's own minimum (database checks;
  REVIEW-1 of core-fixes-5, M3; the coordinator's call of 2026-12-12: a fast is a window, never a point, else a last
  meal timed before the fast's start makes every such handling "longer than the maximum"). The starting rules of 0017
  get their minimum and 24 h, only where the farm has changed nothing of them: the note word for word as 0017 wrote it
  (`STARTING`, a copy: farm/tests/test_fast_maximum compares it with 0017's), the minimum 0017 gave, written by no one
  (a rule the farm wrote, edited or raised is the farm's): harvest 96 h, transport, grading and treatment 48 h, the
  latter the most their sources allow (RSPCA 2015 T 2.9 and FW 6.2; RSPCA 2024 before physical delousing). The farm's
  vet confirms each minimum and maximum before go-live (docs/ops/GO-LIVE-CHECKLIST.md). The rows' kept versions
  (core.versions) get both, empty. Back, the columns go."""
import django.core.validators
from django.db import migrations, models

from core.operations import RewriteVersions

VERIFY = 'Starting value: check it with your veterinarian. '
# 0017's starting rules, kind: (its minimum in hours, its note), copied word for word.
STARTING = {
    'harvest': (72, VERIFY + 'Mattilsynet asks that no feed is left in stomach and gut at slaughter (an outcome, no '
                'hours). Gut-clearing feed withdrawal is typically 48–72 h (Hvas et al. 2024, Reviews in '
                'Aquaculture, doi:10.1111/raq.12898), longer in cold water. BIM (2024) and RSPCA (2015) advise '
                'no more than 72 h before harvest.'),
    'transport': (24, VERIFY + 'BIM (2024, Fish Welfare During Handling): feed withdrawal at least 24 to 48 h before '
                  'crowding, by water temperature and fish size. RSPCA (2015, T 2.9): pre-transport fasting '
                  'never above 48 h unless a vet specifies it.'),
    'grading': (24, VERIFY + 'BIM (2024): feed withdrawal at least 24 to 48 h before grading, by water temperature '
                'and fish size. RSPCA (2015, FW 6.2): not above 48 h before grading. A grading is also checked '
                'against the transport rule; the longer applies.'),
    'treatment': (24, VERIFY + 'BIM (2024): withdrawal periods commonly 24 to 48 h before handling. RSPCA (2024): '
                  'as short as possible, at most 48 h before physical delousing and 72 h before a freshwater '
                  'bath. The medicine’s product information wins.'),
}
MAXIMA = {kind: hours + 24 for kind, (hours, _note) in STARTING.items()}         # the minimum and a day


def write(apps, schema_editor):
    HandlingRule = apps.get_model('farm', 'HandlingRule')
    for kind, hours in MAXIMA.items():
        minimum, note = STARTING[kind]
        HandlingRule.objects.filter(
            kind=kind, species__isnull=True, is_deleted=False, created_by__isnull=True, note=note,
            min_fasting_hours=minimum, min_fasting_degree_days__isnull=True, max_fasting_hours__isnull=True,
        ).update(max_fasting_hours=hours)


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0063_feeding_entered_again'),
    ]

    operations = [
        migrations.AddField(
            model_name='handlingplanitem',
            name='time',
            field=models.TimeField(blank=True, null=True, verbose_name='Time'),
        ),
        migrations.AddField(
            model_name='handlingrule',
            name='max_fasting_hours',
            field=models.PositiveSmallIntegerField(blank=True, null=True, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(720, message='At most 720 hours (30 days).')], verbose_name='Longest fast before it (hours)'),
        ),
        migrations.AddConstraint(
            model_name='handlingrule',
            constraint=models.CheckConstraint(condition=models.Q(('max_fasting_hours__gte', 1), ('max_fasting_hours__lte', 720)), name='chk_handling_rules_max_hours', violation_error_message='At most 720 hours (30 days).'),
        ),
        # every column every row starts empty, so the check holds before the starting rules get their maxima
        migrations.AddConstraint(
            model_name='handlingrule',
            constraint=models.CheckConstraint(condition=models.Q(('max_fasting_hours__isnull', True), ('min_fasting_hours__isnull', True), ('max_fasting_hours__gt', models.F('min_fasting_hours')), _connector='OR'), name='chk_handling_rules_max_not_below_min', violation_error_message='The longest fast must be longer than the fast the rule asks for.'),
        ),
        # The data last: no table is altered after its rows were written in the same transaction (a row written leaves
        # trigger events pending, and PostgreSQL then refuses an ALTER TABLE: main's inventory 0003, 2026-12-13).
        # Both tables keep their rows' versions (core.versions): the older versions had neither.
        RewriteVersions('handling_plan_items', add={'time': None}),
        RewriteVersions('handling_rules', add={'max_fasting_hours': None}),
        migrations.RunPython(write, migrations.RunPython.noop),
    ]
