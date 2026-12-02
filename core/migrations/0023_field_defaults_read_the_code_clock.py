"""The fields whose default is now name core.models.now (timezone.now looked up when a row is made), not timezone.now
itself: the same moment in production, and the clock the code reads in a test (README, Tests). No column changes."""

import core.models
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0022_row_versions'),
    ]

    operations = [
        migrations.AlterField(
            model_name='accessevent',
            name='at',
            field=models.DateTimeField(default=core.models.now, verbose_name='When'),
        ),
        migrations.AlterField(
            model_name='accountmail',
            name='alive_at',
            field=models.DateTimeField(default=core.models.now),
        ),
    ]
