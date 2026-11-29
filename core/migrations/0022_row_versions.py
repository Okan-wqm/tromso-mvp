"""`core_row_versions` (core.versions) and `core_kept_tables`. The functions that write the versions, and their
triggers, are made with the tables they keep (core.operations.version_triggers, farm migration 0056): each a
core.operations.DefinerTrigger, run as its owner and callable by no one else. No two versions of a row overlap (the
exclusion constraint, on btree_gist, which roles.sql makes on a farm's server and hr/0002 asks for too)."""
import core.ranges
import django.contrib.postgres.constraints
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0021_production_plan_growth'),
    ]

    operations = [
        # asked, never taken back: other tables' exclusion constraints depend on it, and on a farm roles.sql made it
        migrations.RunSQL('CREATE EXTENSION IF NOT EXISTS btree_gist', migrations.RunSQL.noop),
        migrations.CreateModel(
            name='KeptTable',
            fields=[
                ('table_name', models.CharField(max_length=63, primary_key=True, serialize=False, verbose_name='Table')),
                ('kept_since', models.DateTimeField(verbose_name='Kept since')),
            ],
            options={
                'verbose_name': 'kept table',
                'verbose_name_plural': 'kept tables',
                'db_table': 'core_kept_tables',
            },
        ),
        migrations.CreateModel(
            name='RowVersion',
            fields=[
                ('id', models.BigAutoField(primary_key=True, serialize=False)),
                ('table_name', models.CharField(max_length=63, verbose_name='Table')),
                ('row_id', models.CharField(max_length=64, verbose_name='Row')),
                ('valid_from', models.DateTimeField(verbose_name='Valid from')),
                ('valid_to', models.DateTimeField(blank=True, null=True, verbose_name='Valid to')),
                ('data', models.JSONField(verbose_name='Values')),
            ],
            options={
                'verbose_name': 'row version',
                'verbose_name_plural': 'row versions',
                'db_table': 'core_row_versions',
                'constraints': [models.CheckConstraint(condition=models.Q(('valid_to__isnull', True), ('valid_to__gte', models.F('valid_from')), _connector='OR'), name='chk_core_row_versions_span'), django.contrib.postgres.constraints.ExclusionConstraint(expressions=[(models.F('table_name'), '='), (models.F('row_id'), '='), (core.ranges.InstantRange(models.F('valid_from'), models.F('valid_to'), models.Value('[)')), '&&')], name='excl_core_row_versions_span')],
            },
        ),
    ]
