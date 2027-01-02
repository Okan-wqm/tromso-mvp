"""Whether a CO₂ nobody measured, worked out past the critical limit, is critical by itself, the platform owner's to set: off, so
it is a warning. Schema only: the column's default fills the one row, and nothing said of a measured value changes. Reversed, the
column goes."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0055_round_named_until_hour'),
    ]

    operations = [
        migrations.AddField(
            model_name='platformsettings',
            name='calculated_co2_counts',
            field=models.BooleanField(default=False, verbose_name='A calculated CO₂ past the critical limit is critical'),
        ),
    ]
