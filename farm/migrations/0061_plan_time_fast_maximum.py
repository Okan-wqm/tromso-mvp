"""A planned harvest or transport's time, and a handling rule's longest fast (REVIEW-06-08 L9).

- HandlingPlanItem.time: optional, on the site's clock; the plan's fast is counted to it (farm/handling/fasting.py).
- HandlingRule.max_fasting_hours: optional, 1 to 720 hours (a database check). The starting rules of 0017 get the maxima
  their own sources give, where the farm has not changed the rule's note since (a rule the farm wrote is the farm's):
  harvest 72 h (BIM 2024, RSPCA 2015: no more than 72 h before harvest), transport 48 h (RSPCA 2015, T 2.9: never above
  48 h unless a vet specifies it), grading 48 h (RSPCA 2015, FW 6.2) and treatment 48 h (RSPCA 2024: at most 48 h before
  physical delousing; 72 h before a freshwater bath, which the farm sets on its own rule). The rows' kept versions
  (core.versions) get both, empty. Back, the columns go."""
import django.core.validators
from django.db import migrations, models

from core.operations import RewriteVersions

VERIFY = 'Starting value: check it with your veterinarian. '
MAXIMA = {'harvest': 72, 'transport': 48, 'grading': 48, 'treatment': 48}


def write(apps, schema_editor):
    HandlingRule = apps.get_model('farm', 'HandlingRule')
    for kind, hours in MAXIMA.items():
        HandlingRule.objects.filter(kind=kind, species__isnull=True, is_deleted=False, note__startswith=VERIFY,
                                    max_fasting_hours__isnull=True).update(max_fasting_hours=hours)


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0060_species_optimum_temperature'),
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
        # both tables keep their rows' versions (core.versions): the older versions had neither
        RewriteVersions('handling_plan_items', add={'time': None}),
        RewriteVersions('handling_rules', add={'max_fasting_hours': None}),
        migrations.RunPython(write, migrations.RunPython.noop),
    ]
