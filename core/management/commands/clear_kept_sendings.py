from django.core.management.base import BaseCommand

from core.already import clear_kept
from core.signin import clear


class Command(BaseCommand):
    help = ('Clears what the forms of sendings older than ENTRY_KEY_SENT_DAYS held (core.already: entry_keys.sent); '
            'their keys stay. Deletes the record of sign-ins older than Platform settings says (core.signin). Run daily by the server\'s jobs.')

    def handle(self, *args, **options):
        self.stdout.write(f'clear_kept_sendings: {clear_kept()} cleared')
        self.stdout.write(f'sign-ins past their time: {clear()} deleted')
