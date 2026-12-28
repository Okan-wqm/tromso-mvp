"""Three limits a farm changes, on the platform settings' one row (they were constants in the code): above which share of the
fish's biomass a day's feed is asked again (10 %), and after how many days without a measured weight the pages say "Weigh
soon" (14) and "Weigh now" (28). The defaults are the values in force until now, so nothing changes until the owner sets
another. Schema only: the columns' defaults fill the row; the table's versions are not kept. Reversed, the columns go."""
import django.core.validators
from django.db import migrations, models


def days(low, high, default, label):
    return models.PositiveSmallIntegerField(default=default, verbose_name=label, validators=[
        django.core.validators.MinValueValidator(low), django.core.validators.MaxValueValidator(high)])


def between(name, low, high):
    return migrations.AddConstraint(
        model_name='platformsettings',
        constraint=models.CheckConstraint(condition=models.Q((f'{name}__gte', low), (f'{name}__lte', high)),
                                          name=f'chk_platform_settings_{name}'))


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0035_unusual_figures'),
    ]

    operations = [
        migrations.AddField('platformsettings', 'feeding_ack_percent', days(
            1, 100, 10, 'Feeding: a day’s feed above this much of the biomass is asked again (%)')),
        migrations.AddField('platformsettings', 'weigh_soon_days', days(
            1, 365, 14, 'Feeding: “Weigh soon” after this many days without a measured weight')),
        migrations.AddField('platformsettings', 'weigh_now_days', days(
            1, 365, 28, 'Feeding: “Weigh now” after this many days without a measured weight')),
        between('feeding_ack_percent', 1, 100),
        between('weigh_soon_days', 1, 365),
        between('weigh_now_days', 1, 365),
        migrations.AddConstraint(
            model_name='platformsettings',
            constraint=models.CheckConstraint(
                condition=models.Q(('weigh_soon_days__lt', models.F('weigh_now_days'))),
                name='chk_platform_settings_weigh_order',
                violation_error_message='“Weigh soon” comes before “Weigh now”.')),
    ]
