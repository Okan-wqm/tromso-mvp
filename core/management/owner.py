"""The commands that change triggers or tables, or set the activity log's trigger aside: PostgreSQL lets only the role that owns
the tables do that. On a farm's server that is `balik_owner`, the release step's; every other command, and the program, runs as
`balik_app` (docs/ops/database-roles.md). Such a command asks here before it begins (`needed`), so that run the usual way it
says which line to type instead of stopping half way through Python, and a check whose cure is such a command or a statement
names it the same way (`typed`, `OWNER`)."""
from django.core.management.base import CommandError
from django.db import connection

OWNER = "As the database's owner role (docs/ops/database-roles.md)"


def typed(command):
    """What a person types in deploy/ on a farm's server to run `manage.py <command>` as the owner."""
    return f'docker compose --env-file farm.env run --rm --no-deps release python manage.py {command}'


def needed(command):
    """CommandError, with the line to type, unless the role that is signed in owns the tables or may act as their owner."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_user, pg_get_userbyid(relowner), pg_has_role(relowner, 'USAGE') FROM pg_class "
                       "WHERE oid = to_regclass('django_migrations')")
        role, owner, may = cursor.fetchone() or (None, None, True)            # no table yet: nothing to own
    if not may:
        raise CommandError(f'This needs the role that owns the tables ({owner}), and {role} is signed in: nothing was done. On a '
                           f'farm’s server, in deploy/:\n  {typed(command)}')
