"""How long passes between two courses of a chitin synthesis inhibitor in the feed on a site, the platform owner's to change, with
the law's value (LAW-11; akvakulturdriftsforskriften § 15a: six months). Schema only: the column's default fills the one row.
Reversed, the column goes."""
import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0038_sea_site_limits'),
    ]

    operations = [
        migrations.AddField(
            model_name='platformsettings',
            name='chitin_months',
            field=models.PositiveSmallIntegerField(default=6, validators=[django.core.validators.MinValueValidator(6), django.core.validators.MaxValueValidator(36)], verbose_name='Between two courses of a chitin synthesis inhibitor in the feed on a site (months)'),
        ),
        migrations.AddConstraint(
            model_name='platformsettings',
            constraint=models.CheckConstraint(condition=models.Q(('chitin_months__gte', 6), ('chitin_months__lte', 36)), name='chk_platform_settings_chitin_months'),
        ),
    ]
