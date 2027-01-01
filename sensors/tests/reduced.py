"""What the ingest does to a channel's values, in Python, for a test that plays a probe second by second: which reading is
stored and what the channel's state says (sensors-ingest/src/reduce.rs `step`, its forward, late and duplicate paths and
the runs of a deadband channel; the rule is there, and its own tests hold it)."""
from datetime import timedelta

from django.db import connection

from sensors.models import ChannelState
from sensors.quality import BAD_MASK, HEARTBEAT, LATE


class Ingest:
    """The reduction of one channel: `take` a value, `stored` are its rows, (ts, value, n, quality, run_sum, run_min,
    run_max)."""

    def __init__(self, channel):
        self.channel_no, self.heartbeat = channel.channel_no, timedelta(seconds=channel.heartbeat_s)
        self.deadband = channel.deadband if channel.reduction == 'deadband' else None
        self.stored, self.run = [], []
        self.value = self.at = self.good_at = self.seen_at = self.anchor = self.high = None

    def _store(self, at, value, quality, run=()):
        values = [*run, value]
        row = ((at, value, len(values), quality, sum(values), min(values), max(values)) if run
               else (at, value, 1, quality, None, None, None))
        self.stored.append(row)
        return row

    def take(self, at, value, received=None, quality=0):
        """The rows a value stored: none, one, or a run closed early and the value."""
        before = len(self.stored)
        received = received or at
        self.seen_at = max(filter(None, (self.seen_at, received)))
        if self.high is not None and at <= self.high:
            if at < self.high and all(row[0] != at for row in self.stored):
                self._store(at, value, quality | LATE)
            return self.stored[before:]
        self.high = at
        good = not quality & BAD_MASK
        changed = self.anchor is not None and (self.anchor[2] & BAD_MASK) != (quality & BAD_MASK)
        if self.run and (changed or at - self.at > self.heartbeat):
            row = self._store(self.at, self.value, 0, self.run[:-1])
            self.anchor, self.run = (row[0], row[1], 0), []
        if self.anchor is None or self.deadband is None or changed or abs(value - self.anchor[1]) >= self.deadband:
            flags = quality
        elif at - self.anchor[0] >= self.heartbeat:
            flags = quality | HEARTBEAT
        else:
            flags = None
        if flags is not None:
            self._store(at, value, flags, self.run if good else ())
            self.anchor = (at, value, flags)
            if good:
                self.run = []
        elif good:
            self.run.append(value)
        if good:
            self.value, self.at = value, at
            self.good_at = max(filter(None, (self.good_at, received)))
        return self.stored[before:]

    def write(self, rows):
        """The rows and the channel's state as they are now, into the database."""
        with connection.cursor() as cursor:
            cursor.executemany(
                'INSERT INTO sensors_reading (channel_no, ts, value, n, quality, run_sum, run_min, run_max) '
                'VALUES (%s, %s, %s, %s, %s, %s, %s, %s)', [(self.channel_no, *row) for row in rows])
        ChannelState.objects.update_or_create(channel_no=self.channel_no, defaults={
            'last_value': self.value, 'last_value_ts': self.at, 'last_quality': None if self.value is None else 0,
            'last_good_at': self.good_at, 'last_seen_at': self.seen_at, 'run_n': len(self.run),
            'run_sum': sum(self.run) if self.run else None, 'run_min': min(self.run, default=None),
            'run_max': max(self.run, default=None)})
