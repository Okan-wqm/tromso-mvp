"""How far from the last value at its point a water value typed is asked about, per parameter (the owner's suggestions, A2). Seeded wide,
in each parameter's own unit: of the 1,520 samples of the test farm's five weeks none was as far from the one before it (at most 1.1 °C,
1.8 mg/L of oxygen, 0.4 pH, 0.7 mg/L of TAN, 39 mg/L of nitrate), and a decimal point left out is well past them. The rest are never
asked about until the farm sets a limit."""
from decimal import Decimal

from django.db import migrations, models

FAR = {'temperature_c': '5', 'oxygen_mg_l': '4', 'oxygen_saturation_pct': '40', 'ph': '1', 'salinity_ppt': '10', 'tan_mg_l': '2',
       'nitrite_n_mg_l': '1', 'nitrate_n_mg_l': '100', 'co2_mg_l': '10', 'alkalinity_mg_l': '100'}


def seed(apps, schema_editor):
    Freshness = apps.get_model('farm', 'WaterFreshness')
    for parameter, change in FAR.items():
        Freshness.objects.filter(parameter=parameter).update(ask_change=Decimal(change))


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0093_water_sample_days'),
    ]

    operations = [
        migrations.AddField(
            model_name='waterfreshness',
            name='ask_change',
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=8, null=True, verbose_name='Ask about a change of more than'),
        ),
        migrations.AddConstraint(
            model_name='waterfreshness',
            constraint=models.CheckConstraint(condition=models.Q(('ask_change__isnull', True), ('ask_change__gt', 0), _connector='OR'), name='chk_water_freshness_ask_change', violation_error_message='More than 0.'),
        ),
        migrations.RunPython(seed, migrations.RunPython.noop),
    ]
