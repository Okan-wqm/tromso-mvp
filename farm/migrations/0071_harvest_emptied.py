"""That a harvest emptied its unit of the batch, as the person said ("this empties the unit"): HarvestRecord.emptied
(STK-4). A column with a constant default, then the harvests that said so before it: they wrote what the book held beyond
the count as an unaccounted loss of their own, and nothing else writes one. A harvest ticked so that counted exactly the
fish of the book left no trace of the tick and reads "not said", as it did. No other value of any row changes. Back, the
column goes."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0070_batch_number_taken_message'),
    ]

    operations = [
        migrations.AddField(
            model_name='harvestrecord',
            name='emptied',
            field=models.BooleanField(default=False, verbose_name='Emptied the unit of this batch'),
        ),
        migrations.RunSQL(
            "UPDATE harvest_records SET emptied = true WHERE operation_id IN "
            "(SELECT operation_id FROM stock_movements WHERE kind = 'adjustment' AND reason = 'unaccounted_loss')",
            migrations.RunSQL.noop),
    ]
