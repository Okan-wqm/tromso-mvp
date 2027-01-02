"""Under what value a water value typed is asked about, per parameter: a number that is right in another unit (the fish scientist's finding
14 of 2027-01-01: an alkalinity of 2 mmol/L typed as 2 is stored as 2 mg/L as CaCO₃, a fiftieth of it). Seeded for the alkalinity alone,
10 mg/L: what a kit reads in mmol/L, meq/L or dKH is mostly under it. Soft water can truly be: it is asked about once, then its last value
says so (farm/water/unusual.py). The rest are never asked about until the farm sets a limit."""
from decimal import Decimal

from django.db import migrations, models

BELOW = {'alkalinity_mg_l': '10'}


def seed(apps, schema_editor):
    Freshness = apps.get_model('farm', 'WaterFreshness')
    for parameter, least in BELOW.items():
        Freshness.objects.filter(parameter=parameter).update(ask_below=Decimal(least))


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0114_water_limit_stages'),
    ]

    operations = [
        migrations.AddField(
            model_name='waterfreshness',
            name='ask_below',
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=8, null=True, verbose_name='Ask about a value below'),
        ),
        migrations.AddConstraint(
            model_name='waterfreshness',
            constraint=models.CheckConstraint(condition=models.Q(('ask_below__isnull', True), ('ask_below__gt', 0), _connector='OR'),
                                              name='chk_water_freshness_ask_below', violation_error_message='More than 0.'),
        ),
        migrations.RunPython(seed, migrations.RunPython.noop),
    ]
