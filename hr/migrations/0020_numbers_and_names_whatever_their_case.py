"""One live person has an employee number and one live office department under a parent has a name, however it is written:
"e-1042" and "E-1042" were two people, "Finance" and "FINANCE" two departments, and a list, a shift or a report then named one
for the other. The unique constraints are on the small letters, as a site's and a production department's are (farm 0084).

A database that holds such a pair is not migrated: which of the two is right, only its farm knows. `preflight` names the
pairs, by `manage.py check_pending_constraints` before the release migrates and by the migration itself. Renaming one of the
two on its page is the way on. Reversed, they are told apart by their capitals again."""
from django.db import migrations, models
from django.db.models.functions import Lower

LIVE = models.Q(('is_deleted', False))
# (table, what makes one, what it is called by, what the message calls the table)
NAMES = (('employees', 'lower(employee_number)', 'employee_number', 'Employees'),
         ('office_departments', 'parent_id, lower(name)', 'name', 'Office departments'),)


def preflight(connection):
    """[a sentence for each of these two or more live rows have but for their capitals]."""
    found, there = [], connection.introspection.table_names()
    with connection.cursor() as cursor:
        for table, one, called, where in NAMES:
            if table not in there:            # a new database, asked before its first release
                continue
            cursor.execute(f'SELECT array_agg({called}::text ORDER BY {called}) FROM {table} WHERE NOT is_deleted '
                           f'GROUP BY {one} HAVING count(*) > 1 ORDER BY min({called})')
            found += [f'{where}: {" and ".join(names)} are one but for their capitals: rename all but one of them.'
                      for (names,) in cursor.fetchall()]
    return found


def stop_on_pairs(apps, schema_editor):
    pairs = preflight(schema_editor.connection)
    if pairs:
        raise RuntimeError('hr 0020: nothing was changed. ' + ' '.join(pairs))


class Migration(migrations.Migration):

    dependencies = [
        ('hr', '0019_proposed_clock_outs'),
    ]

    preflight = staticmethod(preflight)

    operations = [
        migrations.RunPython(stop_on_pairs, migrations.RunPython.noop),
        migrations.RemoveConstraint(model_name='employee', name='uq_employees_number_live'),
        migrations.AddConstraint(model_name='employee', constraint=models.UniqueConstraint(
            Lower('employee_number'), condition=LIVE, name='uq_employees_number_live',
            violation_error_message='Another employee already has this number.')),
        migrations.RemoveConstraint(model_name='officedepartment', name='uq_office_departments_parent_name_live'),
        migrations.AddConstraint(model_name='officedepartment', constraint=models.UniqueConstraint(
            models.F('parent'), Lower('name'), condition=LIVE, nulls_distinct=False, name='uq_office_departments_parent_name_live',
            violation_error_message='This department already has a department with this name.')),
    ]
