"""What the regulation asks of a mortality nobody can explain, on the event itself (dyrehelseforskriften § 7 second paragraph;
LAW-13): a vet or a fish-health biologist assesses the whole site as soon as practically possible; when it goes on, again
within 14 days unless the cause is clear; and when it is still unclear after that second assessment, Mattilsynet is told as
soon as practically possible, which can be day 3. The event keeps the two days (`assessed_on`, `reassessed_on`); a diagnosis,
or closing the event with its outcome, says the cause is clear.

The 14 days are counted from the event's day: the law names no other start, and the first day is the earliest one. Read by the
health event list, a unit's Health lines, and the due list of the regulatory reports (reports/due.py), which owes the notice."""
from datetime import timedelta

from django.utils.translation import gettext as _

from farm.models.health import EventKind
from farm.stock.dates import shown_date

REASSESS_DAYS = 14


def unexplained(event):
    """Whether the event's cause is still being looked for: a rise in mortality, or any event a second assessment left without
    an answer, that has no diagnosis and is neither closed nor voided."""
    return (not event.diagnosis and event.closed_on is None and not event.is_deleted
            and (event.kind == EventKind.MORTALITY or event.reassessed_on is not None))


def reassess_by(event):
    """The last day of the second assessment."""
    return event.date + timedelta(days=REASSESS_DAYS)


def owed_from(event):
    """The day the notice of an event still unexplained is owed from: the second assessment's, else its last day."""
    return event.reassessed_on or reassess_by(event)


def asked(event):
    """What is still asked of an event with no cause yet, or ''."""
    if not unexplained(event):
        return ''
    if event.reassessed_on:
        return _('Assessed again on %(day)s and the cause is still unclear: notify Mattilsynet at once.') % {
            'day': shown_date(event.reassessed_on)}
    if event.assessed_on:
        return _('Assessed on %(day)s. Still unclear? A second assessment is due by %(by)s.') % {
            'day': shown_date(event.assessed_on), 'by': shown_date(reassess_by(event))}
    return _('No assessment by a vet or fish-health biologist is recorded: it is asked for as soon as possible, and a second '
             'one by %(by)s.') % {'by': shown_date(reassess_by(event))}


def recorded(event):
    """The two days as facts, for an event nothing is asked of, or ''."""
    if event.reassessed_on:
        return _('Assessed on %(day)s and again on %(again)s') % {
            'day': shown_date(event.assessed_on), 'again': shown_date(event.reassessed_on)}
    return _('Assessed on %(day)s') % {'day': shown_date(event.assessed_on)} if event.assessed_on else ''
