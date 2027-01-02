"""A round: what one person records place by place on one page, a row a place, and saves together (the water round,
farm.water.views.record_round; the mortality round, farm.stock.mortality_round). What every round does alike stands here and in
farm/round.html; a round adds its rows, its service and its words.

- The places are its address (farm.forms.rounds.PlacesForm), so a round of one hall can be kept as a link.
- An empty row is skipped (`row.entered()`); the rest are recorded together or not at all, by the one service that
  records such a thing when it is entered alone.
- Each row has a key of its own, made from the round's (`key(token, row)`): a round sent twice, after an answer that was
  lost, is recorded once (core.already).
- What the service says of a row stands on that row, with everything that was typed (`on_rows`)."""
from django.contrib import messages
from django.core.exceptions import ValidationError

from django.shortcuts import redirect

from core import already, asking
from core.already import AlreadyRecorded
from core.crud import done

from .forms.rounds import PlacesForm

# After a round of at most so many units each says what it holds now, as after one record; the page a longer one goes back to
# says it of them all.
STATES_SAID = 3


def at_own_site(request):
    """The address of the round at the person's own site (core.asking.own_site), for a round opened without saying where; None
    once its address says, or when no site is theirs: the page then asks."""
    if request.method != 'GET' or 'site' in request.GET:
        return None
    mine, _said = asking.own_site(PlacesForm, request.user)
    if not mine:
        return None
    asked = request.GET.copy()
    asked.update(mine)
    return redirect(f'{request.path}?{asked.urlencode()}')


def typed_off(data, prefixes, names, here):
    """{what names a row (the groups of `prefixes`, the pattern of a row's prefix): what was typed on it} of the rows that were
    sent with something typed and are not among `here` any more: what the row is about moved or was closed while the round was
    walked. `names`: the row's figure, whose 0 is no entry, then its texts."""
    typed = {}
    for field in data:
        prefix, _dash, name = field.rpartition('-')
        row = prefixes.fullmatch(prefix) if name == names[0] else None
        if row is None or row.groups() in here:
            continue
        figure, *texts = (data.get(f'{prefix}-{each}', '').strip() for each in names)
        if figure not in ('', '0') or any(texts):
            typed[row.groups()] = (figure or next(filter(None, texts)))[:40]
    return typed


def save(request, header, rows, *, record, key, refused, back, shown_at):
    """Records a round that was sent, and answers it; None when nothing was recorded: the page is then drawn again, its forms
    saying why. `record(rows entered)` calls the service and returns what the flash says; `key(token, row)`: the key of a
    row's own record; `refused(error, header, rows entered)` puts the service's reasons on the forms; `shown_at`: the void of
    such a record, for a round sent twice."""
    if not header.is_valid() & all([row.is_valid() for row in rows]):
        return None
    entered = [row for row in rows if row.entered()]
    token = header.cleaned_data['token']
    try:
        # each record's key keeps its own row, and every one the header (review D6-5)
        with already.sending(header, parts={key(token, row): row for row in rows if row.entered()}, round_key=token):
            said = record(entered)
    except AlreadyRecorded as recorded:
        return already.answer(request, recorded, header, rows, back=back, shown_at=shown_at,
                              keys=[key(token, row) for row in rows])
    except ValidationError as error:
        refused(error, header, entered)
        return None
    messages.success(request, said)
    return done(request, back)


def on_rows(error, header, entered):
    """What the service says on the rows it is about (farm.stock.services.RowsRefused), the rest on the header."""
    rows = getattr(error, 'rows', None)
    if rows is None:
        header.add_service_error(error)
        return
    for index, refusal in rows.items():
        entered[index].add_service_error(refusal)
