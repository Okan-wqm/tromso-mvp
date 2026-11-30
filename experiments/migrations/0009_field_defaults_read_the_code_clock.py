"""The fields whose default is now name core.models.now (timezone.now looked up when a row is made), not timezone.now
itself: the same moment in production, and the clock the code reads in a test (README, Tests). No column changes."""

import core.models
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('experiments', '0008_cells_zone'),
    ]

    operations = [
        migrations.AlterField(
            model_name='experimentshare',
            name='valid_from',
            field=models.DateTimeField(default=core.models.now, verbose_name='From'),
        ),
    ]
