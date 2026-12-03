from django.core.management.base import BaseCommand

from core.already import clear_kept


class Command(BaseCommand):
    help = ('Clears what the forms of sendings older than ENTRY_KEY_SENT_DAYS held (core.already: entry_keys.sent); '
            'their keys stay. Run daily by the server\'s jobs.')

    def handle(self, *args, **options):
        self.stdout.write(f'clear_kept_sendings: {clear_kept()} cleared')
