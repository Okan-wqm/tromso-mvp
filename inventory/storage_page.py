"""What Operations › Storage says over its overview (inventory/storage_next.html): each thing that is wrong with the store's book as one
notice, what it is about a line each behind it (inventory.read.overview finds them)."""
from urllib.parse import urlencode

from django.urls import reverse
from django.utils.translation import gettext as _, ngettext

from core import listprops as L
from farm.stock.dates import shown_date

from .templatetags.inventory import quantity


def overview_notices(found, feeding_url):
    """`found`: inventory.read.overview; `feeding_url`: the feeding records, '' for a person who may not open them."""
    notices = []
    if found.undelivered:
        count = len(found.undelivered)
        notices.append(L.notice('undelivered', 'warning', ngettext(
            '%(count)s feed was fed that was never delivered to the store: record its delivery.',
            '%(count)s feeds were fed that were never delivered to the store: record their deliveries.', count) % {'count': count},
            items=[(_('%(kilos)s of %(feed)s at %(site)s since %(date)s') % {
                'kilos': quantity(row.kilos), 'feed': row.feed, 'site': row.site.name, 'date': shown_date(row.since)},
                f'{feeding_url}?{urlencode({"feed": row.feed.pk})}' if feeding_url else '') for row in found.undelivered],
            detail=_('Date the delivery on or before that day. Until then the store is short of it.')))
    uncovered = [row for row in found.site_items if row.uncovered]
    if uncovered:
        notices.append(L.notice('uncovered', 'warning', ngettext(
            '%(count)s item was fed beyond what the store had: record the missing delivery.',
            '%(count)s items were fed beyond what the store had: record the missing deliveries.', len(uncovered)) % {'count': len(uncovered)},
            items=[(_('%(kilos)s of %(feed)s at %(site)s since %(date)s') % {
                'kilos': quantity(row.uncovered), 'feed': row.item, 'site': row.site.name, 'date': shown_date(row.uncovered_since)},
                f"{reverse('inventory:item', args=[row.item.pk])}?{urlencode({'site': row.site.pk})}") for row in uncovered],
            detail=_('Date the delivery on or before that day. Each leads to its day-by-day book.')))
    used = [row for row in found.site_items if row.expired_used]
    if used:
        notices.append(L.notice('expired-fed', 'warning', _('By the book, feed of an expired lot was fed.'), items=[
            _('%(kilos)s of %(feed)s at %(site)s') % {'kilos': quantity(row.expired_used), 'feed': row.item, 'site': row.site.name}
            for row in used]))
    if found.stranded:
        notices.append(L.notice('stranded', 'warning', _('By the book, a deleted location still holds stock.'), items=[
            _('%(location)s (%(site)s): %(held)s of %(item)s, lot %(lot)s') % {
                'location': row.location.code, 'site': row.site.name, 'held': quantity(row.quantity, row.item.get_unit_display()),
                'item': row.item, 'lot': row.lot} for row in found.stranded],
            detail=_('Ask the platform admin to restore it, then count, move or write off what is there.')))
    return notices
