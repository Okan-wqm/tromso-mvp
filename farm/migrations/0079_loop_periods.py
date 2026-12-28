"""What a unit was in, over time (FAC-1), the same of a system's parent (FAC-V1), and since when a sampling point is
inactive (FAC-V2): so a move, another parent or a replaced point changes no day before it.

Every unit and every system there is, deleted ones too, gets one row: what it is in now, from always to still. So every
figure is the day after as it was the day before; no earlier move is guessed from the activity log's labels (`manage.py
loop_changes` lists them, for the farm to correct on the unit's form). A point inactive now has no date: it stays out of
every day, as it was.

The triggers hold the tables to the links whatever writes them (a queryset update, an import, SQL): `tanks.system_id` or
`systems.parent_id` changed to what the open row does not say closes that row and opens the next, at the database's
clock (`clock_timestamp()`: two moves of one transaction are two moments). farm/loops.py writes the rows before the link, so
its moves are found said and left. A point's `inactive_since` is stamped as its flag is cleared, kept while it stays
inactive, and emptied as it is made active again.

Back, the tables, the column and the triggers go, and with them every past stay but the last one."""
import django.contrib.postgres.constraints
import django.contrib.postgres.fields.ranges
import django.db.models.deletion
import django.db.models.expressions
from django.db import migrations, models

import core.ranges
from core.operations import TrackRev

# (the periods' table, whose rows, the owner's column in it, what it was in, the link on the owner's row)
KEPT = (('unit_system_periods', 'tanks', 'unit_id', 'system_id', 'system_id'),
        ('system_parent_periods', 'systems', 'system_id', 'parent_id', 'parent_id'))

FIRST_ROWS = 'INSERT INTO {periods} ({owner}, {within}) SELECT id, {link} FROM {table}'

KEEP = """
CREATE FUNCTION {periods}_keep() RETURNS trigger LANGUAGE plpgsql AS $f$
DECLARE
    held {periods}%ROWTYPE;
    at timestamptz := clock_timestamp();
BEGIN
    SELECT * INTO held FROM {periods} WHERE {owner} = NEW.id AND valid_to IS NULL FOR UPDATE;
    IF NOT FOUND THEN
        INSERT INTO {periods} ({owner}, {within}, valid_from)
            VALUES (NEW.id, NEW.{link}, (SELECT max(valid_to) FROM {periods} WHERE {owner} = NEW.id));
    ELSIF held.{within} IS DISTINCT FROM NEW.{link} THEN
        IF held.valid_from >= at THEN
            UPDATE {periods} SET {within} = NEW.{link} WHERE id = held.id;
        ELSE
            UPDATE {periods} SET valid_to = at WHERE id = held.id;
            INSERT INTO {periods} ({owner}, {within}, valid_from) VALUES (NEW.id, NEW.{link}, at);
        END IF;
    END IF;
    RETURN NULL;
END
$f$;
CREATE TRIGGER trg_{periods}_new AFTER INSERT ON {table}
    FOR EACH ROW EXECUTE FUNCTION {periods}_keep();
CREATE TRIGGER trg_{periods}_moved AFTER UPDATE OF {link} ON {table}
    FOR EACH ROW WHEN (OLD.{link} IS DISTINCT FROM NEW.{link}) EXECUTE FUNCTION {periods}_keep();
"""
KEEP_NOT = """
DROP TRIGGER trg_{periods}_moved ON {table};
DROP TRIGGER trg_{periods}_new ON {table};
DROP FUNCTION {periods}_keep();
"""

STAMP = """
CREATE FUNCTION water_sampling_points_inactive_since() RETURNS trigger LANGUAGE plpgsql AS $f$
BEGIN
    IF NEW.is_active THEN
        NEW.inactive_since := NULL;
    ELSIF OLD.is_active THEN
        NEW.inactive_since := COALESCE(NEW.inactive_since, clock_timestamp());
    ELSE
        NEW.inactive_since := COALESCE(NEW.inactive_since, OLD.inactive_since);
    END IF;
    RETURN NEW;
END
$f$;
CREATE TRIGGER trg_water_sampling_points_inactive_since
    BEFORE UPDATE OF is_active, inactive_since ON water_sampling_points
    FOR EACH ROW EXECUTE FUNCTION water_sampling_points_inactive_since();
"""
STAMP_NOT = """
DROP TRIGGER trg_water_sampling_points_inactive_since ON water_sampling_points;
DROP FUNCTION water_sampling_points_inactive_since();
"""


def _sql(text):
    return ''.join(text.format(periods=periods, table=table, owner=owner, within=within, link=link) + ';'
                   for periods, table, owner, within, link in KEPT)


def _constraints(model, name, owner):
    return [
        migrations.AddConstraint(model_name=model, constraint=models.CheckConstraint(
            condition=models.Q(('valid_from__isnull', True), ('valid_to__isnull', True),
                               ('valid_to__gt', models.F('valid_from')), _connector='OR'), name=f'chk_{name}_period')),
        migrations.AddConstraint(model_name=model, constraint=django.contrib.postgres.constraints.ExclusionConstraint(
            name=f'ex_{name}_period',
            expressions=[(models.F(owner), '='),
                         (core.ranges.InstantRange('valid_from', 'valid_to',
                                                   django.contrib.postgres.fields.ranges.RangeBoundary()), '&&')])),
    ]


def _columns():
    return [('id', models.BigAutoField(primary_key=True, serialize=False)),
            ('valid_from', models.DateTimeField(blank=True, null=True, verbose_name='From')),
            ('valid_to', models.DateTimeField(blank=True, null=True, verbose_name='Until'))]


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0078_supplier_number_example'),
        ('core', '0014_rev'),
    ]

    operations = [
        migrations.CreateModel(
            name='UnitSystemPeriod',
            fields=[
                *_columns(),
                ('unit', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='system_periods',
                                           to='farm.tank', verbose_name='Unit')),
                ('system', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.RESTRICT,
                                             related_name='unit_periods', to='farm.system', verbose_name='System')),
            ],
            options={
                'verbose_name': 'system of a unit over time',
                'verbose_name_plural': 'systems of units over time',
                'db_table': 'unit_system_periods',
                'default_permissions': (),
                'abstract': False,
            },
        ),
        migrations.CreateModel(
            name='SystemParentPeriod',
            fields=[
                *_columns(),
                ('system', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,
                                             related_name='parent_periods', to='farm.system', verbose_name='System')),
                ('parent', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.RESTRICT,
                                             related_name='child_periods', to='farm.system',
                                             verbose_name='Parent system')),
            ],
            options={
                'verbose_name': 'parent of a system over time',
                'verbose_name_plural': 'parents of systems over time',
                'db_table': 'system_parent_periods',
                'default_permissions': (),
                'abstract': False,
            },
        ),
        *_constraints('unitsystemperiod', 'unit_system_periods', 'unit'),
        *_constraints('systemparentperiod', 'system_parent_periods', 'system'),
        migrations.AddField(
            model_name='samplingpoint',
            name='inactive_since',
            field=models.DateTimeField(blank=True, editable=False, null=True, verbose_name='Inactive since'),
        ),
        migrations.RunSQL(_sql(FIRST_ROWS), migrations.RunSQL.noop),
        migrations.RunSQL(_sql(KEEP), _sql(KEEP_NOT)),
        migrations.RunSQL(STAMP, STAMP_NOT),
        # inputs of the water's judgement (core.rev WATER_TABLES), as the units and the systems themselves are
        *(TrackRev(periods, periods) for periods, *_rest in KEPT),
        migrations.RunSQL("SELECT core_rev_ensure(ARRAY['unit_system_periods', 'system_parent_periods']::text[], "
                          "ARRAY['0', '0']::text[])", migrations.RunSQL.noop),
    ]
