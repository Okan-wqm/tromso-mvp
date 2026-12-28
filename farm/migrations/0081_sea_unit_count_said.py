"""The tick "above what the unit or its system may hold" answers for the fish one unit at sea may hold too (LAW-9): its words
only, no column."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0080_water_type_ack'),
    ]

    operations = [
        migrations.AlterField(
            model_name='stockoperation',
            name='over_capacity_ack',
            field=models.BooleanField(default=False, verbose_name='More fish than the unit or its system may hold, accepted'),
        ),
    ]
