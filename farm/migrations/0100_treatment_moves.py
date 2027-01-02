"""What was said of a course when fish of it were moved in the middle of it (farm/health/courses.py): whether it goes on in the unit
they came to, and who goes on with it. Nothing is written for a move of before this: nobody was asked, and the unit's health part
says so."""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

from core.operations import WrittenOnce


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0099_withdrawal_cases'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='TreatmentMove',
            fields=[
                ('id', models.BigAutoField(primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='Recorded at')),
                ('goes_on', models.BooleanField(verbose_name='The course goes on there')),
                ('carried_on_by', models.CharField(blank=True, max_length=200, verbose_name='Who goes on with it')),
                ('created_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='Recorded by')),
                ('operation', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='course_moves', to='farm.stockoperation', verbose_name='Operation')),
                ('treatment', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='moves', to='farm.treatment', verbose_name='Treatment')),
                ('unit', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='farm.tank', verbose_name='Moved to')),
            ],
            options={
                'verbose_name': 'course under way at a move',
                'verbose_name_plural': 'courses under way at a move',
                'db_table': 'treatment_moves',
                'ordering': ['id'],
                'constraints': [models.UniqueConstraint(fields=('treatment', 'operation', 'unit'), name='uq_treatment_moves_once'), models.CheckConstraint(condition=models.Q(models.Q(('goes_on', True), models.Q(('carried_on_by', ''), _negated=True)), models.Q(('carried_on_by', ''), ('goes_on', False)), _connector='OR'), name='chk_treatment_moves_by', violation_error_message='Say who goes on with the course.')],
            },
        ),
        WrittenOnce('treatment_moves'),
    ]
