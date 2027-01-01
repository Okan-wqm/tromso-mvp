"""Makes the revision triggers core.rev.missing() names (core.W005) again, exactly as their migrations made them, then
rebuilds every revision (core.rev.repair): a change may have passed unseen while a trigger was gone, so every stored
figure is built again. Does nothing when none is missing. A trigger still missing afterwards fails the command, by name
(REVIEW-impl-7 I7-4: the TimescaleDB move's step 6 stops on it there, before its dump on the new release)."""
from django.core.management.base import BaseCommand, CommandError

from core import rev
from core.management.owner import needed


class Command(BaseCommand):
    help = ('Makes the missing or disabled core_rev triggers again and rebuilds every revision; fails when one is '
            'still missing after it.')

    def handle(self, *args, **options):
        needed('core_rev_repair')
        made = rev.repair()
        if made:
            self.stdout.write('Made again: ' + ', '.join(f'{table} ({scope})' for table, scope in made)
                              + '. Every revision was rebuilt.')
        left = rev.missing()
        if left:
            raise CommandError('Still missing after the repair: ' + ', '.join(left) + '. Their migrations could not '
                               'make them again: nothing that reads the revisions of these tables can be trusted until '
                               'they are there (manage.py check --database default, core.W005).')
        if not made:
            self.stdout.write('Every revision trigger is there; nothing was changed.')
