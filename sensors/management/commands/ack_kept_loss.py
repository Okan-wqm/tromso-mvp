"""Acknowledges the messages lost while only the ingest held them, up to its total now, by a named person (the page the
Sensors overview's tile leads to does the same): the farm server's heartbeat fails, and the tile is critical, while the
ingest's total is above the last acknowledged one (REVIEW-followups-2 F2-1). Logged; refused for a person without
Connections: Edit, and when nothing was lost since the last acknowledgement."""
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.core.management.base import BaseCommand, CommandError

from sensors import services


class Command(BaseCommand):
    help = ('Acknowledges the messages lost while only the ingest held them, up to its total now, by a named person '
            '(Connections: Edit): the heartbeat and the Sensors overview are quiet again until the ingest loses more.')

    def add_arguments(self, parser):
        parser.add_argument('--by', required=True, help='The user name of the person who looked at the loss.')

    def handle(self, *args, **options):
        try:
            user = get_user_model().objects.get(username=options['by'], is_active=True)
        except get_user_model().DoesNotExist:
            raise CommandError(f'No active user {options["by"]!r}: nobody to acknowledge it.') from None
        lost, acknowledged, _last = services.kept_loss()
        if lost <= acknowledged:
            raise CommandError(f'The ingest lost {lost} messages since the installation, all of them acknowledged: '
                               'nothing new to acknowledge.')
        try:
            services.ack_kept_loss(user, lost, through='manage.py ack_kept_loss')
        except PermissionDenied:
            raise CommandError(f'{user.get_username()} may not acknowledge it: that needs Connections: Edit.') from None
        except services.NothingToAcknowledge as refused:
            raise CommandError(f'{refused}: nothing new to acknowledge.') from None
        self.stdout.write(f'Acknowledged {lost} messages lost while only the ingest held them ({lost - acknowledged} '
                          f'since the last acknowledgement), by {user.get_username()}.')
