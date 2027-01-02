"""What is done about a rise in mortality (farm/stock/raised.py), said beside it wherever it stands: the health event of it that is
open, with what it still asks (farm/health/assessment.py), else the way to record one, with the unit, its day and its kind filled in.
An open event is a rise's when it is dated within the rise's days, or while its question of § 14 is still to be answered: what was
answered of the fish that died last month says nothing of those that died today. An older one is named, and the rise asked for anew.
The overviews, Production units and the unit's drawer ask `beside`; each word of it is said here once."""
from dataclasses import dataclass
from datetime import timedelta
from urllib.parse import urlencode

from django.urls import reverse
from django.utils.translation import gettext as _

from ..models import HealthEvent
from ..models.health import EventKind
from ..stock.dates import shown_date
from . import assessment, read


@dataclass(frozen=True)
class Rise:
    """A rise, its open health event (None: none the person may read), what is asked next, and where that is done."""
    found: object           # farm.stock.raised.Raised
    event: object
    asks: str
    url: str
    link: str
    opens: bool = False     # a form, opened in a dialog


def record_url(found):
    """The form of the health event of a rise, filled in."""
    return f"{reverse('farm:healthevent_create')}?{urlencode({'unit': found.unit.pk, 'kind': EventKind.MORTALITY.value, 'date': found.day.isoformat()})}"


def chip(found):
    return _('Critical mortality') if found.critical else _('Raised mortality')


def _answers(event, found):
    """Whether an open mortality event is the one of this rise."""
    return event.date > found.day - timedelta(days=found.days) or bool(assessment.welfare_asked(event))


def beside(user, rises):
    """[Rise] of some Raised, in their order, for the person looking."""
    rises = list(rises)
    may_read, may_record = user.has_perm('farm.view_healthevent'), user.has_perm('farm.add_healthevent')
    events = read.open_events([found.unit for found in rises]) if rises and may_read else {}
    said = []
    for found in rises:
        deaths = [each for each in events.get(found.unit.pk, ()) if each.kind == HealthEvent.Kind.MORTALITY]
        event = next((each for each in deaths if _answers(each, found)), None)
        older = max((each.date for each in deaths), default=None) if event is None else None
        unit_url = f"{reverse('farm:production_units')}?{urlencode({'unit': found.unit.pk})}"
        if event is not None:
            asks = ' '.join(filter(None, [_('Health event recorded for %(day)s.') % {'day': shown_date(event.date)},
                                          assessment.welfare_asked(event), assessment.asked(event)]))
            opens = 'edit' if user.has_perm('farm.change_healthevent') else 'detail'
            url, link = reverse(f'farm:healthevent_{opens}', args=[event.pk]), _('Health event')
        elif may_record:
            asks = _('Check the fish and the water, and record the rise as a health event: it asks for the vet’s assessment, and '
                     'whether Mattilsynet must be told.')
            url, link = record_url(found), _('Record health event')
        else:
            asks = _('Check the fish and the water, and tell who is responsible for the fish’s health.')
            url, link = unit_url, _('Production units')
        if older is not None:
            asks = f"{asks} {_('The health event of %(day)s, still open, is from before this rise.') % {'day': shown_date(older)}}"
        said.append(Rise(found, event, asks, url, link, opens=url != unit_url))
    return said
