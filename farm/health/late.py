"""A treatment entered long after it was given. Every other daily record is dated at most the correction window back
(farm/stock/dates.py), because a later one would change figures already read; a medicine is no figure: in cold water a course of two
months ago still holds its fish, and one that cannot be written leaves them free (the vet's finding 4 of 02.01.2027). So a treatment is
always recorded, whatever its first day: the dialog asks, the log entry is critical, and the list says that it was recorded late.

THE one place that says when it was recorded against its first day, and from which day the window counts for what corrects it: the
day it was recorded, so a slip in a course entered late can be voided or its last day put right for as long as in any other."""
from dataclasses import dataclass

from django.utils.translation import ngettext

from core.platform import correction_window_days
from farm.stock.dates import day_of, local_today, shown_date


def recorded_day(treatment):
    """The day a treatment was recorded, on the clock of its units' site."""
    return max((day_of(treatment.created_at, unit) for unit in treatment.units.all()), default=day_of(treatment.created_at, None))


def days_late(treatment):
    """How many days after its first day a treatment was recorded, when those are more than the correction window; else 0. What fish
    were given before they came is asked when they come: never late."""
    if treatment.before_batch_id is not None:
        return 0
    days = (recorded_day(treatment) - treatment.start_date).days
    return days if days > correction_window_days() else 0


def counted_from(treatment):
    """The day the correction window of a treatment's own corrections (its void, its last day) counts from."""
    return max(treatment.start_date, recorded_day(treatment))


@dataclass(frozen=True)
class RecordedLate:
    """What the dialog asks of a first day before the window."""
    day: object
    days: int
    window: int

    warning = ''                             # not a handling warning: nothing is stored but the log entry
    critical = True

    def key(self):
        return f'late:{self.day}'

    def message(self):
        return ngettext(
            'The first day, %(date)s, is %(count)s day back, longer than other records may be dated back (%(window)s). A '
            'treatment is always recorded, because its withdrawal may still hold the fish: check the day, the units and the last '
            'day. It is marked as recorded late.',
            'The first day, %(date)s, is %(count)s days back, longer than other records may be dated back (%(window)s). A '
            'treatment is always recorded, because its withdrawal may still hold the fish: check the day, the units and the last '
            'day. It is marked as recorded late.', self.days) % {
            'date': shown_date(self.day), 'count': self.days, 'window': self.window}


def asked(units, first):
    """[RecordedLate] of a course in `units` from `first`, or nothing when it is inside the window."""
    if first is None or not units:
        return []
    days, window = max((local_today(unit) - first).days for unit in units), correction_window_days()
    return [RecordedLate(first, days, window)] if days > window else []
