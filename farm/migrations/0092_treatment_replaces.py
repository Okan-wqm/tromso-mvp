"""A treatment entered again in place of a voided one, corrected (the suggestions, C5): the link stock and feedings have already.
Schema only: which treatment was recorded for which voided one before is known to nobody. Reversed, the links go."""
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0091_rows_written_once'),
    ]

    operations = [
        migrations.AddField(
            model_name='treatment',
            name='replaces',
            field=models.OneToOneField(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.PROTECT,
                                       related_name='entered_again_as', to='farm.treatment',
                                       verbose_name='Entered again in place of'),
        ),
    ]
