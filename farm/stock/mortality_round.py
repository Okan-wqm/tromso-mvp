"""Operations › Production units › Mortality round: the day's dead of a site, a production department or a system on one page,
a row a batch in a unit with fish. A round (farm/rounds.py) of the stock: each row is the mortality the unit's own dialog
records (services.record_mortality), with its questions; a voided or wrong one is put right there. A 0 is kept too: that somebody
looked in the unit and found none dead (looked.py), and so is a whole round's "none were dead where no number is entered".

Beside the number to enter stands what is recorded of that batch in that unit on the day already, by whom and when, so the
same dead are not entered by two people; what was recorded after the page was opened is asked about at the save. The units
whose fish the person may not read are not there, and nothing says so (read.stock_of)."""
import re
from datetime import timedelta

from django.contrib.auth.decorators import permission_required
from django.core.exceptions import ValidationError
from django.utils.dateparse import parse_date
from django.utils.translation import gettext as _, ngettext

from core.crud import DRAFT, render_page

from .. import placements, rounds
from ..forms.rounds import PlacesForm
from ..forms.stock import CAUSE_HELP, MortalityRoundForm, MortalityRowForm
from ..models import Batch
from ..templatetags.stock import fish
from . import looked, read, said, services, unusual
from .dates import site_today
from .views import _context, page_url, state_now

ROW = re.compile(r'dead-([0-9a-f-]{36})-([0-9a-f-]{36})')


def _left(data, offered, site):
    """([(unit, batch)], [what was typed]) of the rows that were sent with something typed and are not among `offered`
    ([(unit, batch)]) any more: the fish left the unit, or someone recorded the last of them dead, while the round was walked.
    The first are drawn all the same, with what was typed, and the service answers them as it answers the dialog; the second
    cannot be (the unit or the batch is gone, or is none this person may read), and the header says it."""
    typed = rounds.typed_off(data, ROW, ('count', 'notes'), {(str(unit.pk), str(batch.pk)) for unit, batch in offered})
    if not typed:
        return [], []
    try:
        units = {str(unit.pk): unit for unit in read.data_shown(
            PlacesForm.units(site, None, None).filter(pk__in={unit_id for unit_id, _batch_id in typed})
            .select_related('production_department__site'))}
        batches = {str(batch.pk): batch for batch in Batch.objects.select_related('species').filter(
            pk__in={batch_id for _unit_id, batch_id in typed})}
    except ValidationError:                                     # an id that is none: no row of this page
        return [], list(typed.values())
    kept = {(unit_id, batch_id): (units[unit_id], batches[batch_id]) for unit_id, batch_id in typed
            if unit_id in units and batch_id in batches}
    return list(kept.values()), [text for pair, text in typed.items() if pair not in kept]


def _said(user, operations, none_dead):
    """What the flash says of the round: the fish and the units, the units somebody looked in and found none dead, and what those
    with dead fish hold now."""
    lines = [line for operation in operations for line in operation.movements.select_related(
        'unit__production_department__site')]
    units = list({line.unit_id: line.unit for line in lines}.values())
    return ' '.join(filter(None, [
        ngettext('Mortality recorded: %(fish)s fish in %(count)d unit.', 'Mortality recorded: %(fish)s fish in %(count)d units.',
                 len(units)) % {'fish': fish(-sum(line.count_delta for line in lines)), 'count': len(units)} if units else '',
        looked.recorded_said(*none_dead),
        state_now(user, *units) if len(units) <= rounds.STATES_SAID else '']))


def _past(text, today):
    """Whether `text` is a day before today."""
    try:
        day = parse_date(text)
    except ValueError:                                          # written as a day, and none
        return False
    return day is not None and day < today


@permission_required(services.RECORD, raise_exception=True)
def mortality_round(request):
    """The round: GET lists the rows, a changed day draws them again with what was typed (DRAFT), POST records them together or
    not at all."""
    at_own_site = rounds.at_own_site(request)
    if at_own_site is not None:
        return at_own_site
    scope = PlacesForm(request.GET)
    site, department, system = scope.places()
    units = sorted(PlacesForm.units(site, department, system).select_related('production_department__site'),
                   key=lambda unit: (unit.production_department.name, unit.code))
    stock = read.stock_of(units)
    offered = [(unit, share) for unit in units if unit.pk in stock for share in stock[unit.pk].shares]
    if len(offered) > services.ROUND_ROWS:
        offered = []
        scope.add_error(None, _('More than %(rows)d rows: choose a production department or a system.')
                        % {'rows': services.ROUND_ROWS})
    draft = request.method == 'POST' and DRAFT in request.POST
    sent = request.POST if request.method == 'POST' else {}
    data = request.POST if sent and not draft else None
    left, lost = _left(sent, [(unit, share.batch) for unit, share in offered], site) if site is not None else ([], [])
    today = site_today(site)
    # opened for another day (`?date=`, a round of yesterday nobody recorded: config/attention.py), until the page itself is sent
    asked = {'date': request.GET['date']} if not sent and _past(request.GET.get('date', ''), today) else {}
    header = MortalityRoundForm(data, today=today, lost=lost, initial={
        **asked, **{name: sent[name] for name in ('token', 'opened_on', 'date') if sent.get(name)}})
    try:
        day = header.fields['date'].clean(header['date'].value())
    except ValidationError:
        day = today
    dead = read.deaths_on([*(unit.pk for unit, _share in offered), *(unit.pk for unit, _batch in left)], day)
    seen = looked.rounds([*(unit for unit, _share in offered), *(unit for unit, _batch in left)], day, day)
    rows = []
    for unit, batch, share in [*((unit, share.batch, share) for unit, share in offered),
                               *((unit, batch, None) for unit, batch in left)]:
        prefix = MortalityRowForm.prefix_of(unit.pk, batch.pk)
        row = MortalityRowForm(data, unit=unit, batch=batch, share=share, dead=dead.get((unit.pk, batch.pk), ()), initial={
            name: sent[f'{prefix}-{name}'] for name in ('count', 'cause', 'notes') if f'{prefix}-{name}' in sent})
        row.recorded = [said.death_said(line, day, site) for line in row.dead]
        row.looked = seen.get((unit.pk, day))
        row.looked_said = looked.said(row.looked) if row.looked is not None else ''
        rows.append(row)
    chips = placements.of({row.unit.pk: row.unit for row in rows}.values(), request.user)       # a trial's care instructions
    for row in rows:
        row.placements = chips.get(row.unit.pk, ())
    shown = list({row.unit.pk: row.unit for row in rows}.values())
    yesterday = today - timedelta(days=1)
    missing = [unit.code for found in looked.missing(shown) for unit in found.units] if day == today else []
    forgotten = [unit.code for found in looked.forgotten(shown) for unit in found.units] if day in (today, yesterday) else []
    context = _context(heading=_('Mortality round'), scope=scope, site=site, header=header, rows=rows, day=day, cause_help=CAUSE_HELP,
                       missing=', '.join(missing), forgotten=', '.join(forgotten), yesterday=yesterday,
                       can_void=request.user.has_perm(services.VOID),
                       one_department=department is not None, back_url=page_url({}, site=str(site.pk) if site else ''))
    if data is not None:
        def without():
            """The rows on which somebody says that none were dead: a 0, and the empty ones when the round says it of them all (of
            those the page showed: a unit stocked since is none they looked in); not those of a unit with dead fish on another row."""
            dying = {row.unit.pk for row in rows if row.entered()}
            every = header.cleaned_data['none_dead']
            return [row for row in rows if row.unit.pk not in dying and (
                row.none_dead or every and row.left_empty() and row.add_prefix('shown_mark') in request.POST)]

        def record(entered):
            none, opened = without(), header.cleaned_data['opened_on']
            # a round left open overnight is asked about once: on its dead fish when it has any, else on the first row without
            answer = None if entered else unusual.Answer(next(filter(None, (row.cleaned_data['unusual_ack'] for row in none)), ''), opened)
            return _said(request.user, *looked.record_round(
                request.user, day=header.cleaned_data['date'], token=header.cleaned_data['token'], rows=[row.row(opened) for row in entered],
                none_dead={row.unit.pk: row.unit for row in none}.values(), answer=answer))

        def refused(error, header, entered):
            if 'unusual_ack' in getattr(error, 'error_dict', {}) and getattr(error, 'rows', None) is None:
                without()[0].add_service_error(error)
            else:
                rounds.on_rows(error, header, entered)

        response = rounds.save(request, header, rows, record=record, refused=refused, back=context['back_url'],
                               key=lambda token, row: services.death_key(token, row.unit, row.batch), shown_at='farm:stock_void')
        if response is None:
            response = render_page(request, 'farm/mortality_round.html', context)
            response.status_code = 422
        return response
    return render_page(request, 'farm/mortality_round.html', context)
