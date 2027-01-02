"""Operations › Feeding › Meal board › Feeding round: what was fed in the units of a site, a production department or a system on
one page, a row for a unit's fish and one for the cleaner fish beside them. A round (farm/rounds.py) of the feeding: each row is
the feeding the unit's own dialog records (services.record_feeding), with its questions; a voided or wrong one is put right there.

It is no second meal board: what the ration is and why stands on the board, which opens this page with its own filters. A row says
of it only what the person who feeds needs beside the amount: what its water says (meal_water), the next meal and its feed, what is left,
or why there is none, and when the fish were last fed, all read as the board reads them, and what everyone who works the unit must read (a trial's care
instructions, its diet among them). None of it is filled in as given: the amount is what was fed.

Beside the amount stands what is recorded of those fish on the day already, by whom and when; what was recorded after the page was
opened is asked about at the save. The units whose fish the person may not read are not there, and nothing says so."""
import re
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import permission_required
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils.translation import gettext as _, ngettext

from core import sealing
from core.crud import DRAFT, render_page

from .. import placements, rounds, words
from ..forms.feeding import DaysFish, FeedingRoundForm, FeedingRowForm, active_feeds
from ..forms.rounds import PlacesForm
from ..handling import check
from ..models import FeedingRecord
from ..models.feeding import FeedTarget
from ..stock import read as stock_read, views as stock_views
from ..stock.dates import local_today, site_today
from ..stock.services import ROUND_ROWS
from ..templatetags.feeding import amount, feed_kg, feed_said
from . import meal_water, read, services
from .said import fed_said
from .views import BOARD, _context, noticed

ROW = re.compile(f'fed-([0-9a-f-]{{36}})-({"|".join(FeedTarget.values)})')


def _left(data, offered, site):
    """([(unit, target)], [what was typed]) of the rows that were sent with something typed and are not among `offered` any more:
    the fish left the unit, or the unit was closed, while the round was walked. The first are drawn all the same, with what was
    typed, and the service answers them as it answers the dialog (fish fed in the morning and harvested at noon were fed); the
    second cannot be, and the header says it."""
    typed = rounds.typed_off(data, ROW, ('amount_kg', 'notes'), {(str(unit.pk), target) for unit, target in offered})
    if not typed:
        return [], []
    try:
        units = {str(unit.pk): unit for unit in stock_read.data_shown(
            PlacesForm.units(site, None, None).filter(pk__in={unit_id for unit_id, _target in typed})
            .select_related('production_department__site'))}
    except ValidationError:                                     # an id that is none: no row of this page
        return [], list(typed.values())
    return ([(units[unit_id], target) for unit_id, target in typed if unit_id in units],
            [text for (unit_id, _target), text in typed.items() if unit_id not in units])


def _ration_said(lines, meal, now):
    """What the day's ration is to the fish of a row (`lines`: read.meal_lines), in the board's words: their next meal (`meal`:
    read.meal_of) and its feed when the day is today (`now`), what is left of the day's ration, or why they have none;
    nothing of a day that is over without fish there, or that the person may not read."""
    said, several = [], len(lines) > 1
    if lines and all(line['share'].ration_kg is not None for line in lines):
        left = _('%(kilos)s left') % {'kilos': feed_kg(sum(line['share'].left_kg for line in lines))}
        if meal is not None and now:
            feed = f' {feed_said(meal["feed"])}' if meal['feed'] is not None else ''
            said.append(f'{words.NEXT_MEAL}: {feed_kg(meal["amount_kg"])}{feed} · {left}')
        else:
            said.append(f'{words.NEXT_MEAL}: {words.RATION_GIVEN}' if now and meal is None else left)
    for line in lines:
        name = f'{line["batch"].code}: ' if several else ''
        if line['share'].end.cleaner_fish:
            said.append(str(words.CLEANER_FISH_NO_FEEDING_TABLE_OF_THEIR))
        elif line['why']:
            said.append(f'{name}{line["why"]}')
        if line['feed_until']:
            said.append(f'{name}{line["feed_until"]}')
    if now and not said:
        said.append(f'{words.NEXT_MEAL}: {words.NO_DATA}')
    return list(dict.fromkeys(said))


def _said(user, records, skipped):
    """What the flash says of the round: the feed and the units, the rows with 0, and what the units hold now."""
    units = list({record.unit_id: record.unit for record in records}.values())
    return ' '.join(filter(None, [
        ngettext('Feeding recorded: %(kilos)s kg in %(count)d unit.', 'Feeding recorded: %(kilos)s kg in %(count)d units.',
                 len(units)) % {'kilos': amount(sum(record.amount_kg for record in records)), 'count': len(units)},
        ngettext('%(count)d row with 0 was skipped: no feed given is not a record.',
                 '%(count)d rows with 0 were skipped: no feed given is not a record.', skipped) % {'count': skipped}
        if skipped else '',
        stock_views.state_now(user, *units) if len(units) <= rounds.STATES_SAID else '']))


@permission_required((services.RECORD, services.VIEW), raise_exception=True)
def feeding_round(request):
    """The round: GET lists the rows, a changed day draws them again with what was typed (DRAFT), POST records them together or
    not at all."""
    at_own_site = rounds.at_own_site(request)
    if at_own_site is not None:
        return at_own_site
    scope = PlacesForm(request.GET)
    site, department, system = scope.places()
    units = sorted(PlacesForm.units(site, department, system).select_related('production_department__site'),
                   key=lambda unit: (unit.production_department.name, unit.code))
    stock = stock_read.stock_of(units)
    offered = [(unit, target) for unit in units if unit.pk in stock for target in FeedTarget.values
               if stock[unit.pk].of(target).count]
    if len(offered) > ROUND_ROWS:
        offered = []
        scope.add_error(None, _('More than %(rows)d rows: choose a production department or a system.') % {'rows': ROUND_ROWS})
    draft = request.method == 'POST' and DRAFT in request.POST
    sent = request.POST if request.method == 'POST' else {}
    data = request.POST if sent and not draft else None
    left, lost = _left(sent, offered, site) if site is not None else ([], [])
    today = site_today(site)
    header = FeedingRoundForm(data, today=today, lost=lost, initial={
        name: sent[name] for name in ('token', 'opened_on', 'date', 'time', 'meals') if sent.get(name)})
    try:
        day = header.fields['date'].clean(header['date'].value())
    except ValidationError:
        day = today
    rows = _rows(request.user, data, sent, [*offered, *left], stock, min(day, today))
    board = {'site': site, 'department': department, 'system': system}
    context = _context(BOARD, title=_('Feeding round'), heading=_('Feeding round'), scope=scope, site=site, header=header, rows=rows,
                       day=day, one_department=department is not None,
                       back_url=f'{reverse(BOARD)}?{urlencode({key: str(each.pk) for key, each in board.items() if each})}')
    if data is not None:
        def record(entered):
            records = services.record_feeding_round(
                request.user, day=header.cleaned_data['date'], time=header.cleaned_data['time'], meals=header.cleaned_data['meals'],
                token=header.cleaned_data['token'], opened=header.cleaned_data['opened_on'], ack=header.cleaned_data['unusual_ack'],
                rows=[row.row() for row in entered])
            _notice(request, records, entered)
            return _said(request.user, records, skipped=sum(row.none_given for row in rows))

        response = rounds.save(request, header, rows, record=record, refused=rounds.on_rows, back=context['back_url'],
                               key=lambda token, row: services.feeding_key(token, row.unit, row.target), shown_at='farm:feeding_void')
        if response is None:
            response = render_page(request, 'farm/feeding_round.html', context)
            response.status_code = 422
        return response
    return render_page(request, 'farm/feeding_round.html', context)


def _notice(request, records, entered):
    """What a feeding's own dialog says after it (views.noticed), of every record: the same words once, with the units they are
    of."""
    said = {}
    for record, row in zip(records, entered):
        for text in noticed(record, row.unlisted_said()):
            said.setdefault(text, []).append(record.unit.code)
    for text, codes in said.items():
        messages.warning(request, f'{", ".join(dict.fromkeys(codes))}: {text}')


def _rows(user, data, sent, offered, stock, day):
    """The row of each (unit, target) of `offered`, read for the page at once: one walk of the units for the fish of `day`, their
    ration and when they were last fed, one read of the day's feedings."""
    if not offered:
        return []
    units = {unit.pk: unit for unit, _target in offered}
    projection = read.project(list(units), [(unit_id, day) for unit_id in units], measured_from=True)
    # a day inside a cell the person may not read: the row says nothing of it, as of a day without fish; the service refuses it
    hidden = {unit_id for unit_id, _day in sealing.hidden_places(FeedingRecord, [(unit_id, day) for unit_id in units])}
    books = {unit_id: projection.walked.days[unit_id, day] for unit_id in units if unit_id not in hidden}
    batches = stock_read.batches_of({batch_id for book in books.values() for batch_id in (*book.start, *book.end)})
    fish = {unit_id: DaysFish(units[unit_id], day, book, batches) for unit_id, book in books.items()}
    recorded = read.recorded_on(list(units), day)
    last = {target: read.last_fed_in({pk: item.of(target) for pk, item in stock.items() if item.of(target).count},
                                     lines=projection.walked.lines) for target in {target for _unit, target in offered}}
    feeds = {str(feed.pk): feed for feed in active_feeds()}
    chips, usual = placements.of(list(units.values()), user), read.last_feeds(list(units))
    waters = meal_water.of([unit for unit in units.values() if day == local_today(unit)], user)
    rows = []
    for unit, target in offered:
        unit_day, here = projection.days.get((unit.pk, day)), local_today(unit)
        cleaner = target == FeedTarget.CLEANER_FISH
        lines = [line for line in read.meal_lines(unit_day, batches, day) if line['cleaner'] == cleaner]
        meal = read.meal_of(lines) if day == here else None
        prefix = FeedingRowForm.prefix_of(unit.pk, target)
        row = FeedingRowForm(data, unit=unit, target=target, fish=fish.get(unit.pk), feeds=feeds, meal=meal, usual=usual.get((unit.pk, target)),
                             recorded=recorded.get((unit.pk, target), ()), initial={
            name: sent[f'{prefix}-{name}'] for name in ('amount_kg', 'feed', 'notes') if f'{prefix}-{name}' in sent})
        row.stock = stock[unit.pk].of(target) if unit.pk in stock and stock[unit.pk].of(target).count else None
        row.cleaner, row.placements = cleaner, chips.get(unit.pk, ())
        row.recorded = [fed_said(record, unit.production_department.site) for record in recorded.get((unit.pk, target), ())]
        row.ration = _ration_said(lines, meal, day == here)
        row.read_water(waters.get(unit.pk))
        notes = read.ration_notes(lines)            # the temperature it is read at: its source, or the stand-in's warning (Basis.stand_in_note)
        row.source = notes['said']
        row.warnings = [*notes['stand_in'], *filter(None, [row.unlisted_said()])]
        row.last_fed = check.last_fed_said(last[target].get(unit.pk), unit, here) if row.stock and day == here else ''
        rows.append(row)
    return rows
