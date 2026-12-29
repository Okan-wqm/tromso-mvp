"""Extra leave days of one person, type and year (the audit of 2026-12, LAW-20): one allowance held for everybody and an
unused week vanished on 1 January. A new table: no row is made, and no balance changes, until HR writes one. Going back
drops the table with what was entered in it."""
import uuid

import django.core.validators
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('hr', '0016_working_time_groups'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='LeaveAllowance',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='Created at')),
                ('updated_at', models.DateTimeField(auto_now=True, verbose_name='Updated at')),
                ('version', models.PositiveIntegerField(default=1, verbose_name='Version')),
                ('is_deleted', models.BooleanField(db_index=True, default=False, verbose_name='Deleted')),
                ('deleted_at', models.DateTimeField(blank=True, null=True, verbose_name='Deleted at')),
                ('year', models.PositiveSmallIntegerField(validators=[django.core.validators.MinValueValidator(2000), django.core.validators.MaxValueValidator(2100)], verbose_name='Year')),
                ('days', models.DecimalField(decimal_places=2, max_digits=5, validators=[django.core.validators.MinValueValidator(-366), django.core.validators.MaxValueValidator(366)], verbose_name='Extra days')),
                ('note', models.CharField(max_length=300, verbose_name='Why')),
                ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='Created by')),
                ('deleted_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='Deleted by')),
                ('employee', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='leave_allowances', to='hr.employee', verbose_name='Employee')),
                ('leave_type', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='allowances', to='hr.leavetype', verbose_name='Leave type')),
                ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='Updated by')),
            ],
            options={
                'verbose_name': 'extra leave',
                'verbose_name_plural': 'extra leave',
                'db_table': 'leave_allowances',
                'ordering': ['-year', 'employee__employee_number'],
                'constraints': [models.UniqueConstraint(condition=models.Q(('is_deleted', False)), fields=('employee', 'leave_type', 'year'), name='uq_leave_allowances_person_type_year', violation_error_message='This person already has extra days of this type for the year: change those.'), models.CheckConstraint(condition=models.Q(('days__gte', -366), ('days__lte', 366), models.Q(('days', 0), _negated=True)), name='chk_leave_allowances_days', violation_error_message='Give the number of days, not 0.'), models.CheckConstraint(condition=models.Q(('year__gte', 2000), ('year__lte', 2100)), name='chk_leave_allowances_year'), models.CheckConstraint(condition=models.Q(('note', ''), _negated=True), name='chk_leave_allowances_note')],
            },
        ),
    ]
