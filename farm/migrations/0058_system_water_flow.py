"""How the water of a hatchery's, a nursery's or an "other" system's units flows (the owner, 2026-11-30): such a system may
be a loop (RAS) or flow-through, so its type alone cannot say whether a salinity measured in it serves its units or
whether salt added to one unit reaches the others (farm/models/system.py `System.water_layout`). Every system starts
"not stated", today's safe side (salt reaches every unit, no salinity of the system serves them). Back, the column goes."""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0057_probe_day_catch_ups'),
    ]

    operations = [
        migrations.AddField(
            model_name='system',
            name='water_flow',
            field=models.CharField(blank=True, choices=[('', 'Not stated'), ('recirculating', 'Recirculating'), ('flow_through', 'Flow-through')], default='', help_text='Whether the water of its units comes back to them (recirculating) or passes each tank once and leaves (flow-through). It decides whether a salinity measured in the system counts for its units and whether salt added to one unit reaches the others, so their oxygen in its other unit is worked out with the right salinity. Not stated: salt counts as reaching every unit, and no salinity of the system counts for them.', max_length=20, verbose_name='Water flow'),
        ),
        migrations.AddConstraint(
            model_name='system',
            constraint=models.CheckConstraint(condition=models.Q(('water_flow__in', ['', 'recirculating', 'flow_through'])), name='chk_systems_water_flow', violation_error_message='Choose how the water flows.'),
        ),
    ]
