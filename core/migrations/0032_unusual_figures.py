"""When a figure of the stock looks typed wrong and is asked about (audit STK-12, farm/stock/unusual.py), on the platform
settings' one row: a loss or a recount above a share of the unit's fish (10 %, as the code held it for a recount), and a
weight too far from the estimate (50 %). Schema only: the columns' defaults fill the row. Reversed, the columns go."""
import django.core.validators
from django.db import migrations, models


def _percent(low, high, default, name):
    return models.PositiveSmallIntegerField(default=default, validators=[
        django.core.validators.MinValueValidator(low), django.core.validators.MaxValueValidator(high)], verbose_name=name)


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0031_expiry_warning_days'),
    ]

    operations = [
        migrations.AddField('platformsettings', 'unusual_loss_percent', _percent(
            1, 100, 10, 'Ask about a loss or a recount above (% of the fish)')),
        migrations.AddField('platformsettings', 'unusual_weight_percent', _percent(
            5, 1000, 50, 'Ask about a weight this far from the estimate (%)')),
        *[migrations.AddConstraint('platformsettings', models.CheckConstraint(
            condition=models.Q((f'{name}__gte', low), (f'{name}__lte', high)), name=f'chk_platform_settings_{name}'))
          for name, low, high in (('unusual_loss_percent', 1, 100), ('unusual_weight_percent', 5, 1000))],
    ]
