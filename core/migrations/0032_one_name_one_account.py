"""One name is one account, and one role, however it is written (1-G10): Test.Lead and test.lead, or the roles Vet and VET,
were made side by side, and a list, an assignment or the activity log then named one for the other. A unique index over
the name with its letters folded, on Django's own tables: capitals and small letters, İ I ı i, a letter in two parts, as
every search folds them (core.find.folded; the migration keeps the expression as it is today, held equal to it by
core/tests_one_name.py).

A database that holds such a pair is not migrated: which of the two is right, only its people know. `preflight` names
the pairs, by `manage.py check_pending_constraints` before the release migrates and by the migration itself. Renaming one
of the two on the page of Users or Roles is the way on. Reversed, the indexes go."""
from django.db import migrations

FOLDED = "lower(translate(normalize(({})::text, NFKC), 'İIı\u0307', 'iii'))"
NAMES = (('auth_user', 'username', 'Users', 'uniq_auth_user_username_folded'),
         ('auth_group', 'name', 'Roles', 'uniq_auth_group_name_folded'))


def preflight(connection):
    """[a sentence for each name that two or more accounts, or roles, have]."""
    found, there = [], connection.introspection.table_names()
    with connection.cursor() as cursor:
        for table, column, where, _index in NAMES:
            if table not in there:            # a new database, asked before its first release
                continue
            cursor.execute(f'SELECT array_agg({column}::text ORDER BY id) FROM {table} GROUP BY {FOLDED.format(column)} '
                           f'HAVING count(*) > 1 ORDER BY min(id)')
            found += [f'{where}: {" and ".join(names)} are one name but for their letters: rename all but one of them.'
                      for (names,) in cursor.fetchall()]
    return found


def stop_on_pairs(apps, schema_editor):
    pairs = preflight(schema_editor.connection)
    if pairs:
        raise RuntimeError('core 0032: nothing was changed. ' + ' '.join(pairs))


class Migration(migrations.Migration):

    dependencies = [
        ('auth', '0012_alter_user_first_name_max_length'),
        ('core', '0031_expiry_warning_days'),
    ]

    preflight = staticmethod(preflight)

    operations = [
        migrations.RunPython(stop_on_pairs, migrations.RunPython.noop),
        *(migrations.RunSQL(f'CREATE UNIQUE INDEX {index} ON {table} (({FOLDED.format(column)}))', f'DROP INDEX {index}')
          for table, column, _where, index in NAMES),
    ]
