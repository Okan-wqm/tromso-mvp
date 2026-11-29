from django.core.management.base import BaseCommand, CommandError

from farm.water import services


def _count(number, word):
    return f'{number} {word}{"" if number == 1 else "s"}'


class Command(BaseCommand):
    help = ('Closes the days of the temperature probes that are over (farm.models.ProbeDay, what the degree-days of a '
            'medicine withdrawal and a purging fast read): for every clock, each day not closed yet, oldest first, '
            'a day per transaction. A withdrawal in force whose end the closed days would move earlier keeps the end '
            'it had as a floor. The jobs of the server run it every hour with a time budget; a day is closed once.')

    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, default=1,
                            help='Days closed per transaction (default 1): what a run that stops early keeps.')
        parser.add_argument('--budget', type=float, default=None,
                            help='Seconds after which no further day is begun; the days left are the next run\'s '
                                 '(default: none, every day is closed).')

    def handle(self, *args, **options):
        if options['days'] < 1 or (options['budget'] is not None and not options['budget'] > 0):
            raise CommandError('--days must be 1 or more, and --budget above 0.')
        try:
            closed = services.catch_up_probe_days(days=options['days'], budget=options['budget'])
        except services.SensorsUnread as error:
            raise CommandError(f'{error} The days not closed stay so and are tried again at the next run.') from None
        for closing in closed.closings:
            self.stdout.write(f'closed {closing.timezone} {closing.day.isoformat()}: '
                              f'{_count(closing.probe_days, "probe day")} that count')
        self.stdout.write(f'{_count(len(closed.closings), "day")} closed, {_count(len(closed.rows), "row")} written.')
        if closed.left:
            self.stdout.write(self.style.WARNING(
                f'{_count(closed.left, "day")} left for the next run (its time was up); every withdrawal in force '
                'keeps the end it had before this run as a floor until a person lifts it.'))
        for floor in closed.floors:
            day = floor.not_before.isoformat() if floor.not_before else 'unknown'
            self.stdout.write(self.style.WARNING(
                f'Floor set: {floor.batch.code} is held to {day} (the closed days would have ended its withdrawal '
                'earlier, or the closing did not finish). Lift it with manage.py withdrawal_floors.'))
