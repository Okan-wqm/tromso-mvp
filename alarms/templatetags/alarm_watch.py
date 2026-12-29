"""{% alarm_watch %}: whether the alarms are being checked and sent, said on the pages that show or promise alarms
(alarms/watch.py: one query). Nothing is said while they are;
- `promise=True` (the water page) also says what a warning or critical value does, and when they were last checked;
- `sent_note=True` (the monitoring wall, the Sensors overview) also says that nothing is sent while no transport is
  connected;
- `live=True` (the monitoring wall, left open for hours) has the notice asked for again every poll interval
  (frontend/poll.ts, alarms.views.alarm_watch_notice), so a worker that stops is said without a reload.

{% empty_shifts %}, on the Shift schedule for who plans it: when nobody is on shift whom the recipient rules count on, days
ahead (alarms.read.empty_shifts, in the words of Alarm recipients)."""
from django import template
from django.conf import settings

from .. import read, watch
from ..models import Channel
from ..transports import connected_channels

register = template.Library()


def notice(promise=False, sent_note=False):
    return {'watch': watch.state(), 'promise': promise, 'sent_note': sent_note,
            'connected': Channel.PUSH in connected_channels()}


@register.inclusion_tag('alarms/_watch.html')
def alarm_watch(promise=False, sent_note=False, live=False):
    return {**notice(promise, sent_note), 'live': live, 'poll_seconds': settings.ALARM_WORKER['stale_after'] // 3}


@register.inclusion_tag('alarms/_empty_shifts.html', takes_context=True)
def empty_shifts(context):
    user = context['request'].user
    plans = any(user.has_perm(f'hr.{verb}_shiftassignment') for verb in ('add', 'change'))
    return {'empty_shifts': read.empty_shifts(planner=user) if plans else []}
