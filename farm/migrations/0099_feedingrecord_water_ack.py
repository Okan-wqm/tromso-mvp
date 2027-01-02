from django.db import migrations, models


class Migration(migrations.Migration):
    """A feeding recorded although the unit's water said do not feed keeps that it was gone past (farm/feeding/meal_water.py). Every
    feeding there is was recorded before it was asked: none went past anything."""

    dependencies = [
        ('farm', '0097_outlet_share_said'),
    ]

    operations = [
        migrations.AddField(
            model_name='feedingrecord',
            name='water_ack',
            field=models.BooleanField(default=False, verbose_name='Fed although the water said do not feed'),
        ),
    ]
