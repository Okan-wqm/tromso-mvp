"""The copies of prescriptions, kept with their treatments and written once (farm/health/prescriptions.py)."""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

from core.operations import WrittenOnce


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0103_sedated_for_a_sample'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='PrescriptionCopy',
            fields=[
                ('id', models.BigAutoField(primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='Recorded at')),
                ('file', models.FileField(upload_to='farm/prescriptions/', verbose_name='Copy of the prescription')),
                ('file_name', models.CharField(max_length=255, verbose_name='File name')),
                ('file_size', models.PositiveIntegerField(verbose_name='File size (bytes)')),
                ('digest', models.CharField(max_length=64, verbose_name='SHA-256 of the file')),
                ('created_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='Recorded by')),
                ('treatment', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='prescription_copies', to='farm.treatment', verbose_name='Treatment')),
            ],
            options={
                'verbose_name': 'copy of a prescription',
                'verbose_name_plural': 'copies of prescriptions',
                'db_table': 'prescription_copies',
                'ordering': ['id'],
                'constraints': [models.UniqueConstraint(fields=('treatment', 'digest'), name='uq_prescription_copies_file')],
            },
        ),
        WrittenOnce('prescription_copies'),
    ]
