"""The sea-lice limits on file (LAW-14, F8): the table, and what lakselusforskriften states for its two areas (FOR-2012-12-05-1140,
last amended by FOR-2023-12-14-2087, read on lovdata.no on 2026-11-03): § 8 the limits, Vedlegg 1 points 2 and 3 the fish examined
in each cage. They were constants of the code; from here on they are rows a person may edit (Setup › Reference data › Sea-lice
limits), every change logged there. The strictest row that holds in a week counts, so the spring weeks' rows stand beside the
whole year's. What a migration writes is not in the activity log."""
import django.core.validators
import django.db.models.deletion
import uuid
from decimal import Decimal
from django.conf import settings
from django.db import migrations, models

LIMIT, SAMPLE = 'limit', 'sample'
LIMITS_FROM, SAMPLES_FROM = 'Lakselusforskriften § 8', 'Lakselusforskriften, vedlegg 1 punkt 2 og 3'
# (what it sets, area, first week, last week, value, source)
RULES = [
    (LIMIT, 'south', 1, 53, '0.5', LIMITS_FROM), (LIMIT, 'south', 16, 21, '0.2', LIMITS_FROM),
    (LIMIT, 'north', 1, 53, '0.5', LIMITS_FROM), (LIMIT, 'north', 21, 26, '0.2', LIMITS_FROM),
    (SAMPLE, 'south', 1, 53, '10', SAMPLES_FROM), (SAMPLE, 'south', 14, 21, '20', SAMPLES_FROM),
    (SAMPLE, 'north', 1, 53, '10', SAMPLES_FROM), (SAMPLE, 'north', 19, 26, '20', SAMPLES_FROM),
]


def write(apps, schema_editor):
    LiceRule = apps.get_model('farm', 'LiceRule')
    for kind, area, first, last, value, reference in RULES:
        LiceRule.objects.create(id=uuid.uuid4(), kind=kind, area=area, first_week=first, last_week=last,
                                value=Decimal(value), reference=reference)


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0086_event_assessments'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='LiceRule',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='Created at')),
                ('updated_at', models.DateTimeField(auto_now=True, verbose_name='Updated at')),
                ('version', models.PositiveIntegerField(default=1, verbose_name='Version')),
                ('is_deleted', models.BooleanField(db_index=True, default=False, verbose_name='Deleted')),
                ('deleted_at', models.DateTimeField(blank=True, null=True, verbose_name='Deleted at')),
                ('kind', models.CharField(choices=[('limit', 'Limit: adult female lice per fish'), ('sample', 'Sample: fish examined in each cage')], max_length=10, verbose_name='What it sets')),
                ('area', models.CharField(blank=True, choices=[('south', 'Nord-Trøndelag and southwards'), ('north', 'Nordland, Troms and Finnmark')], max_length=10, verbose_name='Area')),
                ('first_week', models.PositiveSmallIntegerField(default=1, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(53)], verbose_name='First week')),
                ('last_week', models.PositiveSmallIntegerField(default=53, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(53)], verbose_name='Last week')),
                ('value', models.DecimalField(decimal_places=3, max_digits=7, validators=[django.core.validators.MinValueValidator(Decimal('0.001')), django.core.validators.MaxValueValidator(1000)], verbose_name='Value')),
                ('in_place', models.BooleanField(default=False, verbose_name='In place of the area’s value')),
                ('valid_from', models.DateField(blank=True, null=True, verbose_name='Holds from')),
                ('valid_to', models.DateField(blank=True, null=True, verbose_name='Holds to')),
                ('reference', models.CharField(blank=True, max_length=500, verbose_name='Source or decision')),
                ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='Created by')),
                ('deleted_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='Deleted by')),
                ('site', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='lice_rules', to='farm.site', verbose_name='Site')),
                ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='Updated by')),
            ],
            options={
                'verbose_name': 'sea-lice limit',
                'verbose_name_plural': 'sea-lice limits',
                'db_table': 'lice_rules',
                'ordering': ['kind', models.OrderBy(models.F('site__name'), nulls_first=True), '-area', 'first_week', '-last_week'],
                'constraints': [models.CheckConstraint(condition=models.Q(('kind__in', ['limit', 'sample'])), name='chk_lice_rules_kind'), models.CheckConstraint(condition=models.Q(models.Q(('area', ''), ('site__isnull', False)), models.Q(('area__in', ['south', 'north']), ('site__isnull', True)), _connector='OR'), name='chk_lice_rules_place', violation_error_message='A rule is of one area or of one site: choose one of the two.'), models.CheckConstraint(condition=models.Q(('first_week__gte', 1), ('first_week__lte', models.F('last_week')), ('last_week__lte', 53)), name='chk_lice_rules_weeks', violation_error_message='The weeks go from the first to the last, 1 to 53. For weeks over the new year, add two rows.'), models.CheckConstraint(condition=models.Q(('value__gt', 0)), name='chk_lice_rules_value'), models.CheckConstraint(condition=models.Q(('valid_to__isnull', True), ('valid_from__isnull', True), ('valid_to__gte', models.F('valid_from')), _connector='OR'), name='chk_lice_rules_days', violation_error_message='The last day cannot be before the first.'), models.CheckConstraint(condition=models.Q(('in_place', False), models.Q(('site__isnull', False), ('valid_from__isnull', False), models.Q(('reference', ''), _negated=True)), _connector='OR'), name='chk_lice_rules_in_place', violation_error_message='A value that replaces the area’s is a decision of Mattilsynet or a zone’s rule: choose the site and give the decision’s reference and the day it holds from.'), models.CheckConstraint(condition=models.Q(('kind', 'limit'), ('value__gte', 1), _connector='OR'), name='chk_lice_rules_sample', violation_error_message='A sample is a whole number of fish.')],
            },
        ),
        # taken back with the table
        migrations.RunPython(write, migrations.RunPython.noop),
    ]
