"""The messages only the ingest holds, kept in its status (REVIEW-followups-1 F1-1): a message kept from a broker
session the broker discarded has no other copy, and its loss lived only in the ingest's memory, so a process death went
uncounted and any restart erased the count.

- `sensors_ingest_status.kept_unwritten`: kept messages not written yet, as the last heartbeat saw them; the next start
  counts those of an unclean end (the process died with them) lost.
- `kept_lost`: kept messages lost before they were written since the installation, carried over the ingest's restarts
  as `poison_total` is; `kept_lost_at`: when it last grew (the heartbeat fails while it is above the last total a
  person acknowledged, sensors 0022).
- The contract's version goes to 3: the ingest writes the new columns (sensors/CONTRACT.md, sensors-ingest/src/config.rs
  `SCHEMA_VERSION`), and refuses any other version.

Going back drops the columns and gives the contract the version 2."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('sensors', '0020_late_limit_60'),
    ]

    operations = [
        migrations.AddField(
            model_name='ingeststatus',
            name='kept_unwritten',
            field=models.BigIntegerField(db_default=0, verbose_name='Kept messages not written yet'),
        ),
        migrations.AddField(
            model_name='ingeststatus',
            name='kept_lost',
            field=models.BigIntegerField(db_default=0, verbose_name='Messages lost while only the ingest held them'),
        ),
        migrations.AddField(
            model_name='ingeststatus',
            name='kept_lost_at',
            field=models.DateTimeField(null=True, verbose_name='Last such message lost at'),
        ),
        migrations.AddConstraint(
            model_name='ingeststatus',
            constraint=models.CheckConstraint(condition=models.Q(('kept_lost__gte', 0), ('kept_unwritten__gte', 0)), name='chk_sensors_ingest_status_kept'),
        ),
        migrations.RunSQL('UPDATE sensors_contract SET schema_version = 3 WHERE id = 1',
                          reverse_sql='UPDATE sensors_contract SET schema_version = 2 WHERE id = 1'),
    ]
