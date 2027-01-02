"""An open infectious event goes where its fish go. A health event names the units it was seen in; fish moved out of one of them since
carry it into the unit they come to, and from there on. `at` says it on read, from the ledger: nothing is written on the event, so a
move that is voided takes it back. The drawer of a unit and the monitoring cards show it there, and a stock operation that takes fish
out of such a unit or into it is asked about (farm.stock.services.`_infected`): a question, never a refusal.

A listed disease stops the fish of its whole site besides, under the law (farm.health.read.stopping_movements)."""
import copy
from collections import defaultdict
from dataclasses import dataclass
from datetime import date

from django.db.models import Q
from django.utils.translation import gettext as _

from core import sealing
from farm.models import HealthEvent, Tank
from farm.models.stock import MovementKind
from farm.stock import read as stock_read
from farm.stock.dates import shown_date

from . import diseases, read


@dataclass(frozen=True)
class Carried:
    """An event in a unit it does not name: the unit its fish came from, and the day."""
    event: HealthEvent
    source: str
    day: date

    @property
    def said(self):
        return _('with fish from %(unit)s on %(day)s') % {'unit': self.source, 'day': shown_date(self.day)}


def _open(day=None):
    """The live events of an infectious diagnosis open now, or on `day`, with their units."""
    events = HealthEvent.objects.filter(diagnosis__in=diseases.ASKED_AT_MOVES)
    events = events.filter(closed_on__isnull=True) if day is None else events.filter(
        Q(closed_on__isnull=True) | Q(closed_on__gt=day), date__lte=day)
    return list(events.select_related('site').prefetch_related('units'))


def _stays_until(spans, unit_id, day):
    """The day until which the unit has held fish without a break since `day` (None: to now)."""
    until = day
    for began, ended in sorted(spans.of_unit.get(unit_id, {}).values(), key=lambda span: span[0]):
        if began <= until and (ended is None or ended > until):
            if ended is None:
                return None
            until = ended
    return until


def carried(day=None):
    """{unit id: [Carried]} of the units fish of an open infectious event were moved to, and that have held fish since: as the
    person looking may read the events and the moves. `day`: the events open on it, and the moves up to it."""
    events = _open(day)
    if not events:
        return {}
    moves = defaultdict(dict)           # (operation, pair) -> {'out': unit id, 'in': unit id, 'day'}
    lines = stock_read.live_lines().filter(kind__in=(MovementKind.TRANSFER_OUT, MovementKind.TRANSFER_IN),
                                           operation__date__gte=min(event.date for event in events))
    if day is not None:
        lines = lines.filter(operation__date__lte=day)
    for line in lines.order_by('operation__date', 'pk').values('operation_id', 'pair', 'unit_id', 'kind', 'operation__date'):
        move = moves[line['operation_id'], line['pair']]
        move['day'] = line['operation__date']
        move['out' if line['kind'] == MovementKind.TRANSFER_OUT else 'in'] = line['unit_id']
    steps = [(move['day'], move['out'], move['in']) for move in moves.values() if 'out' in move and 'in' in move]
    if not steps:
        return {}
    spans = stock_read.Spans()
    first = {}
    for at, _source, unit_id in steps:
        first[unit_id] = min(at, first.get(unit_id, at))
    spans.units(first)
    whole = {site: set(units) for site, units in _units_of({event.site_id for event in events if not event.units.all()}).items()}
    found = defaultdict(list)
    codes = dict(Tank.all_objects.filter(pk__in={source for _at, source, _unit in steps}).values_list('pk', 'code'))
    for event in events:
        named = {unit.pk for unit in event.units.all()} or whole.get(event.site_id, set())
        reached = {}                    # unit id -> (the day its first fish of the event came, the unit they came from)
        for at, source, unit_id in steps:
            if at < event.date or unit_id in named:
                continue
            if source not in named:
                if source not in reached:
                    continue
                until = _stays_until(spans, source, reached[source][0])
                if until is not None and until < at:
                    continue
            if unit_id not in reached or (until := _stays_until(spans, unit_id, reached[unit_id][0])) is not None and until < at:
                reached[unit_id] = at, source
        for unit_id, (at, source) in reached.items():
            if _stays_until(spans, unit_id, at) is None:
                found[unit_id].append(Carried(event, codes.get(source, ''), at))
    return dict(found)


def _units_of(site_ids):
    found = defaultdict(list)
    if site_ids:
        for unit_id, site_id in Tank.all_objects.filter(production_department__site__in=site_ids).values_list(
                'pk', 'production_department__site_id'):
            found[site_id].append(unit_id)
    return found


def at(units):
    """{unit id: [HealthEvent]} of every unit given: the open events that concern it (read.open_events), then the infectious ones its
    fish brought from another unit, each with `came`: how ('' for one that names the unit or its site)."""
    found = read.open_events(units)
    for events in found.values():
        for event in events:
            event.came = ''
    brought = carried()
    for unit in units:
        for each in brought.get(unit.pk, ()):
            if all(each.event.pk != event.pk for event in found[unit.pk]):
                event = copy.copy(each.event)
                event.came = each.said
                found[unit.pk].append(event)
    return found


@dataclass(frozen=True)
class Asked:
    """What a person who takes fish out of units with an open infectious event, or into them, is asked about."""
    event: HealthEvent
    units: tuple            # the codes of the units it is open in
    brought: tuple          # those of the units that hold fish from there
    leave: bool             # whether fish leave one of them

    @property
    def said(self):
        """Its name, where it is, what the vet recommends; of an event the reader may not read, the site and the rule alone
        (the sentences of a store of words: core.audit.sealed names the event)."""
        event = self.event
        sealing.name(HealthEvent, [event.pk])
        where = self.units or sorted(unit.code for unit in event.units.all()) or [event.site.name]
        what = {'units': ', '.join(where), 'date': shown_date(event.date), 'disease': event.get_diagnosis_display(),
                'site': event.site.name}
        words = []
        if event.pk in sealing.hidden_among(HealthEvent, [event.pk]):
            words.append(_('An infectious disease is open in a unit at %(site)s.') % what)
        elif event.confirmation == HealthEvent.Confirmation.CONFIRMED:
            words.append(_('%(disease)s is confirmed in %(units)s (health event of %(date)s).') % what)
        else:
            words.append(_('%(disease)s is suspected in %(units)s (health event of %(date)s).') % what)
        if event.pk not in sealing.hidden_among(HealthEvent, [event.pk]):
            if self.brought:
                words.append(_('Fish from there are in %(units)s.') % {'units': ', '.join(self.brought)})
            if event.recommendations:
                advice = event.recommendations.strip()
                words.append(_('The recommendation: %(text)s') % {'text': advice if advice[-1:] in '.!?' else f'{advice}.'})
        words.append(_('The fish may carry it to where they go.') if self.leave else _('The fish come to where it is.'))
        return ' '.join(words)


def asked(user, left, reached, day, stopped=()):
    """[Asked] of a person who takes fish out of the units `left` or into `reached` ({unit id: Tank}) on `day`: every open infectious
    event there but `stopped`, the events asked about as a listed disease's already. As the person may read them: one they may not
    read is not told of here (a listed disease is, without its name)."""
    with sealing.as_viewer(user):
        events, known = _open(day), {event.pk for event in stopped}
        brought = carried(day) if events else {}
        found = []
        for event in events:
            named = {unit.pk for unit in event.units.all()}

            def own(unit, event=event, named=named):
                return unit.production_department.site_id == event.site_id and read.concerns(named, unit.pk)

            def came(unit, event=event):
                return not own(unit) and any(each.event.pk == event.pk for each in brought.get(unit.pk, ()))
            there, moved = (tuple(sorted({unit.code for unit in (*left.values(), *reached.values()) if has(unit)})) for has in (own, came))
            if event.pk not in known and (there or moved):
                found.append(Asked(event, there, moved, any(own(unit) or came(unit) for unit in left.values())))
        return found
