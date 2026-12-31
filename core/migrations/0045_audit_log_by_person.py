"""The activity log by person: a person's entries and the list of who has written any, without reading the whole log (ten years
are three million entries). An index only: no row is changed; on such a log it takes the migration some seconds."""
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('core', '0044_calibration_said_ahead'),
    ]
    operations = [
        migrations.AddIndex(
            model_name='auditlog',
            index=models.Index(fields=['user_name', '-created_at'], name='audit_log_person_idx'),
        ),
    ]
