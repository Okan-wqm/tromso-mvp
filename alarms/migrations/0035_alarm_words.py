"""What an alarm's summary is made of, kept beside it (Alarm.words, core.sentences): its msgids with their values, so a page
and a message say it in their reader's language. The alarms already written keep their English summary and no parts: what
they were made of is not in their text. A column that may be empty, so no row is rewritten; back, the column goes."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('alarms', '0034_clear_cause_handed_over'),
    ]

    operations = [
        migrations.AddField(
            model_name='alarm',
            name='words',
            field=models.JSONField(blank=True, editable=False, null=True, verbose_name='What, in parts'),
        ),
    ]
