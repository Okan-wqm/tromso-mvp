"""A share starts at the database's clock (db_default Now(), its INSERT's statement time), the clock its window is judged on
(experiments.sealing.live, Now()), not at a moment the code read: hours apart wherever the two clocks differ (a held clock
in a test, the midnight check)."""

import django.db.models.functions.datetime
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('experiments', '0008_cells_zone'),
    ]

    operations = [
        migrations.AlterField(
            model_name='experimentshare',
            name='valid_from',
            field=models.DateTimeField(db_default=django.db.models.functions.datetime.Now(), verbose_name='From'),
        ),
    ]
