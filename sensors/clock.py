"""How far each device's clock is from the platform's, measured from what the ingest already stores (sensors/CONTRACT.md,
`sensors_channel_state`): for a channel's newest good value, `last_value_ts` is the device's time of it and
`last_good_at` the time the platform received it. Their difference is the skew: positive when the device's clock is
ahead, negative when it is behind (a value is received after it is taken, so "behind" also holds the network's and the
broker's delay: seconds, against limits of a minute and more). Nothing is judged here: the limits are the alarm rules'
(alarms/clock.py).

- A message without a device time (quality `receive_time`) measures nothing: its time is the receipt.
- A device time the ingest replaced because it was further ahead than the contract allows (quality `clock_suspect`) is
  ahead by more than `sensors_contract.future_skew_s`: measured as that, `at_least`.
- A channel whose newest good value was received longer ago than the channel's freshness (`fresh_s`) measures nothing
  now: an old skew is not this moment's.
- A device whose messages are refused as too old (dead letters `too_old`, received within its channels' freshness)
  and that no good value measures now is taken as behind by more than the contract's late limit, `at_least`: a clock
  reset to an old date gets every message refused, so no good value measures it (the review of 2026-11-29, G2). It
  may as well be a right clock replaying a backlog older than the late limit (the alarm says both, alarms/clock.py);
  a skew measured from good values is never replaced by it. Its messages are kept whole as dead letters; this makes
  it loud. Only the letters received within the longest of those freshnesses are read (an index range on
  `last_at`): the `too_old` letters are kept forever, and the alarm pass reads this on every round.
A device's skew is that of its channel furthest off, either way. `draining`: the ingest reports messages waiting for
the device's connection (`sensors_ingest_status.queue_depth`), so a value received now may have been taken long ago."""
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.db.models import Max

from .models import Channel, ChannelState, ChannelStatus, Contract, DeadLetter, DeadReason, IngestStatus
from .quality import CLOCK_SUSPECT, RECEIVE_TIME


@dataclass(frozen=True)
class Skew:
    device_id: object
    seconds: float              # the device's time minus the receipt: > 0 ahead, < 0 behind
    at_least: bool              # the device's time was replaced: ahead by more than `seconds`
    received_at: datetime
    draining: bool = False      # the ingest says messages wait for the device's connection (a backlog)


def skews(now, device_ids=None):
    """{device id: Skew} of the active devices' active channels with a recent good value, and of those whose messages
    are refused as too old (four queries)."""
    channels = Channel.objects.filter(state=ChannelStatus.ACTIVE, device__is_active=True, device__is_deleted=False)
    if device_ids is not None:
        channels = channels.filter(device__in=list(device_ids))
    channels = {channel.channel_no: channel
                for channel in channels.only('channel_no', 'device_id', 'device__connection_id', 'heartbeat_s', 'fresh_s')
                .select_related('device')}
    if not channels:
        return {}
    waiting = set(IngestStatus.objects.filter(queue_depth__gt=0).values_list('connection_id', flat=True))
    contract = Contract.objects.first()
    allowed = contract.future_skew_s if contract is not None else None
    found = {}
    for state in ChannelState.objects.filter(channel_no__in=list(channels), last_good_at__isnull=False,
                                             last_value_ts__isnull=False):
        channel = channels[state.channel_no]
        if now - state.last_good_at > timedelta(seconds=channel.fresh_s):
            continue
        quality = state.last_quality or 0
        if quality & CLOCK_SUSPECT:
            if allowed is None:
                continue
            skew = Skew(channel.device_id, float(allowed), True, state.last_good_at,
                        channel.device.connection_id in waiting)
        elif quality & RECEIVE_TIME:
            continue
        else:
            skew = Skew(channel.device_id, (state.last_value_ts - state.last_good_at).total_seconds(), False,
                        state.last_good_at, channel.device.connection_id in waiting)
        held = found.get(channel.device_id)
        if held is None or abs(skew.seconds) > abs(held.seconds):
            found[channel.device_id] = skew
    if contract is not None:
        fresh, connection = {}, {}
        for channel in channels.values():
            fresh[channel.device_id] = max(fresh.get(channel.device_id, 0), channel.fresh_s)
            connection[channel.device_id] = channel.device.connection_id
        since = now - timedelta(seconds=max(fresh.values()))
        refused = (DeadLetter.objects.filter(reason=DeadReason.TOO_OLD, device_id__in=list(fresh), last_at__gte=since)
                   .values('device_id').annotate(last=Max('last_at')).values_list('device_id', 'last'))
        for device_id, last in refused:
            if device_id not in found and now - last <= timedelta(seconds=fresh[device_id]):
                behind = timedelta(days=contract.late_limit_days).total_seconds()
                found[device_id] = Skew(device_id, -behind, True, last, connection[device_id] in waiting)
    return found
