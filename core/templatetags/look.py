"""`{% look_switch %}`: the address of the page being drawn in the other look (core.ui.switch_url), for the user menu's way
into the new look (in the classic look) and back (in the new one): the page's own query kept, its `ui` replaced."""
from django import template

from .. import ui

register = template.Library()


@register.simple_tag(takes_context=True)
def look_switch(context):
    request = context.get('request')
    if request is None:
        return ''
    return ui.switch_url(request, ui.CLASSIC if context.get('UI_NEXT') else ui.NEXT)
