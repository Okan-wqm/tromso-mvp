"""The sedative named in the dialog of a sea-lice count or a weighing makes a treatment that says which (farm.health.services.sampled)."""

from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0102_acknowledged_before_it'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='treatment',
            name='sampled_for',
            field=models.CharField(blank=True, choices=[('lice_count', 'Sedation at a sea-lice count'), ('weighing', 'Sedation at a weighing')], editable=False, max_length=20, verbose_name='Sedated for a sample'),
        ),
        migrations.AddConstraint(
            model_name='treatment',
            constraint=models.CheckConstraint(condition=models.Q(('sampled_for', ''), models.Q(('reason', 'sedation'), ('sampled_for__in', ['lice_count', 'weighing'])), _connector='OR'), name='chk_treatments_sampled_for'),
        ),
    ]
