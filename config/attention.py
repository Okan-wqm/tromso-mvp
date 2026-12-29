"""What waits for a person's own act among the rows of Needs attention on Production › Overview: the plans whose day passed,
and the courses nobody has said were given as planned. Each is read by its own area's one reader, only for a person who may open the page where it is dealt with, and absent when there is
none. Its words are finished here once, and both looks draw them (templates/_production_overview.html,
config/production_props.py): the head's chips say `head`, once each."""
from dataclasses import dataclass

from django.urls import reverse
from django.utils.http import urlencode
from django.utils.translation import gettext as _, ngettext

from core import ui
from farm import words
from farm.harvest import read as harvest_read
from farm.health import read as health_read
from farm.health.views import LAST_DAY
from farm.stock.dates import earliest, shown_date

LISTED = 5          # the plans and the courses a row names; how many more there are is said


@dataclass(frozen=True)
class Ask:
    """One row: its kind (`data-attention`) and key, its chip (the icon, the text), what it is about, what to do, the page
    where that is done, and what the page's head says of it."""
    kind: str
    key: str
    icon: str
    chip: str
    title: str
    text: str
    url: str
    link: str
    head: str


def _named(names, count):
    """The first of them, and how many more there are."""
    more = count - len(names)
    return ', '.join([*names, *([_('and %(more)s more') % {'more': more}] if more > 0 else [])])


def _plans(user):
    """The harvests and transports planned for a day that has passed (farm.harvest.read.overdue_plans)."""
    if not ui.may_open(user, 'farm:handlingplanitem_list'):
        return []
    plans = harvest_read.overdue_plans(LISTED)
    if not plans.count:
        return []
    title = ngettext('%(count)s overdue plan', '%(count)s overdue plans', plans.count) % {'count': plans.count}
    names = [f'{plan.get_kind_display()} {plan.unit.code} {shown_date(plan.date)}' for plan in plans.first]
    return [Ask('plans', 'plans', 'clock', _('Overdue'), title, _(
        '%(plans)s. Record what was done from its plan, move the plan to a new day, or cancel it.') % {
            'plans': _named(names, plans.count)}, plans.url, _('Harvest plan'), title)]


def _courses(user):
    """The courses whose planned last day has come and nobody has confirmed (farm.health.read.last_days_open), as long as the
    day can still be changed (farm.health.services.change_last_day): for a person who may say it. The older ones wait on
    Treatments."""
    if not (user.has_perm('farm.change_treatment') and ui.may_open(user, 'farm:treatments')):
        return []
    first = earliest()
    courses = health_read.last_days_open(since=first)
    if not courses:
        return []
    title = ngettext('%(count)s last day to confirm', '%(count)s last days to confirm', len(courses)) % {'count': len(courses)}
    names = [f"{course.medicine.name if course.medicine else course.get_method_display()} "
             f"{'+'.join(unit.code for unit in course.units.all())} {shown_date(course.end_date)}" for course in courses[:LISTED]]
    text = _('%(courses)s. Say whether each was given until its planned last day: the withdrawal counts from that day.') % {
        'courses': _named(names, len(courses))}
    return [Ask('last-day', 'last-day', 'clock', str(words.GIVEN_AS_PLANNED), title,
                f"{text} {_('A last day older than %(date)s cannot be changed.') % {'date': shown_date(first)}}",
                f"{reverse('farm:treatments')}?{urlencode({'show': LAST_DAY, 'from': first.isoformat()})}", _('Treatments'),
                title)]


def asks(user):
    return [*_courses(user), *_plans(user)]


def heads(rows):
    """What the page's head says of them: [(icon, text)], each text once."""
    return list({row.head: (row.icon, row.head) for row in rows}.values())
