"""The keys that still keep what their form held, by age: what the daily clear_kept_sendings reads (core.already,
review D7-6)."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0025_entry_key_sent'),
    ]

    operations = [
        migrations.AddIndex(
            model_name='entrykey',
            index=models.Index(condition=models.Q(('sent__isnull', False)), fields=['created_at'],
                               name='entry_keys_kept_idx'),
        ),
    ]
