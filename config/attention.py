"""What waits for a person's own act among the rows of Needs attention on Production › Overview: the plans whose day
passed. Each is read by its own area's one reader, only for a person who may open the page where it is dealt with, and absent when there is
none. Its words are finished here once, and both looks draw them (templates/_production_overview.html,
config/production_props.py): the head's chips say `head`, once each."""
from dataclasses import dataclass

from django.utils.translation import gettext as _, ngettext

from core import ui
from farm.harvest import read as harvest_read
from farm.stock.dates import shown_date

LISTED = 5          # the plans a row names; how many more there are is said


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


def asks(user):
    return _plans(user)


def heads(rows):
    """What the page's head says of them: [(icon, text)], each text once."""
    return list({row.head: (row.icon, row.head) for row in rows}.values())
