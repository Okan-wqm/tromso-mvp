"""How often the farm samples a water parameter (the owner's suggestions, C7 and A2): empty for every parameter, so that nobody is
reminded of what the farm does not measure, but for the temperature and the oxygen, every day. The farm sets its own."""
from django.db import migrations, models

EVERY_DAY = ('temperature_c', 'oxygen_mg_l')


def seed(apps, schema_editor):
    apps.get_model('farm', 'WaterFreshness').objects.filter(parameter__in=EVERY_DAY).update(sample_days=1)


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0092_treatment_replaces'),
    ]

    operations = [
        migrations.AddField(
            model_name='waterfreshness',
            name='sample_days',
            field=models.PositiveSmallIntegerField(blank=True, null=True, verbose_name='Sampled every (days)'),
        ),
        migrations.AddConstraint(
            model_name='waterfreshness',
            constraint=models.CheckConstraint(condition=models.Q(('sample_days__isnull', True), models.Q(('sample_days__gte', 1), ('sample_days__lte', 365)), _connector='OR'), name='chk_water_freshness_sample_days', violation_error_message='From 1 day to a year (365 days).'),
        ),
        migrations.RunPython(seed, migrations.RunPython.noop),
    ]
