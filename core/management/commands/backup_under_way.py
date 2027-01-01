from django.core.management.base import BaseCommand
from django.db import connection

# What takes a backup of this database's server names itself so in the list of sessions (deploy/backup/agent.sh).
PROGRAMS = ['pg_dump', 'pg_basebackup']


class Command(BaseCommand):
    help = ('Says which backup of the database is being taken now, and nothing when none is. The daily checks of the records '
            'wait for it (deploy/web/jobs.sh).')

    def handle(self, *args, **options):
        with connection.cursor() as cursor:
            cursor.execute('SELECT DISTINCT application_name FROM pg_stat_activity WHERE application_name = ANY(%s) ORDER BY 1',
                           [PROGRAMS])
            running = [name for name, in cursor.fetchall()]
        if running:
            self.stdout.write(f'a backup is being taken ({", ".join(running)})')
