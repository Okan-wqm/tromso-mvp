"""After a restore, or a load run with the revision triggers off: moves every revision of core_rev past every stored
figure's stamp (core.rev.rebuild), so each stored figure is built again from the data. It never changes a business
row, it only makes stored figures miss once. It locks the revision table while it runs (a second or less): writes to the
tracked tables wait for it at their commit. `--after-restore` is the release step's (deploy/web/release.sh): it does so only
when a dump was restored into this database and no rebuild has followed (core.rev.restored). A missing trigger is named; `manage.py core_rev_repair` makes it again."""
from django.core.management.base import BaseCommand
from django.db import transaction

from core import rev
from core.management.owner import needed


class Command(BaseCommand):
    help = 'Moves every core_rev revision past every stored figure (after a restore or a bulk load).'

    def add_arguments(self, parser):
        parser.add_argument('--after-restore', action='store_true', help='Only when a restored dump still waits for it.')

    def handle(self, *args, **options):
        if options['after_restore']:
            if not rev.restored():
                self.stdout.write('No restored dump waits for it.')
                return
            needed('core_rev_rebuild --after-restore')                   # the mark is the table's, and so its owner's to take off
            target = rev.rebuild_after_restore()
        else:
            with transaction.atomic():
                target = rev.rebuild()
        missing = rev.missing()
        self.stdout.write(f'Every revision is now {target}; stored figures are built again on their next use.')
        if missing:
            self.stderr.write('Revision triggers missing or disabled: ' + ', '.join(missing))
