"""A species' optimum temperature for rations (the owner, 2026-12-01; farm/feeding/ration.py StandIn): what a ration of
the species is read at where no temperature is measured and no temperature profile is in force; empty for every species
(the catalogue never fills it in), 0 to 40 °C (a database check). Back, the column goes."""
import django.core.validators
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0059_basis_from_conductivity'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='species',
            name='optimum_temperature_c',
            field=models.DecimalField(blank=True, decimal_places=1, max_digits=4, null=True, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(40)], verbose_name='Optimum temperature for rations (°C)'),
        ),
        migrations.AddConstraint(
            model_name='species',
            constraint=models.CheckConstraint(condition=models.Q(('optimum_temperature_c__gte', 0), ('optimum_temperature_c__lte', 40)), name='chk_species_optimum_temperature'),
        ),
    ]
