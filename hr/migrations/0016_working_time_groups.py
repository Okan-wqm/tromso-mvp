"""Working time groups (the audit of 2026-12, LAW-17): one 40-hour week stood for everybody, while the law gives a shorter
one for shift, night and weekend work and lets hours be averaged by a written agreement. A person is in one group or in
none; every person there is gets none, so the company's standard week stays theirs until HR chooses another.

Three groups are made as starting values for HR to confirm and change (the figures of the Working Environment Act § 10-4
and § 10-5, said in `basis`); the averaged one is inactive, since it needs a written agreement first. A group that has
the code already is left alone. Going back takes the column and the table away, with what was entered in them."""
import uuid

import django.core.validators
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

import core.models

SEEDS = (
    {'code': 'SHIFT38', 'name': 'Shift, night or weekend work', 'week_minutes': 2280, 'averaging_weeks': 1,
     'max_day_minutes': 540, 'max_week_minutes': 2880, 'status': 'active',
     'basis': 'Working Environment Act § 10-4 (4). Starting values: confirm them with your agreements.'},
    {'code': 'SHIFT36', 'name': 'Continuous shift work, day and night all week', 'week_minutes': 2160, 'averaging_weeks': 1,
     'max_day_minutes': 540, 'max_week_minutes': 2880, 'status': 'active',
     'basis': 'Working Environment Act § 10-4 (5). Starting values: confirm them with your agreements.'},
    {'code': 'AVERAGED', 'name': 'Averaged hours by written agreement', 'week_minutes': 2400, 'averaging_weeks': 52,
     'max_day_minutes': 600, 'max_week_minutes': 2880, 'status': 'inactive',
     'basis': 'Working Environment Act § 10-5 (1). Only with a written agreement: write its date here, then set it active.'},
)


def seed(apps, schema_editor):
    WorkingTimeGroup = apps.get_model('hr', 'WorkingTimeGroup')
    for values in SEEDS:
        if not WorkingTimeGroup.objects.filter(code=values['code']).exists():
            WorkingTimeGroup.objects.create(**values)


class Migration(migrations.Migration):

    dependencies = [
        ('hr', '0015_working_day_limits'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='WorkingTimeGroup',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='Created at')),
                ('updated_at', models.DateTimeField(auto_now=True, verbose_name='Updated at')),
                ('version', models.PositiveIntegerField(default=1, verbose_name='Version')),
                ('is_deleted', models.BooleanField(db_index=True, default=False, verbose_name='Deleted')),
                ('deleted_at', models.DateTimeField(blank=True, null=True, verbose_name='Deleted at')),
                ('name', models.CharField(max_length=100, verbose_name='Name')),
                ('code', models.CharField(max_length=20, validators=[django.core.validators.RegexValidator('^[A-Z0-9_-]+$', 'Use capital letters, digits, hyphens and underscores only.')], verbose_name='Code')),
                ('week_minutes', models.PositiveIntegerField(validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(10080)], verbose_name='Week (minutes)')),
                ('averaging_weeks', models.PositiveSmallIntegerField(default=1, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(52)], verbose_name='Averaged over (weeks)')),
                ('max_day_minutes', models.PositiveIntegerField(default=540, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(1440)], verbose_name='Longest day (minutes)')),
                ('max_week_minutes', models.PositiveIntegerField(default=2880, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(10080)], verbose_name='Longest single week (minutes)')),
                ('basis', models.CharField(blank=True, max_length=300, verbose_name='Basis')),
                ('status', models.CharField(choices=[('active', 'Active'), ('inactive', 'Inactive')], default='active', max_length=10, verbose_name='Status')),
                ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='Created by')),
                ('deleted_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='Deleted by')),
                ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='Updated by')),
            ],
            options={
                'verbose_name': 'working time group',
                'verbose_name_plural': 'working time groups',
                'db_table': 'working_time_groups',
                'ordering': ['name'],
            },
            bases=(core.models.CodedMixin, models.Model),
        ),
        migrations.AddConstraint(
            model_name='workingtimegroup',
            constraint=models.UniqueConstraint(condition=models.Q(('is_deleted', False)), fields=('code',), name='uq_working_time_groups_code_live', violation_error_message='Another working time group already uses this code.'),
        ),
        migrations.AddConstraint(
            model_name='workingtimegroup',
            constraint=models.CheckConstraint(condition=models.Q(('code__regex', '^[A-Z0-9_-]+$')), name='chk_working_time_groups_code', violation_error_message='Use capital letters, digits, hyphens and underscores only.'),
        ),
        migrations.AddConstraint(
            model_name='workingtimegroup',
            constraint=models.CheckConstraint(condition=models.Q(('max_week_minutes__lte', 10080), ('week_minutes__gte', 1), ('week_minutes__lte', models.F('max_week_minutes'))), name='chk_working_time_groups_week', violation_error_message='The longest single week cannot be shorter than the week.'),
        ),
        migrations.AddConstraint(
            model_name='workingtimegroup',
            constraint=models.CheckConstraint(condition=models.Q(('averaging_weeks__gte', 1), ('averaging_weeks__lte', 52)), name='chk_working_time_groups_averaging', violation_error_message='The hours are averaged over 1 to 52 weeks.'),
        ),
        migrations.AddConstraint(
            model_name='workingtimegroup',
            constraint=models.CheckConstraint(condition=models.Q(('max_day_minutes__gte', 1), ('max_day_minutes__lte', 1440)), name='chk_working_time_groups_day', violation_error_message='The longest day is between 1 and 1440 minutes.'),
        ),
        migrations.AddConstraint(
            model_name='workingtimegroup',
            constraint=models.CheckConstraint(condition=models.Q(('status__in', ['active', 'inactive'])), name='chk_working_time_groups_status'),
        ),
        migrations.AddField(
            model_name='employee',
            name='working_time_group',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='employees', to='hr.workingtimegroup', verbose_name='Working time group'),
        ),
        migrations.RunPython(seed, migrations.RunPython.noop),
    ]
