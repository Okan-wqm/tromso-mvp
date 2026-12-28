"""One live site, and one production department of a site, has a name however it is written (FAC-11): "Hall A" and "HALL A"
were saved side by side, and a list, a form or a report then named one for the other. The unique constraints are on the name
in small letters, as every other name's is (suppliers, feeds, storage locations).

A database that holds such a pair is not migrated: which of the two is right, only its farm knows. `preflight` names the
pairs, by `manage.py check_pending_constraints` before the release migrates and by the migration itself. Renaming one of the
two on its page is the way on. Reversed, the names are told apart by their capitals again."""
from django.db import migrations, models
from django.db.models.functions import Lower

LIVE = models.Q(('is_deleted', False))
SITE = 'uq_sites_name_live'
DEPARTMENT = 'uq_production_departments_site_name_live'
SITE_TAKEN = 'Another site already uses this name.'
DEPARTMENT_TAKEN = 'This site already has a production department with this name.'
# (table, what makes a name one, what the message calls the table)
NAMES = (('sites', 'lower(name)', 'Sites'), ('production_departments', 'site_id, lower(name)', 'Production departments'))


def preflight(connection):
    """[a sentence for each name two or more live sites, or departments of one site, have but for their capitals]."""
    found, there = [], connection.introspection.table_names()
    with connection.cursor() as cursor:
        for table, one, where in NAMES:
            if table not in there:            # a new database, asked before its first release
                continue
            cursor.execute(f'SELECT array_agg(name::text ORDER BY code) FROM {table} WHERE NOT is_deleted '
                           f'GROUP BY {one} HAVING count(*) > 1 ORDER BY min(code)')
            found += [f'{where}: {" and ".join(names)} are one name but for their capitals: rename all but one of them.'
                      for (names,) in cursor.fetchall()]
    return found


def stop_on_pairs(apps, schema_editor):
    pairs = preflight(schema_editor.connection)
    if pairs:
        raise RuntimeError('farm 0082: nothing was changed. ' + ' '.join(pairs))


class Migration(migrations.Migration):

    dependencies = [
        ('farm', '0081_loop_periods'),
    ]

    preflight = staticmethod(preflight)

    operations = [
        migrations.RunPython(stop_on_pairs, migrations.RunPython.noop),
        migrations.RemoveConstraint(model_name='site', name=SITE),
        migrations.AddConstraint(model_name='site', constraint=models.UniqueConstraint(
            Lower('name'), condition=LIVE, name=SITE, violation_error_message=SITE_TAKEN)),
        migrations.RemoveConstraint(model_name='productiondepartment', name=DEPARTMENT),
        migrations.AddConstraint(model_name='productiondepartment', constraint=models.UniqueConstraint(
            models.F('site'), Lower('name'), condition=LIVE, name=DEPARTMENT, violation_error_message=DEPARTMENT_TAKEN)),
    ]
