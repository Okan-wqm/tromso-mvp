"""Where a harvest's fish went (11-G4, the coordinator's call of 2026-12-12): HarvestRecord.purpose, food (the default:
every harvest recorded before this was one), destruction or ensilage, held by the database. Schema only: a column with a
constant default (no table rewrite; every row reads food) and its check, which every row meets. Back, the column goes."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0064_plan_time_fast_maximum'),
    ]

    operations = [
        migrations.AddField(
            model_name='harvestrecord',
            name='purpose',
            field=models.CharField(choices=[('food', 'For food'), ('destruction', 'Destroyed, not for food'),
                                            ('ensilage', 'Ensilage, not for food')],
                                   default='food', max_length=12, verbose_name='Where the fish go'),
        ),
        migrations.AddConstraint(
            model_name='harvestrecord',
            constraint=models.CheckConstraint(condition=models.Q(('purpose__in', ['food', 'destruction', 'ensilage'])),
                                              name='chk_harvest_records_purpose'),
        ),
    ]
