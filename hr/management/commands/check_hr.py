from django.core.management.base import BaseCommand, CommandError

from ... import checks


class Command(BaseCommand):
    help = ('Reports what disagrees in the HR records, the rules a database constraint cannot hold (a placement, leave, a planned day '
            'or a clock-in outside the days a person works here, a person placed in no department, people in an inactive department or '
            'in one without a site). Nothing is changed.')

    def handle(self, *args, **options):
        found = checks.problems()
        for code, text in found:
            self.stdout.write(f'{code}: {text}')
        if found:
            raise CommandError(f'{len(found)} problem(s) found in the HR records.')
        self.stdout.write('The HR records agree.')
