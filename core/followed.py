"""A list that asks for itself again while somebody has it open (Company › Alarms › Alarms, Sensors › Live sensor values), in both
looks. frontend/poll.ts is the one poller: every `SECONDS` it asks the page's part (a view of its own, which draws the
list and never the page around it) and merges the answer by key, so what is typed, open, scrolled or in focus stays
(templates/crud/_followed.html). The part is asked at the page's own address, its filters and its page included, and in
the look the page was drawn in: a person who changes the look in another tab gets no classic table inside a new page."""
from django.shortcuts import render
from django.urls import reverse

from . import ui

SECONDS = 30              # as the status strip, the rail's badges and the Today board
LOOK = 'look'             # the look the page was drawn in
COUNTED = 'counted'       # what the list has counted already (alarms.read.Listed)
CARRIED = (LOOK, COUNTED, ui.PARAM)


def follow(request, part, template, is_next, **shown):
    """How the list drawn for `request` asks for itself again (a context's `follow`): the address of its view `part`, with
    the page's own query and `shown` (the page it stands on, its filter, as drawn), the interval, and the `template`
    that both the page and the part draw."""
    query = request.GET.copy()
    for key in CARRIED:
        query.pop(key, None)
    for key, value in {**shown, LOOK: ui.NEXT if is_next else ui.CLASSIC}.items():
        query[key] = value
    return {'url': f'{reverse(part)}?{query.urlencode()}', 'seconds': SECONDS, 'template': template}


def asked(request):
    """(whether the page that asks is in the new look, what its list has counted). What only the asking carries is taken
    off the request, so the links and the forms drawn from its address are the page's."""
    query = request.GET.copy()
    look, counted = query.get(LOOK), query.get(COUNTED, '')
    for key in CARRIED:
        query.pop(key, None)
    request.GET = query
    return look == ui.NEXT, counted


def answer(request, context):
    """The part's answer: `follow`'s template and nothing around it, never kept by a cache, and the address to ask next."""
    follow = context['follow']
    response = render(request, follow['template'], {**context, 'polled': True})
    response['Cache-Control'], response['X-Poll-Next'] = 'no-store', follow['url']
    return response
