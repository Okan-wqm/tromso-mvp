"""What a unit was in over time, and what a system was nested in, as a part of its read page (Resource.read_parts): the kept
periods (farm/loops.py), the newest first, on the site's clock. Every past figure of the water is read by them, so who
reads the unit sees by what. A system hidden from the person (a trial books it) is said as the unit's own form says it."""
from django.utils.translation import gettext, gettext_lazy as _

from core import readable
from core.dates import moment_name

from .. import loops
from ..models import System, Tank
from ..models.site import zone_of

# {model: (the part's title, the column of what it was in, the word for none, what the part says)}
WORDS = {
    Tank: (_('Systems over time'), _('System'), _('Not in a system'),
           _('The water of a day gone by is read from the system the unit was in that day. A move made before the moves '
             'were kept here is not in the list.')),
    System: (_('Parent systems over time'), _('Parent system'), _('No parent (top-level system)'),
             _('The rations of a day gone by read the temperature through the system it was nested in that day. A change '
               'made before the changes were kept here is not in the list.')),
}


def part(record, site):
    title, column, none, said = WORDS[type(record)]
    stays, zone = loops.stays_of(type(record), [record.pk])[record.pk], zone_of(site)
    shown = System.all_objects.in_bulk({stay.within for stay in stays if stay.within is not None})

    def moment(at, otherwise):
        return moment_name(at.astimezone(zone)) if at is not None else otherwise

    def within(stay):
        if stay.within is None:
            return none
        system = shown.get(stay.within)
        if system is None:
            return gettext('In a system not shown to you')
        return gettext('%(name)s (deleted)') % {'name': system} if system.is_deleted else str(system)

    rows = [[readable.value(moment(stay.since, gettext('From the start'))),
             readable.value(moment(stay.until, gettext('Now'))), readable.value(within(stay))] for stay in reversed(stays)]
    return readable.part('stays', title, [
        {'table': readable.table([(_('From'), False), (_('Until'), False), (column, False)], rows)}, {'text': str(said)}])
