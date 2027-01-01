"""What a feeding says where the day's are listed beside an entry (a round's row, and its question at the save)."""
from django.utils import formats
from django.utils.translation import gettext as _, ngettext

from core.templatetags.dates import site_clock

from ..templatetags.feeding import feed_kg


def fed_said(record, site):
    """"12.5 kg SM-3 · 2 meals · fed 07:40 · ali 07:45": the amount, what the record says of its meals and its time, and who
    entered it when, with the date when that was another day than it was fed on."""
    at = site_clock(record.created_at, site)
    return ' · '.join(filter(None, [
        f'{feed_kg(record.amount_kg)} {record.feed.code}',
        ngettext('%(meals)s meal', '%(meals)s meals', record.meals) % {'meals': record.meals} if record.meals else '',
        _('fed %(time)s') % {'time': formats.time_format(record.time, 'TIME_FORMAT')} if record.time else '',
        f'{record.created_by.get_username() if record.created_by else _("system")} '
        f'{formats.date_format(at, "TIME_FORMAT" if at.date() == record.date else "DATETIME_FORMAT")}']))
