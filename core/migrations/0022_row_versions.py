"""`core_row_versions` (core.versions), `core_kept_tables` and the functions a kept table's triggers call
(core.operations.KeepVersions):
- core_row_version(key): an AFTER ROW trigger's function. A delete or an update (or an insert of an id that still has
  one: rows reloaded with their versions) closes the row's version open (its
  `valid_to`, the moment of the change's transaction, never before the version's own start); an insert or an update
  opens the next, with the row's values whole (to_jsonb). `key` names the primary key's column. It writes the one
  versions table, `public.core_row_versions`, by its schema: never a temporary table of the same name;
- core_row_versions_truncated(): a TRUNCATE fires no row trigger, so the statement trigger closes every version open of
  its table.
Both run as their owner (SECURITY DEFINER), so the app's role keeps the versions although it may not write them
(deploy/db/sql/grants.sql). No two versions of a row overlap (the exclusion constraint, on btree_gist, which roles.sql
makes on a farm's server and hr/0002 asks for too)."""
import core.ranges
import django.contrib.postgres.constraints
from django.contrib.postgres.operations import BtreeGistExtension
from django.db import migrations, models

FUNCTIONS = r"""
CREATE FUNCTION core_row_version() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    at timestamptz := transaction_timestamp();
    began timestamptz;
BEGIN
    -- the version open of the row (an insert of an id that still has one, a reload of rows and their versions
    -- together, closes it too: a row has one version at a moment)
    UPDATE public.core_row_versions SET valid_to = GREATEST(at, valid_from)
     WHERE table_name = TG_TABLE_NAME AND valid_to IS NULL
       AND row_id = (CASE WHEN TG_OP = 'INSERT' THEN to_jsonb(NEW) ELSE to_jsonb(OLD) END) ->> TG_ARGV[0]
    RETURNING valid_to INTO began;
    at := GREATEST(at, began);
    IF TG_OP <> 'DELETE' THEN
        INSERT INTO public.core_row_versions (table_name, row_id, valid_from, data)
        VALUES (TG_TABLE_NAME, to_jsonb(NEW) ->> TG_ARGV[0], at, to_jsonb(NEW));
    END IF;
    RETURN NULL;
END
$$;

CREATE FUNCTION core_row_versions_truncated() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    UPDATE public.core_row_versions SET valid_to = GREATEST(transaction_timestamp(), valid_from)
     WHERE table_name = TG_TABLE_NAME AND valid_to IS NULL;
    RETURN NULL;
END
$$;
"""

DROP = """
DROP FUNCTION IF EXISTS core_row_versions_truncated();
DROP FUNCTION IF EXISTS core_row_version();
"""
class Migration(migrations.Migration):

    dependencies = [
        ('core', '0021_production_plan_growth'),
    ]

    operations = [
        BtreeGistExtension(),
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
        migrations.RunSQL(FUNCTIONS, DROP),
    ]
