"""Deletes the dead letters last seen more than 90 days ago (sensors/CONTRACT.md): they are evidence for a while, not
history. Never one refused as too old (`too_old`, older than the contract's late limit): it holds a real reading the
ingest could not store, the only dead letter that does, and sensor data is never deleted by age (the owner's rule of
2026-11-29; the sensor-tiers panel's consensus, B.6), so it is kept for ever, like the readings. Readings are never
touched here. The message kept while somebody listened to a device goes a day after the listening ended (it was looked
at while a probe was set up; its values are readings). Run it daily."""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from sensors.models import DeadLetter, DeadReason, DeviceListening

KEEP_DAYS = 90
# Kept for ever: each holds a reading.
KEPT = (DeadReason.TOO_OLD,)
LISTENED = timedelta(days=1)


class Command(BaseCommand):
    help = ('Deletes the dead letters last seen more than 90 days ago, except those refused as too old, and the messages '
            'kept while somebody listened to a device, a day after.')

    def handle(self, *args, **options):
        deleted, _detail = (DeadLetter.objects.filter(last_at__lt=timezone.now() - timedelta(days=KEEP_DAYS))
                            .exclude(reason__in=KEPT).delete())
        self.stdout.write(f'{deleted} dead letters older than {KEEP_DAYS} days deleted (those refused as too old are '
                          f'kept).')
        listened, _detail = DeviceListening.objects.filter(until__lt=timezone.now() - LISTENED).delete()
        self.stdout.write(f'{listened} devices no longer listened to: the message kept of each deleted.')
