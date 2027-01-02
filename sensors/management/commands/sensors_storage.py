"""The sensor data's storage, read only (sensors/storage.py).

`manage.py sensors_storage --check`: the storage as it must be (nothing deletes sensor data by age, the jobs that keep
the rollups whole there, the readings and every rollup compressed per channel); one line per problem and exit 1, else one line and exit 0. The heartbeat runs it
(deploy/scripts/heartbeat.sh) and the go-live stack proves it on a fresh installation.

`manage.py sensors_storage --too-old MINUTES`: each device and topic whose messages were refused as too old (older than
the contract's late limit) in the last MINUTES, and exit 1 when there are any: their readings are kept whole as dead
letters but not stored. The heartbeat runs it (HEARTBEAT_TOO_OLD_MINUTES, 60).

`manage.py sensors_storage [--days 7]`: the pilot's week-1 measurement (docs/ops/GO-LIVE-CHECKLIST.md; the sensor-tiers
consensus, B.5): the stored readings (every row, good or bad) per channel and UTC day over the last whole days, each
channel's code, quantity and how it is stored (every value, or a deadband with its heartbeat), then each channel's mean
rows a day, the readings' and the rollups' size on disk with their bytes a row (a rollup's rows counted whole through
its view: fine for a person's measurement, not for a job run often), and the database's size. Whether the
disk lasts is worked out from these figures (README, Sensors, Storage). Everything is read in a read-only transaction:
nothing is written, whatever the role."""
from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone

from sensors import storage
from sensors.models import Channel, Reduction


class Command(BaseCommand):
    help = ("The sensor data's storage: --check its rules (nothing deleted by age, the rollups' jobs there, every rollup "
            'compressed per channel); without it, the stored readings per channel and day over the last --days days and '
            "the sizes on disk (the rollups' rows counted whole: a person's measurement, not for a job run often).")
    # Read by the heartbeat every five minutes: the project's system checks are not this command's business.
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument('--check', action='store_true', help='Check the storage; exit 1 on a problem.')
        parser.add_argument('--days', type=int, default=7, help='Whole UTC days measured, ending at the last midnight.')
        parser.add_argument('--too-old', type=int, metavar='MINUTES',
                            help='Name the devices whose messages were refused as too old in the last MINUTES; exit 1 '
                                 'when there are any.')

    def handle(self, *args, **options):
        outer = connection.in_atomic_block
        with transaction.atomic():
            if not outer:          # its own transaction (a caller's is the caller's to set)
                with connection.cursor() as cursor:
                    cursor.execute('SET TRANSACTION READ ONLY')
            if options['too_old'] is not None:
                return self.too_old(options['too_old'])
            if options['check']:
                return self.check_storage()
            if not 1 <= options['days'] <= 366:
                raise CommandError('--days is 1 to 366.')
            self.measure(options['days'])

    def check_storage(self):
        found = storage.problems()
        if found:
            for problem in found:
                self.stdout.write(f'FAIL  {problem}')
            raise CommandError(f"{len(found)} problem(s) with the sensor data's storage (README, Sensors, Storage).")
        self.stdout.write("ok    no job deletes sensor data by age; the rollups' jobs are there; the readings and every "
                          'rollup are compressed per channel')

    def too_old(self, minutes):
        """The heartbeat's line on readings refused as too old (kept whole as dead letters, but not readings: a device
        clock reset to an old date, a backlog replayed past the late limit): each device and topic, exit 1."""
        if minutes < 1:
            raise CommandError('--too-old is a number of minutes, at least 1.')
        found = storage.too_old_since(timezone.now() - timedelta(minutes=minutes))
        if found:
            for device, topic, letters, last in found:
                self.stdout.write(f'FAIL  {device or "(no device)"} on {topic}: {letters} different message(s) refused as '
                                  f'too old received in the last {minutes} min (each kept whole as a dead letter, the '
                                  f'newest {last:%Y-%m-%d %H:%M} UTC): their readings are not stored')
            raise CommandError(f'{len(found)} device(s) or topic(s) send readings older than the late limit '
                               '(Sensors › Sensor messages not stored, reason "Older than the late limit").')
        self.stdout.write(f'ok    no message refused as too old in the last {minutes} min')

    def measure(self, days):
        end = timezone.now().replace(hour=0, minute=0, second=0, microsecond=0)
        start = end - timedelta(days=days)
        found = storage.rows_per_channel_day(start, end)
        channels = {channel.channel_no: channel for channel in Channel.all_objects.filter(
            channel_no__in={number for _day, number, _rows in found})}
        write = self.stdout.write
        write(f'Stored readings per channel and UTC day, {start:%Y-%m-%d} to {end - timedelta(days=1):%Y-%m-%d}')
        write('day\tchannel\tcode\tquantity\tstored as\trows')
        totals = {}
        for day, number, rows in found:
            totals[number] = totals.get(number, 0) + rows
            write(f'{day:%Y-%m-%d}\t{number}\t{self.describe(channels.get(number))}\t{rows}')
        write('')
        write(f'Mean rows a day per channel over {days} day(s)')
        write('channel\tcode\tquantity\tstored as\trows a day')
        for number in sorted(totals):
            write(f'{number}\t{self.describe(channels.get(number))}\t{totals[number] / days:.0f}')
        write(f'All channels: {sum(totals.values()) / days:.0f} rows a day, {len(totals)} channel(s)')
        write('')
        write('On disk (compressed and not)')
        write('table\tbytes\trows\tbytes a row')
        for name, (size, rows) in storage.sizes().items():
            per_row = f'{size / rows:.1f}' if rows else ''
            write(f'{name}\t{size}\t{"" if rows is None else rows}\t{per_row}')

    @staticmethod
    def describe(channel):
        """code, quantity and how a channel is stored, tab-separated; a number no channel has: three blanks."""
        if channel is None:
            return '\t\t'
        stored = (f'deadband {channel.deadband:g}, heartbeat {channel.heartbeat_s} s' if channel.reduction == Reduction.DEADBAND
                  else f'every value, heartbeat {channel.heartbeat_s} s')
        return f'{channel.code}\t{channel.quantity}\t{stored}'
