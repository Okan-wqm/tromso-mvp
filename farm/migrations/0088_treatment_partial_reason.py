"""Why sea lice are treated in some of a site's units only (LAW-15; lakselusforskriften § 9). Schema only: a treatment recorded
before says nothing, as it did. Reversed, the column goes."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0087_lice_rules'),
    ]

    operations = [
        migrations.AddField(
            model_name='treatment',
            name='partial_reason',
            field=models.CharField(blank=True, max_length=500, verbose_name='Why not every unit of the site'),
        ),
    ]
