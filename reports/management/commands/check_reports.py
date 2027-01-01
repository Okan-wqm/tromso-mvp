from django.core.management.base import BaseCommand, CommandError

from reports import integrity


class Command(BaseCommand):
    help = ('Checks every report from scratch: a filed one has its frozen content, the content its hash (the one the activity log '
            'has of the filing) and the report the kind, period and site of the content, a draft has none, every filing in the '
            'activity log still has its report, a correction corrects a filed report of the same key, and a notice is of its '
            'event’s or escape’s site.')

    def handle(self, *args, **options):
        found = integrity.problems()
        for problem in found:
            self.stdout.write(problem)
        if found:
            raise CommandError(f'{len(found)} problem(s) in the reports.')
        self.stdout.write(self.style.SUCCESS('The reports add up.'))
