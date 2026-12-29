"""manage.py loop_changes: the moves to another system, and the changes of a system's parent, that the activity log holds from
before the application kept them (migration farm.0081), for fish on the farm now. Reads only.

The migration gave every unit and every system one stay, in what it was in that day, since always; it guessed nothing from
the log. Where fish on the farm now lived in a unit before such a move, the days before it are still read from the loop of
after it. The farm puts one right on the unit's page (Edit, System): first the system it was in before, with "It was
entered wrongly", then the one it is in, with "Moved on" and the moment. Each asks about the withdrawals it changes."""
from datetime import UTC, datetime, time, timedelta

from django.core.management.base import BaseCommand

from core import sealing
from core.dates import moment_name
from core.models import AuditLog
from farm import loops
from farm.models import System, Tank
from farm.stock import read

# whose link, and the label the activity log keeps its change under (the model's own words, in English)
LINKS = ((Tank, 'System'), (System, 'Parent system'))


def changes(since):
    """[(record, moment, old, new)] the log has of each link, for the records of `since` ({id: the first moment that
    counts}), left out where a move is already kept at or before it (it was put right, or made since)."""
    found = []
    for model, label in LINKS:
        records = {str(record.pk): record for record in model.all_objects.filter(pk__in=since[model])}
        kept = loops.stays_of(model, since[model])
        for entry in AuditLog.objects.filter(entity_id__in=records, action=AuditLog.Action.UPDATE,
                                             changes__has_key=label).order_by('created_at'):
            record = records[entry.entity_id]
            first = min((stay.since for stay in kept[record.pk] if stay.since is not None), default=None)
            if entry.created_at >= since[model][record.pk] and (first is None or entry.created_at < first):
                found.append((record, entry.created_at, *entry.changes[label]))
    return found


def lived_since():
    """{Tank: {unit id: the first moment fish on the farm now lived in it}, System: the same of every system}."""
    spans = read.spans()
    here = {batch_id for (_unit, batch_id), (_first, last) in spans.items() if last is None}
    units = {}
    for (unit_id, batch_id), (first, _last) in spans.items():
        if batch_id in here:
            begin = datetime.combine(first, time.min, tzinfo=UTC) - timedelta(days=1)      # whatever the site's clock
            units[unit_id] = min(begin, units.get(unit_id, begin))
    oldest = min(units.values(), default=None)
    return {Tank: units, System: {} if oldest is None else dict.fromkeys(
        System.all_objects.values_list('pk', flat=True), oldest)}


class Command(BaseCommand):
    help = ('Lists the changes of a unit’s system and of a system’s parent that the activity log has from before the '
            'application kept them, for fish on the farm now: the days before each are read from the loop of after it '
            'until it is put right on the unit’s or the system’s page. Reads only.')

    def handle(self, *args, **options):
        with sealing.system('the loop changes the log has, for every unit'):
            found = changes(lived_since())
        for record, moment, old, new in found:
            self.stdout.write(f'{record._meta.verbose_name} {record.code}, {moment_name(moment)}: '
                              f'{old or "in none"} -> {new or "in none"}')
        self.stdout.write(f'{len(found)} change(s) from before the moves were kept, for fish on the farm now.')
