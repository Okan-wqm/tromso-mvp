"""The health controls a site has in a year (LAW-16): the table, and what akvakulturdriftsforskriften states (FOR-2008-06-17-822,
read on lovdata.no on 2026-11-03): § 62 juveniles, § 50a food fish, § 50 broodstock. "More than 3 000" is from 3 001 fish; the text
leaves exactly 50 000 food fish without a number, which is asked the higher one. From here on they are rows a person may edit
(Setup › Reference data › Health controls), every change logged there. What a migration writes is not in the activity log."""
import django.core.validators
import django.db.models.deletion
import uuid
from django.conf import settings
from django.db import migrations, models

SECTION = 'Akvakulturdriftsforskriften § '
# (production form, from this many fish, controls a year, the last at most so many days before a live delivery, section)
RULES = [('settefisk', 0, 12, 21, '62'), ('matfisk', 3001, 4, None, '50a'), ('matfisk', 50000, 6, None, '50a'),
         ('matfisk', 1000000, 12, None, '50a'), ('stamfisk', 0, 6, None, '50'), ('stamfisk', 50, 12, None, '50')]


def write(apps, schema_editor):
    HealthControlRule = apps.get_model('farm', 'HealthControlRule')
    for form, fish, per_year, days, section in RULES:
        HealthControlRule.objects.create(id=uuid.uuid4(), production_form=form, from_fish=fish, per_year=per_year,
                                         before_delivery_days=days, reference=SECTION + section)


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0088_treatment_partial_reason'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='HealthControlRule',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='Created at')),
                ('updated_at', models.DateTimeField(auto_now=True, verbose_name='Updated at')),
                ('version', models.PositiveIntegerField(default=1, verbose_name='Version')),
                ('is_deleted', models.BooleanField(db_index=True, default=False, verbose_name='Deleted')),
                ('deleted_at', models.DateTimeField(blank=True, null=True, verbose_name='Deleted at')),
                ('production_form', models.CharField(choices=[('settefisk', 'Juveniles (settefisk)'), ('matfisk', 'Food fish (matfisk)'), ('stamfisk', 'Broodstock (stamfisk)')], max_length=10, verbose_name='Production form')),
                ('from_fish', models.PositiveIntegerField(default=0, validators=[django.core.validators.MaxValueValidator(100000000)], verbose_name='From (fish)')),
                ('per_year', models.PositiveSmallIntegerField(validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(366)], verbose_name='Health controls a year')),
                ('before_delivery_days', models.PositiveSmallIntegerField(blank=True, null=True, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(366)], verbose_name='Before a live delivery, the last one at most (days) old')),
                ('reference', models.CharField(blank=True, max_length=500, verbose_name='Source')),
                ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='Created by')),
                ('deleted_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='Deleted by')),
                ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='Updated by')),
            ],
            options={
                'verbose_name': 'health control rule',
                'verbose_name_plural': 'health control rules',
                'db_table': 'health_control_rules',
                'ordering': ['-production_form', 'from_fish'],
                'constraints': [models.UniqueConstraint(condition=models.Q(('is_deleted', False)), fields=('production_form', 'from_fish'), name='uq_health_control_rules_live', violation_error_message='This production form already has a rule from this number of fish.'), models.CheckConstraint(condition=models.Q(('production_form__in', ['settefisk', 'matfisk', 'stamfisk'])), name='chk_health_control_rules_form'), models.CheckConstraint(condition=models.Q(('per_year__gte', 1), ('per_year__lte', 366)), name='chk_health_control_rules_per_year'), models.CheckConstraint(condition=models.Q(('before_delivery_days__isnull', True), models.Q(('before_delivery_days__gte', 1), ('before_delivery_days__lte', 366)), _connector='OR'), name='chk_health_control_rules_delivery')],
            },
        ),
        migrations.RunPython(write, migrations.RunPython.noop),
    ]
