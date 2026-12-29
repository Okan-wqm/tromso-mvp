"""How the task pages write a place, a person and a recurring task's rule."""
from django import template
from django.utils import formats
from django.utils.translation import gettext as _, ngettext

from .. import places, read, services
from ..models import OPEN_STATUSES, Frequency, Weekday

register = template.Library()


@register.filter
def place_label(place):
    return places.label(place) if place is not None else '—'


@register.filter
def place_context(place):
    return places.context(place) if place is not None else ''


@register.filter
def place_kind(place):
    return places.kind_label(place) if place is not None else ''


@register.filter
def person(user):
    return read.person(user) if user is not None else ''


@register.filter
def people(users):
    """The people a task is for, by name, in one line."""
    return read.names(users)


@register.simple_tag(takes_context=True)
def look_up_records(context, tasks):
    """Before a list's rows are drawn: the records its tasks end in, asked for all of them at once."""
    read.look_up_records(context['request'].user, tasks)
    return ''


@register.simple_tag(takes_context=True)
def finishing(context, task):
    """How the person looking may finish the task from its row: 'press' (one press does it), 'dialog' (it asks something
    first), '' for a task that is closed or that they may not work on."""
    user = context['request'].user
    if task.status not in OPEN_STATUSES or not services.may_work_on(user, task):
        return ''
    return 'dialog' if services.asks(user, task) else 'press'


@register.filter
def out_of_reach(reached):
    """What there is to say of the people a task is for who never see it (tasks.read.reaching), a line per reason."""
    lines = []
    if reached is not None and reached.lost:
        lines.append(_('Can no longer read tasks: %(names)s') % {'names': people(reached.lost)})
    if reached is not None and reached.blind:
        lines.append(_('Do not see this place, confidential work is done there: %(names)s') % {'names': people(reached.blind)})
    return lines


@register.filter
def rule_text(series):
    """A recurring task's rule in words: "Every 2 weeks on Monday, Thursday at 08:00"."""
    count = series.interval
    if series.frequency == Frequency.DAILY:
        text = ngettext('Every day', 'Every %(count)d days', count) % {'count': count}
    elif series.frequency == Frequency.WEEKLY:
        days = ', '.join(str(Weekday(day).label) for day in sorted(series.weekdays))
        text = ngettext('Every week on %(days)s', 'Every %(count)d weeks on %(days)s', count) % {
            'count': count, 'days': days}
    else:
        text = ngettext('Every month on day %(day)d', 'Every %(count)d months on day %(day)d', count) % {
            'count': count, 'day': series.day_of_month}
    if series.due_time is not None:
        text = _('%(rule)s at %(time)s') % {'rule': text, 'time': formats.time_format(series.due_time, 'TIME_FORMAT')}
    return text
