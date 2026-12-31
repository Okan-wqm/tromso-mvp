"""How long before a share of an experiment ends its lead is told so, the platform owner's to set: a week until another is
set. Schema only: the column's default fills the one row. Reversed, the column goes."""
import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0045_audit_log_by_person'),
    ]

    operations = [
        migrations.AddField(
            model_name='platformsettings',
            name='share_ending_days',
            field=models.PositiveSmallIntegerField(default=7, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(90)], verbose_name='The lead is told before a share ends (days)'),
        ),
        migrations.AddConstraint(
            model_name='platformsettings',
            constraint=models.CheckConstraint(condition=models.Q(('share_ending_days__gte', 1), ('share_ending_days__lte', 90)), name='chk_platform_settings_share_ending_days'),
        ),
    ]
