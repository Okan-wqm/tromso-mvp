from django.core.management.base import BaseCommand

from farm.health import services
from farm.management import guard


class Command(BaseCommand):
    help = ('Says that somebody has looked at the harvests and live deliveries found inside a medicine withdrawal that nobody '
            'was asked about when they came to lie there (the daily check_withdrawal --check fails on them): shows each, and '
            'writes nothing until --acknowledge carries the fingerprint of exactly these. Each is then acknowledged as one gone '
            'past on a page is, with the reason, and logged as critical on its harvest.')

    def add_arguments(self, parser):
        guard.add_arguments(parser)

    def handle(self, *args, **options):
        user = guard.person(options['by'])
        said = guard.asked(self, lambda: services.acknowledge_inside(user, options['reason'],
                                                                     withdrawal_ack=options['acknowledge']))
        self.stdout.write(f'Acknowledged: {said}.' if said else 'There is none to acknowledge.')
