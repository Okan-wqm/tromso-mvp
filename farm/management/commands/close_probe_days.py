from django.core.management.base import BaseCommand, CommandError

from farm.water import services


def _count(number, word):
    return f'{number} {word}{"" if number == 1 else "s"}'


def _days(step):
    return ', '.join(f'{clock} {day.isoformat()}' for clock, day, _places in step)


class Command(BaseCommand):
    help = ('Closes the days of the temperature probes that are over (farm.models.ProbeDay, what the degree-days of a '
            'medicine withdrawal and a purging fast read): for every clock, each day not closed yet, oldest first, '
            'a day per transaction. A withdrawal in force whose end the closed days would move earlier keeps the end '
            'it had as a floor. The jobs of the server run it every hour with a time budget; a day is closed once. '
            'Each step is named before it begins and timed after it: a run its time limit cuts names the step it was '
            'in.')

    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, default=1,
                            help='Days closed per transaction (default 1): what a run that stops early keeps.')
        parser.add_argument('--budget', type=float, default=None,
                            help='Seconds after which no further day is begun; the days left are the next run\'s '
                                 '(default: none, every day is closed).')

    def handle(self, *args, **options):
        if options['days'] < 1 or (options['budget'] is not None and not options['budget'] > 0):
            raise CommandError('--days must be 1 or more, and --budget above 0.')
        slowest = None

        def on_step(step, seconds):
            # said before the step and flushed: a step the jobs' time limit cuts (rolled back, never printed) is the
            # last one named in the log (review 4, R4-7)
            nonlocal slowest
            if seconds is None:
                self.stdout.write(f'closing {_days(step)} ...')
            else:
                self.stdout.write(f'  done in {seconds:.1f} s')
                if slowest is None or seconds > slowest[0]:
                    slowest = (seconds, _days(step))
            self.stdout.flush()

        def on_wait():
            # said before the wait, flushed: a run the jobs' time limit cuts while it waits names the wait, not a step
            # (REVIEW-followups-1 F1-5)
            self.stdout.write("waiting for the closing's lock (another closing holds it) ...")
            self.stdout.flush()

        try:
            closed = services.catch_up_probe_days(days=options['days'], budget=options['budget'], on_step=on_step,
                                                  on_wait=on_wait)
        except services.SensorsUnread as error:
            raise CommandError(f'{error} The days not closed stay so and are tried again at the next run.') from None
        for closing in closed.closings:
            self.stdout.write(f'closed {closing.timezone} {closing.day.isoformat()}: '
                              f'{_count(closing.probe_days, "probe day")} that count')
        if slowest:
            self.stdout.write(f'slowest step: {slowest[0]:.1f} s ({slowest[1]})')
        self.stdout.write(f'{_count(len(closed.closings), "day")} closed, {_count(len(closed.rows), "row")} written.')
        if closed.left:
            self.stdout.write(self.style.WARNING(
                f'{_count(closed.left, "day")} left for the next run (its time was up). Whatever the steps, nothing is '
                'freed earlier than the run that began the catch-up, had it closed every day then, followed by the '
                'normal closings.'))
        for unclosed in closed.unclosed:
            self.stdout.write(self.style.ERROR(
                f'A catch-up ended with days of its own not closed: {unclosed}; {_count(unclosed.baselines, "baseline")} '
                'dropped (its clock has no place now: a time zone changed during it). What is left of its days is '
                'closed on the new clock, judged against the withdrawals as they stand then.'))
        for floor in closed.floors:
            day = floor.not_before.isoformat() if floor.not_before else 'unknown'
            self.stdout.write(self.style.WARNING(
                f'Floor set: {floor.batch.code} is held to {day} (the closed days would have ended its withdrawal '
                'earlier). Lift it with manage.py withdrawal_floors.'))
