"""What a page says of itself on paper alone: whose figures they are, when the page was drawn and who printed it. A paper in
a folder on a farm is read long after the page is gone, and nothing on it told how old it was. Every page of the two shells
(templates/app_base.html) and the calculator's report carry it; a dialog and a panel are printed with the page's own line."""
from django import template
from django.conf import settings
from django.utils import timezone

from core.dates import company_zone
from core.people import person_name

register = template.Library()


@register.inclusion_tag('_paper_line.html', takes_context=True)
def paper_line(context, drawn_at=None):
    """The line (frontend/paper.ts puts it at the foot of every sheet too). `drawn_at`: the page's own moment, else now: when
    the page was drawn, never when it is printed, so a page left open does not pass for a fresh one; a part that asks for
    itself again is newer than the line says, never older."""
    user = context.get('user')
    return {'company': settings.COMPANY_NAME, 'zone': company_zone().key, 'drawn_at': drawn_at or timezone.now(),
            'name': person_name(user) if user is not None and user.is_authenticated else ''}
