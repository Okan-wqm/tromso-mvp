from django.core.management.base import BaseCommand, CommandError

from inventory import integrity


class Command(BaseCommand):
    help = ('Checks every rule of the store from scratch: operations made of their lines, transfer pairs, suppliers '
            'of the categories they delivered, lots of the categories that need a number and an expiry, no '
            'departure below 0 in the book of the lines, no deleted location holding stock. Names, first, every item '
            'and location the book reads otherwise than before a count cut its day in the order of entry (5-G3): '
            'each is read by a person, and corrected on the side of its count where it is wrong.')

    def handle(self, *args, **options):
        changed = integrity.reading_changes()
        if changed:
            self.stdout.write('Read otherwise than before a count cut its day in the order of entry (5-G3):')
            for line in changed:
                self.stdout.write(f'  {line}')
        found = integrity.problems()
        for problem in found:
            self.stdout.write(problem)
        if found:
            raise CommandError(f'{len(found)} problem(s) in the store.')
        self.stdout.write(self.style.SUCCESS('The store adds up.'))
