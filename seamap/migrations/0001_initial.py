"""What is kept of Copernicus Marine (seamap/models.py): where each site's sea is read, and the days read there."""
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ('farm', '0066_site_sea_data'),
    ]

    operations = [
        migrations.CreateModel(
            name='SeaDay',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('dataset', models.CharField(max_length=200, verbose_name='Dataset')),
                ('level', models.CharField(blank=True, max_length=40, verbose_name='Depth level')),
                ('latitude', models.DecimalField(decimal_places=4, max_digits=7, verbose_name='Latitude')),
                ('longitude', models.DecimalField(decimal_places=4, max_digits=7, verbose_name='Longitude')),
                ('day', models.DateField(verbose_name='Day')),
                ('value', models.FloatField(null=True, verbose_name='Value')),
                ('read_on', models.DateField(verbose_name='Read on')),
            ],
            options={
                'verbose_name': 'day of the sea',
                'verbose_name_plural': 'days of the sea',
                'db_table': 'sea_days',
                'ordering': ['dataset', 'level', 'latitude', 'longitude', 'day'],
                'constraints': [models.UniqueConstraint(fields=('dataset', 'level', 'latitude', 'longitude', 'day'), name='uq_sea_days_cell_day')],
            },
        ),
        migrations.CreateModel(
            name='SeaPlace',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('quantity', models.CharField(max_length=20, verbose_name='Quantity')),
                ('coming', models.BooleanField(default=False, verbose_name='Being read to replace the present one')),
                ('site_latitude', models.DecimalField(decimal_places=6, max_digits=9, verbose_name='Latitude of the site')),
                ('site_longitude', models.DecimalField(decimal_places=6, max_digits=9, verbose_name='Longitude of the site')),
                ('depth_m', models.PositiveSmallIntegerField(verbose_name='Depth of the sea data (m)')),
                ('reach_km', models.PositiveSmallIntegerField(verbose_name='Farthest sea to read (km)')),
                ('looked_on', models.DateField(verbose_name='Looked for on')),
                ('dataset', models.CharField(blank=True, max_length=200, verbose_name='Dataset')),
                ('level', models.CharField(blank=True, max_length=40, verbose_name='Depth level')),
                ('latitude', models.DecimalField(decimal_places=4, max_digits=7, null=True, verbose_name='Latitude')),
                ('longitude', models.DecimalField(decimal_places=4, max_digits=7, null=True, verbose_name='Longitude')),
                ('begins', models.DateField(null=True, verbose_name='First day of the dataset')),
                ('ends', models.DateField(null=True, verbose_name='Last day of the dataset')),
                ('reason', models.CharField(blank=True, max_length=20, verbose_name='Why there is none')),
                ('complete_on', models.DateField(null=True, verbose_name='Complete on')),
                ('site', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='farm.site', verbose_name='Site')),
            ],
            options={
                'verbose_name': 'place of the sea',
                'verbose_name_plural': 'places of the sea',
                'db_table': 'sea_places',
                'ordering': ['site', 'quantity', 'coming'],
                'constraints': [models.UniqueConstraint(fields=('site', 'quantity', 'coming'), name='uq_sea_places_site_quantity'), models.CheckConstraint(condition=models.Q(models.Q(('dataset', ''), ('latitude__isnull', True), ('longitude__isnull', True), models.Q(('reason', ''), _negated=True)), models.Q(models.Q(('dataset', ''), _negated=True), ('begins__isnull', False), ('ends__isnull', False), ('latitude__isnull', False), ('longitude__isnull', False), ('reason', '')), _connector='OR'), name='chk_sea_places_found_or_why')],
            },
        ),
    ]
