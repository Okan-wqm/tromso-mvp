"""A water sample entered again in place of another, corrected (the suggestions, C5): the link stock, feedings and treatments have
already. The sample's id and no foreign key: water_measurements is a hypertable. Which sample was recorded for which voided one before is
known to nobody, so no row is written; the column is part of what the database holds never edited (0091). Reversed, the links go."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0094_water_ask_change'),
    ]

    operations = [
        migrations.AddField(
            model_name='watermeasurement',
            name='replaces',
            field=models.UUIDField(blank=True, editable=False, null=True, verbose_name='Entered again in place of'),
        ),
        migrations.AddIndex(
            model_name='watermeasurement',
            index=models.Index(condition=models.Q(('replaces__isnull', False)), fields=['replaces'], name='water_meas_replaces_idx'),
        ),
    ]
