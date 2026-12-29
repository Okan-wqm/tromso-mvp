import time

from django.core.management.base import BaseCommand, CommandError

from core.dates import company_today
from farm.models import Site
from seamap import client, history


class Command(BaseCommand):
    help = ('Reads the temperature and the oxygen of the open sea at every sea cage site from Copernicus Marine: two years '
            'back and the days ahead the model has, at the site’s own depth (README, Sea chemistry map). The jobs of the '
            'server run it every five minutes with a time budget: a new or a moved site is filled within its first '
            'turns, the last month and the days ahead are read again once a day, and a turn with nothing to read asks '
            'nobody. A service that does not answer is said and is no failure of the job: the next turn goes on.')

    def add_arguments(self, parser):
        parser.add_argument('--budget', type=float, default=None,
                            help='Seconds after which no further part is begun; what is left is the next run’s '
                                 '(default: none, everything is read).')

    def handle(self, *args, **options):
        if options['budget'] is not None and not options['budget'] > 0:
            raise CommandError('--budget must be above 0.')
        ends = None if options['budget'] is None else time.monotonic() + options['budget']
        today = company_today()
        for site in Site.objects.filter(type=Site.Type.SEA_CAGE).exclude(status=Site.Status.CLOSED).order_by('code'):
            for key in history.KEYS:
                left = None
                while left != 0:
                    if ends is not None and time.monotonic() >= ends:
                        self.stdout.write('the time is up: the rest is the next run’s')
                        return
                    was = left
                    try:
                        left = history.fill(site, key, today, ends=ends)
                    except client.Unavailable as error:
                        self.stdout.write(f'{site.code} {key}: Copernicus Marine gave no answer ({error.reason})')
                        break
                    if left:
                        self.stdout.write(f'{site.code} {key}: {left} days left')
                        if was is not None and left >= was:
                            break                       # what is left does not arrive now: the next turn asks again
