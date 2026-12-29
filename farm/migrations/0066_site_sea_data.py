"""Where a site's rations read the water temperature (Site.temperature_source: its own measurements, as every site did, or
the open sea's as Copernicus Marine's models have it; a sea cage site only), the depth its sea history is kept at (5 m to begin
with) and how far from the site its sea may be read (30 km to begin with). Schema only: three columns with constant defaults, in the database too, and their checks, which every row meets.
Back, the columns go and every site reads its own measurements."""
import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0065_harvest_purpose'),
    ]

    operations = [
        migrations.AddField(
            model_name='site',
            name='sea_depth_m',
            field=models.PositiveSmallIntegerField(db_default=5, default=5,
                                                   validators=[django.core.validators.MaxValueValidator(200)],
                                                   verbose_name='Depth of the sea data (m)'),
        ),
        migrations.AddField(
            model_name='site',
            name='sea_reach_km',
            field=models.PositiveSmallIntegerField(db_default=30, default=30,
                                                   validators=[django.core.validators.MinValueValidator(1),
                                                               django.core.validators.MaxValueValidator(100)],
                                                   verbose_name='Farthest sea to read (km)'),
        ),
        migrations.AddField(
            model_name='site',
            name='temperature_source',
            field=models.CharField(choices=[('measured', 'Own sensors and water samples'),
                                            ('copernicus', 'Copernicus Marine (sea model)')],
                                   db_default='measured', default='measured', max_length=10,
                                   verbose_name='Temperature for feeding'),
        ),
        migrations.AddConstraint(
            model_name='site',
            constraint=models.CheckConstraint(
                condition=models.Q(('temperature_source', 'measured'),
                                   models.Q(('temperature_source', 'copernicus'), ('type', 'sea_cage')), _connector='OR'),
                name='chk_sites_temperature_source',
                violation_error_message='Only a sea cage site can be fed by the open sea’s temperature.'),
        ),
        migrations.AddConstraint(
            model_name='site',
            constraint=models.CheckConstraint(condition=models.Q(('sea_depth_m__lte', 200)),
                                              name='chk_sites_sea_depth'),
        ),
        migrations.AddConstraint(
            model_name='site',
            constraint=models.CheckConstraint(condition=models.Q(('sea_reach_km__gte', 1), ('sea_reach_km__lte', 100)),
                                              name='chk_sites_sea_reach'),
        ),
    ]
