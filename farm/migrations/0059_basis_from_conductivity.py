"""A sample's oxygen may be stored with the salinity PSS-78 works out from the conductivity at 25 °C typed with it or fresh
at its point (review 6 of water-owner-keys, R6-1, R6-3): one more basis source, 'conductivity'. Only the choices change;
the columns and their checks stay. Back, the choice goes (a row stored with it would then show its raw value)."""

from django.db import migrations, models

CHOICES = [('manual', 'manual'), ('lab', 'lab'), ('sensor', 'sensor'), ('system_sensor', 'system sensor'),
           ('fresh_water', 'fresh water'), ('conductivity', 'conductivity (PSS-78)')]


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0058_system_water_flow'),
    ]

    operations = [
        migrations.AlterField(
            model_name='watermeasurement',
            name='oxygen_basis_salinity_source',
            field=models.CharField(blank=True, choices=CHOICES, max_length=20, verbose_name='Source of the oxygen’s salinity'),
        ),
        migrations.AlterField(
            model_name='watermeasurement',
            name='oxygen_basis_temperature_source',
            field=models.CharField(blank=True, choices=CHOICES, max_length=20, verbose_name='Source of the oxygen’s temperature'),
        ),
    ]
