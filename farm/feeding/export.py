"""The feeding records as a file (the owner's suggestions, D7): the feedings the list's filters choose, voided ones when they are asked
for, a row each, through the one CSV answer (core/csvfile.py: a program's file and a spreadsheet's, a formula made harmless). English
column names with the unit, the day and time of the site's own clock as they were entered, moments in UTC. What was recorded, and the
batches it fed, worked out from the stock of its day as the page does; no ration and no mark of one, which are judged on read by
protocols that change. All of it as the database stood at one moment (core.atomic.snapshot), the days at most FILE_DAYS: the batches are
found by one walk over every feeding in the file. A feeding the person may not see is in neither the page nor the file."""
from datetime import UTC, timedelta
from itertools import chain

from django.db.models import Max, Min

from core import csvfile
from core.atomic import snapshot

from . import read

FILES = ('csv', 'excel')
FILE_DAYS = 366      # the days one file holds at most, its last ones: what the walk is asked at once; the page says which
FIRST_AND_LAST = {'first': Min('date'), 'last': Max('date')}
COLUMNS = ('feeding', 'date', 'time', 'site', 'unit', 'batches', 'fed_to', 'feed', 'feed_code', 'pellet_mm', 'given_kg', 'meals', 'feeder',
           'notes', 'accepted', 'recorded_by', 'recorded_at_utc', 'voided_by', 'voided_at_utc', 'void_reason', 'replaces')


def days(first, last):
    """(first, last, whether earlier feedings are left out) of the file of feedings chosen from `first` to `last`; None of none."""
    if last is None:
        return None
    start = last - timedelta(days=FILE_DAYS - 1)
    return max(first, start), last, first < start


def answer(records, excel=False):
    """The file of `records` (a queryset, in its order), named by its first and last day."""
    with snapshot():
        span = days(**records.aggregate(**FIRST_AND_LAST))
        if span is None:
            return csvfile.answer([COLUMNS], 'feedings', excel)
        records = records.filter(date__gte=span[0], date__lte=span[1])
        fed = read.batches_fed(records.select_related(None).only('unit', 'date', 'amount_kg', 'target'))
        return csvfile.answer(chain([COLUMNS], (_row(record, fed.get(record.pk, ())) for record in records.iterator(chunk_size=500))),
                              f'feedings-{span[0].isoformat()}-{span[1].isoformat()}', excel)


def _utc(value):
    return value.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%SZ') if value else ''


def _name(user):
    return csvfile.Name(user.get_username() if user else 'system')


def _row(record, batches):
    names, unit, feed = csvfile.Name, record.unit, record.feed
    site = unit.production_department.site
    return (str(record.pk), record.date.isoformat(), record.time.strftime('%H:%M') if record.time else '', names(site.name if site else ''),
            names(unit.code), names(' + '.join(batch.code for batch in batches)), record.target, names(feed.name), names(feed.code),
            '' if feed.pellet_size_mm is None else feed.pellet_size_mm, record.amount_kg, '' if record.meals is None else record.meals,
            names(record.feeder.name if record.feeder else ''), names(record.notes), ' '.join(name for name in ('high_rate_ack', 'water_ack') if getattr(record, name)),
            _name(record.created_by), _utc(record.created_at),
            *((_name(record.deleted_by), _utc(record.deleted_at)) if record.is_deleted else ('', '')), names(record.void_reason),
            str(record.replaces_id or ''))
