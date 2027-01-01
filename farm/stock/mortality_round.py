"""Operations › Production units › Mortality round: the day's dead of a site, a production department or a system on one page,
a row a batch in a unit with fish. A round (farm/rounds.py) of the stock: each row is the mortality the unit's own dialog
records (services.record_mortality), with its questions; a voided or wrong one is put right there.

Beside the number to enter stands what is recorded of that batch in that unit on the day already, by whom and when, so the
same dead are not entered by two people; what was recorded after the page was opened is asked about at the save. The units
whose fish the person may not read are not there, and nothing says so (read.stock_of)."""
import re

from django.contrib.auth.decorators import permission_required
from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _, ngettext

from core.crud import DRAFT, render_page

from .. import rounds
from ..forms.rounds import PlacesForm
from ..forms.stock import CAUSE_HELP, MortalityRoundForm, MortalityRowForm
from ..models import Batch
from ..templatetags.stock import fish
from . import read, said, services
from .dates import site_today
from .views import _context, page_url, state_now

TYPED = re.compile(r'dead-([0-9a-f-]{36})-([0-9a-f-]{36})-count')
# After a round of at most so many units each says what it holds now, as after one mortality; the page a longer one goes back to
# (Production units) says it of them all.
STATES_SAID = 3


def _left(data, offered, site):
    """([(unit, batch)], [what was typed]) of the rows that were sent with something typed and are not among `offered`
    ([(unit, batch)]) any more: the fish left the unit, or someone recorded the last of them dead, while the round was walked.
    The first are drawn all the same, with what was typed, and the service answers them as it answers the dialog; the second
    cannot be (the unit or the batch is gone, or is none this person may read), and the header says it."""
    here = {(str(unit.pk), str(batch.pk)) for unit, batch in offered}
    typed = {}
    for pair in [match.groups() for match in map(TYPED.fullmatch, data) if match]:
        prefix = MortalityRowForm.prefix_of(*pair)
        count, notes = (data.get(f'{prefix}-{name}', '').strip() for name in ('count', 'notes'))
        if pair not in here and (count not in ('', '0') or notes):
            typed[pair] = (count or notes)[:40]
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


def _said(user, operations, skipped):
    """What the flash says of the round: the fish and the units, the rows with 0, and what the units hold now."""
    lines = [line for operation in operations for line in operation.movements.select_related(
        'unit__production_department__site')]
    units = list({line.unit_id: line.unit for line in lines}.values())
    return ' '.join(filter(None, [
        ngettext('Mortality recorded: %(fish)s fish in %(count)d unit.', 'Mortality recorded: %(fish)s fish in %(count)d units.',
                 len(units)) % {'fish': fish(-sum(line.count_delta for line in lines)), 'count': len(units)},
        ngettext('%(count)d row with 0 was skipped: none dead is not a record.',
                 '%(count)d rows with 0 were skipped: none dead is not a record.', skipped) % {'count': skipped} if skipped else '',
        state_now(user, *units) if len(units) <= STATES_SAID else '']))


@permission_required(services.RECORD, raise_exception=True)
def mortality_round(request):
    """The round: GET lists the rows, a changed day draws them again with what was typed (DRAFT), POST records them together or
    not at all."""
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
    header = MortalityRoundForm(data, today=today, lost=lost, initial={
        name: sent[name] for name in ('token', 'opened_on', 'date') if sent.get(name)})
    try:
        day = header.fields['date'].clean(header['date'].value())
    except ValidationError:
        day = today
    dead = read.deaths_on([*(unit.pk for unit, _share in offered), *(unit.pk for unit, _batch in left)], day)
    rows = []
    for unit, batch, share in [*((unit, share.batch, share) for unit, share in offered),
                               *((unit, batch, None) for unit, batch in left)]:
        prefix = MortalityRowForm.prefix_of(unit.pk, batch.pk)
        row = MortalityRowForm(data, unit=unit, batch=batch, share=share, dead=dead.get((unit.pk, batch.pk), ()), initial={
            name: sent[f'{prefix}-{name}'] for name in ('count', 'cause', 'notes') if f'{prefix}-{name}' in sent})
        row.recorded = [said.death_said(line, day, site) for line in row.dead]
        rows.append(row)
    context = _context(heading=_('Mortality round'), scope=scope, site=site, header=header, rows=rows, day=day, cause_help=CAUSE_HELP,
                       one_department=department is not None, back_url=page_url({}, site=str(site.pk) if site else ''))
    if data is not None:
        def record(entered):
            return _said(request.user, services.record_mortality_round(
                request.user, day=header.cleaned_data['date'], token=header.cleaned_data['token'],
                rows=[row.row(header.cleaned_data['opened_on']) for row in entered]),
                skipped=sum(row.none_dead for row in rows))

        response = rounds.save(request, header, rows, record=record, refused=rounds.on_rows, back=context['back_url'],
                               key=lambda token, row: services.death_key(token, row.unit, row.batch), shown_at='farm:stock_void')
        if response is None:
            response = render_page(request, 'farm/mortality_round.html', context)
            response.status_code = 422
        return response
    return render_page(request, 'farm/mortality_round.html', context)
