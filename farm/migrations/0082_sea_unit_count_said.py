"""The tick "above what the unit or its system may hold" answers for the law's limits of a unit at sea (LAW-7, LAW-9) and for
what the site's permits allow (LAW-8) too: its words only, no column."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0081_loop_periods'),
    ]

    operations = [
        migrations.AlterField(
            model_name='stockoperation',
            name='over_capacity_ack',
            field=models.BooleanField(default=False, verbose_name='More fish than the unit, its system or its site may hold, accepted'),
        ),
    ]
