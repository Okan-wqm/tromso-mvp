"""Fish destroyed at the site or taken to an ensilage tank go to no slaughterhouse: their harvest was refused without one, so a
place the fish never went to was recorded (HRV-LATE-1). The facility stays required of fish for food and of fish sorted out at
the slaughterhouse, by the database too (farm.models.harvest.needs_facility). No row is written, and every row there has its
facility. Reversed, it stops at the first harvest recorded without one: enter those again with a facility first."""
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0095_water_sample_replaces'),
    ]

    operations = [
        migrations.AlterField(
            model_name='harvestrecord',
            name='facility',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                                    related_name='harvests', to='farm.slaughterfacility',
                                    verbose_name='Slaughter facility'),
        ),
        migrations.AddConstraint(
            model_name='harvestrecord',
            constraint=models.CheckConstraint(
                condition=(models.Q(facility__isnull=False)
                           | models.Q(purpose__in=('destruction', 'ensilage')) & ~models.Q(loss_reason='slaughter_reject')),
                name='chk_harvest_records_facility',
                violation_error_message='Fish for food, and fish sorted out at the slaughterhouse, name their slaughter '
                                        'facility.'),
        ),
    ]
