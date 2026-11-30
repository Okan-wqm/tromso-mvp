"""A person's acknowledgement of the messages lost while only the ingest held them (REVIEW-followups-2 F2-1): the total
they looked at, who and when. The heartbeat fails while the ingest's `kept_lost` is above the last acknowledged total, so
a loss is cleared by a person, never by the clock: one loss no longer holds the farm's heartbeat red for a day.

Django's own table: the ingest never reads it, so the contract keeps its version (3). Going back drops it; the
heartbeat of that release fails on a loss within its window instead."""
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('sensors', '0021_ingest_kept'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='KeptLossAck',
            fields=[
                ('id', models.BigAutoField(primary_key=True, serialize=False)),
                ('total', models.BigIntegerField(verbose_name='Messages lost, acknowledged up to')),
                ('acknowledged_at', models.DateTimeField(auto_now_add=True, verbose_name='Acknowledged at')),
                ('acknowledged_by', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='Acknowledged by')),
            ],
            options={
                'verbose_name': 'acknowledged loss of kept messages',
                'verbose_name_plural': 'acknowledged losses of kept messages',
                'db_table': 'sensors_kept_loss_acks',
                'ordering': ['-id'],
                'default_permissions': (),
                'constraints': [models.CheckConstraint(condition=models.Q(('total__gte', 1)), name='chk_sensors_kept_loss_acks_total')],
            },
        ),
    ]
