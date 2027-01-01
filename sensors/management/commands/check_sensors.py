"""Checks the sensor alarm rules (sensors/alarms.py) once, or every `--loop` seconds until stopped: the events appear on
the Sensors overview and the Alarm events page. The alarm loop (manage.py run_alarms) runs this same check on every pass and
notifies; this command is the sensors' check alone."""
import time

from django.core.management.base import BaseCommand, CommandError

from alarms.rules import current
from sensors import alarms


class Command(BaseCommand):
    help = 'Checks the sensor alarm rules once, or every --loop seconds.'

    def add_arguments(self, parser):
        parser.add_argument('--loop', type=int, default=0, help='Seconds between two checks; 0 checks once.')

    def handle(self, *args, **options):
        if options['loop'] < 0:
            raise CommandError('--loop is the seconds between two checks: a whole number above 0, or 0 to check once.')
        while True:
            opened, closed = alarms.evaluate(off_delay=current().off_delay)
            self.stdout.write(f'{opened} alarm events opened, {closed} closed.')
            if not options['loop']:
                return
            time.sleep(options['loop'])
