from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from core.dates import company_today, company_zone
from inventory import integrity


class Command(BaseCommand):
    help = ('Checks every rule of the store from scratch: operations made of their lines, transfer pairs, suppliers '
            'of the categories they delivered, lots of the categories that need a number and an expiry, no '
            'departure below 0 in the book of the lines, no deleted location holding stock. Names, first, every '
            'balance, count variance and feeding beyond the book that the operations entered before the store read a '
            'day in the order things happened (inventory 0003) read otherwise than before (5-G3): each is read by a '
            'person, and corrected on the side of its count where it is wrong.')

    def add_arguments(self, parser):
        parser.add_argument('--as-of', dest='as_of', default=None,
                            help='Compare the operations entered before this moment (ISO, e.g. 2026-12-11T09:00, on '
                                 'the company clock when it names no zone) instead of before inventory 0003 was '
                                 'applied.')

    def handle(self, *args, **options):
        as_of = None
        if options['as_of']:
            as_of = parse_datetime(options['as_of'])
            if as_of is None:
                raise CommandError(f'--as-of {options["as_of"]!r} is not a moment (e.g. 2026-12-11T09:00).')
            if timezone.is_naive(as_of):
                as_of = timezone.make_aware(as_of, company_zone())
            if timezone.localtime(as_of, company_zone()).date() > company_today():
                raise CommandError(f'--as-of {options["as_of"]!r} is after today: the comparison reads what was entered '
                                   f'by then.')
        placed = integrity.placement_changes(as_of=as_of)
        if placed:
            self.stdout.write('Placed otherwise than before 5-G3 (a row typed on a later day than its own is at the start '
                              'of its day, its time not given):')
            for line in placed:
                self.stdout.write(f'  {line}')
        changed = integrity.reading_changes(as_of=as_of)
        if changed:
            self.stdout.write('Read otherwise than before a count cut its day in the order things happened (5-G3):')
            for line in changed:
                self.stdout.write(f'  {line}')
        found = integrity.problems()
        for problem in found:
            self.stdout.write(problem)
        if found:
            raise CommandError(f'{len(found)} problem(s) in the store.')
        self.stdout.write(self.style.SUCCESS('The store adds up.'))
