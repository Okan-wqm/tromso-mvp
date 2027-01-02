"""The recommendation of a health event as a task (farm/health/advice.py): the keeper who may not read the health events gets the vet's
word where their work is. One open task an event, at its unit (or its site, when it names several units or none), for everyone who
records what happens to the fish and can read Tasks; whoever does it, it is done for all. It follows the event: other words, or other
units, change the open task; the recommendation taken away, the event closed or voided, cancel it, with that as the reason. Done or
cancelled by a person it stays so, until other words are recommended; cancelled with its event (Task.cancelled_with_event) it is made
again when the event is opened again, or the same is recommended again."""
from django.db.models import Q
from django.utils.translation import gettext as _

from core import people, sealing
from farm.stock.dates import site_today

from . import read, services
from .models import OPEN_STATUSES, Category, Priority, Task

NAMED = 5                   # so many units are named in the title, the others as "and N more"


def _keepers():
    """Who the task is for: who records on the fish and can read Tasks, without the platform admin, who keeps none."""
    return list(read.readers().filter(pk__in=people.who_can('farm', 'add_stockoperation').values('pk'), is_superuser=False))


def _said(event):
    """(the task's title, its place)."""
    units = list(event.units.select_related('production_department__site').order_by('code'))
    named = ', '.join(unit.code for unit in units[:NAMED]) or event.site.name
    if len(units) > NAMED:
        named = f'{named} {_("and %(more)s more") % {"more": len(units) - NAMED}}'
    return (_('Fish health recommends: %(units)s') % {'units': named})[:200], units[0] if len(units) == 1 else event.site


def _why_over(event):
    if event.is_deleted:
        return _('The health event was voided.')
    if event.closed_on:
        return _('The health event was closed.')
    return '' if event.recommendations.strip() else _('The recommendation was taken back.')


def follow(user, event):
    """Makes, changes or cancels the event's task, as the event stands now. Inside the event's own save."""
    with sealing.system('the task of a recommendation: every task of its event, as stored'):
        made = list(Task.all_objects.filter(Q(is_deleted=False) | Q(status__in=OPEN_STATUSES), health_event=event).order_by('created_at'))
    standing = [task for task in made if not task.is_deleted and task.status in OPEN_STATUSES]
    over = _why_over(event)
    if over:
        for task in standing:
            services.follow_event(user, task, cancelled=over)
        return
    title, place = _said(event)
    if standing:
        for task in standing:
            services.follow_event(user, task, title=title, description=event.recommendations, place=place)
    elif not any(task.description == event.recommendations and not task.cancelled_with_event for task in made):
        services.make_of_event(user, event, place, _keepers(), title=title, description=event.recommendations,
                               category=Category.HEALTH, priority=Priority.HIGH, due_date=site_today(event.site))
