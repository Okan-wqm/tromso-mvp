"""Template helpers of the HR pages."""
from zoneinfo import ZoneInfo

from django import template
from django.utils import timezone

from core.dates import company_zone

from ..read import every_name_readers
from ..services import may_read_note, own_record

register = template.Library()


@register.simple_tag(takes_context=True)
def note_of(context, record):
    """The note of an attendance record or a plan, for whoever may read it (hr.services.may_read_note); '' for others."""
    return record.note if may_read_note(context['request'].user, record, context.get('can_change')) else ''


@register.simple_tag(takes_context=True)
def own_row(context, record):
    """Whether `record` is the viewer's own, which someone else corrects (hr.services.own_record): it has no buttons."""
    return own_record(context['request'].user, record.employee)


@register.simple_tag
def nobody_reads_every_name():
    """Whether nobody but the platform admins could read out the list for an evacuation (hr.read.every_name_readers)."""
    return not every_name_readers().exists()


@register.filter
def on_clock(value, zone):
    """A moment as the wall clock of a site shows it: `zone` is a ZoneInfo or the name of one ('' for the company's). Times of
    the HR pages are read on the site's clock, never in the browser's or the server's zone. The result is naive on purpose:
    the template engine would bring an aware time back to the current zone before `date` formats it."""
    if value is None:
        return value
    if not zone:
        zone = company_zone()
    if isinstance(zone, str):
        zone = ZoneInfo(zone)
    return timezone.make_naive(value, zone)
