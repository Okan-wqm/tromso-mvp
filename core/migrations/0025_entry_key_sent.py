"""What a create form held when it was sent, kept with its key (core.already, review D5-1)."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0023_field_defaults_read_the_code_clock'),
    ]

    operations = [
        migrations.AddField(
            model_name='entrykey',
            name='sent',
            field=models.JSONField(blank=True, null=True),
        ),
    ]
