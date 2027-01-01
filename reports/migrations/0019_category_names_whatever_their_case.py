"""One live loss category of a kind has a name, however it is written: "Winter wounds" and "winter wounds" were two
categories, and the month's losses were shared between them.

A database that holds such a pair is not migrated: which of the two is right, only its farm knows. `preflight` names the
pairs, by `manage.py check_pending_constraints` before the release migrates and by the migration itself. Renaming one of the
two on its page is the way on. Reversed, they are told apart by their capitals again."""
from django.db import migrations, models
from django.db.models.functions import Lower

LIVE = models.Q(('is_deleted', False))
# (table, what makes one, what it is called by, what the message calls the table)
NAMES = (('regulatory_loss_categories', 'kind, lower(name)', 'name', 'Loss categories'),)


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
        raise RuntimeError('reports 0019: nothing was changed. ' + ' '.join(pairs))


class Migration(migrations.Migration):

    dependencies = [
        ('reports', '0018_settings_in_force'),
    ]

    preflight = staticmethod(preflight)

    operations = [
        migrations.RunPython(stop_on_pairs, migrations.RunPython.noop),
        migrations.RemoveConstraint(model_name='losscategory', name='uq_loss_categories_live'),
        migrations.AddConstraint(model_name='losscategory', constraint=models.UniqueConstraint(
            models.F('kind'), Lower('name'), condition=LIVE, name='uq_loss_categories_live',
            violation_error_message='This kind of loss has a category of this name already.')),
    ]
