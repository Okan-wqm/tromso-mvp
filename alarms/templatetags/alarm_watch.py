"""{% alarm_watch %}: whether the alarms are being checked and sent, said on the pages that show or promise alarms
(alarms/watch.py: one query). Nothing is said while they are. In the new look every page says it once, in the line at its top
(core/ui.py `watch_item`), which leads to the Alarms page: there, and on the monitoring wall, which has no such line, this says
the whole of it;
- `promise=True` (the water page, in "How values are judged") says what a warning or critical value does and when they were last
  checked, and in the new look nothing else;
- `sent_note=True` (the monitoring wall, the Sensors overview) also says that nothing is sent while no transport is
  connected;
- `live=True` (the monitoring wall, left open for hours) has the notice asked for again every poll interval
  (frontend/poll.ts, alarms.views.alarm_watch_notice), so a worker that stops is said without a reload.

{% empty_shifts %}, on the Shift schedule for who plans it: when nobody is on shift whom the recipient rules count on, days
ahead (alarms.read.empty_shifts, in the words of Alarm recipients)."""
from django import template
from django.conf import settings

from .. import read, watch
from ..resources import shift_notices
from ..models import Channel
from ..transports import connected_channels

register = template.Library()


def notice(promise=False, sent_note=False, above=False):
    """`above`: whether the line at the page's top says already that they are not checked or sent."""
    return {'watch': watch.state(), 'promise': promise, 'sent_note': sent_note, 'above': above,
            'connected': Channel.PUSH in connected_channels()}


@register.inclusion_tag('alarms/_watch.html', takes_context=True)
def alarm_watch(context, promise=False, sent_note=False, live=False):
    return {**notice(promise, sent_note, above=promise and bool(context.get('UI_NEXT'))), 'live': live, 'poll_seconds': settings.ALARM_WORKER['stale_after'] // 3}


@register.inclusion_tag('alarms/_empty_shifts.html', takes_context=True)
def empty_shifts(context):
    user = context['request'].user
    return {'said': shift_notices(read.empty_shifts(planner=user) if read.plans_shifts(user) else [])}
