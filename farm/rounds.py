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

from core import already
from core.already import AlreadyRecorded
from core.crud import done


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
