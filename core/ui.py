"""The console's look (docs/design/system/README.md, "The new look"): the classic look, or the new one of the the design project
console of 2026-11-23 (the Industry design system: square hairline plates with registration marks, Barlow headings, the
status strip in the top bar). The new look is previewed, page by page, behind `?ui=next`; the classic look stays the
default until the owner switches (frontend redesign, slice S8).

`?ui=next` turns it on and a cookie keeps it, so every page the person opens next is in the new frame; `?ui=classic`
turns it off. One question answers it everywhere: `is_next(request)`, for the shell (templates/app_base.html, data-ui on
<html>) and for an island that has a next form (`{% island %}`, core/templatetags/assets.py)."""
from django.core.exceptions import ImproperlyConfigured
from django.utils import timezone
from django.utils.functional import SimpleLazyObject
from django.utils.translation import gettext as _, ngettext
from django.urls import reverse

from core import navigation

COOKIE = 'ui'
PARAM = 'ui'
NEXT = 'next'
CLASSIC = 'classic'
YEAR = 365 * 24 * 3600


def asked(request):
    """What the address asks for (`?ui=next` or `?ui=classic`), or None."""
    value = request.GET.get(PARAM)
    return value if value in (NEXT, CLASSIC) else None


def is_next(request):
    """Whether this request is drawn in the new look: the address's ?ui= first, then the cookie."""
    wanted = asked(request)
    if wanted is not None:
        return wanted == NEXT
    return request.COOKIES.get(COOKIE) == NEXT


def page_query(request):
    """What the address asks of its page: its query without the look's own `ui`, which is the frame's. A GET form is filled
    in only when this holds something: bound by `?ui=next` alone, the calculator answered a change of look with four refusals
    of a form nobody had filled in."""
    query = request.GET.copy()
    query.pop(PARAM, None)
    return query


def switch_url(request, look, query=None):
    """The address of this page in `look` (NEXT or CLASSIC): the same path with the same query, its `ui` replaced by `look`
    and put last (`/operations/monitoring/?mode=big` gives `?mode=big&ui=next`), so a switch of look keeps the page as it
    was (its filters, its view), and the middleware keeps the look in its cookie. Read from the request's full path, so it
    serves any request a page is drawn for; a path that would leave the site (`//host/…`) is kept on it. `query`: the
    page's own query when its address also carries what only transports it (the monitoring page's `full=1`): a page
    whose view knows its canonical state gives it (the template's `look_query`, `{% look_switch %}`), so the shell and
    the full page lead to one address."""
    from urllib.parse import parse_qsl, urlencode, urlsplit
    full = urlsplit(request.get_full_path())
    query = full.query if query is None else query
    pairs = [(key, value) for key, value in parse_qsl(query, keep_blank_values=True) if key != PARAM]
    return '/' + full.path.lstrip('/\\') + '?' + urlencode([*pairs, (PARAM, look)])


class LookMiddleware:
    """Keeps the look an address asked for: `?ui=next` sets the cookie, `?ui=classic` removes it."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        wanted = asked(request)
        if wanted == NEXT:
            response.set_cookie(COOKIE, NEXT, max_age=YEAR, samesite='Lax', secure=request.is_secure())
        elif wanted == CLASSIC and COOKIE in request.COOKIES:
            response.delete_cookie(COOKIE, samesite='Lax')
        return response


TODAY = ('hr:today', 'hr:production_today')     # who is at work, in the office's menu and in Production's
# Who is told that no alarm is sent to anyone: who reads the alarms or a page whose values raise them. That the alarms are not
# checked at all is told to everyone who is signed in: whoever reads it can tell somebody.
WARNED = ('alarms.view_alarm', 'farm.view_watermeasurement', 'farm.view_stockoperation', 'sensors.view_reading')


def strip(user, now=None, attention=None):
    """The line of state at the top of every page, on a phone too: whether the alarms are checked and sent (`watch_item`), what
    needs a look (`alarms_item`), the people on site and the company's clock, each only for a person who may see it, from the
    same readers as their pages. [{key, text, url, status}]. The page draws it with what was read of the units in the last
    seconds (alarms.read.attention_kept), else as being read (the reader looks at every unit's water, so the page never
    waits for it); the whole line is then polled (`strip_view`, frontend/poll.ts), so the clock and the muster count never
    stand still beside a live alarm count."""
    from core.dates import company_zone

    now = now or timezone.now()
    items = [found] if (found := watch_item(user)) else []
    if user.has_perm('alarms.view_alarm'):
        items.append(alarms_item(attention, user) if attention is not None else
                     {'key': 'alarms', 'url': reverse('alarms:alarm_list'), 'text': _('Reading the alarms…'), 'status': ''})
    if user.has_perm('hr.view_attendancerecord'):
        from hr import read as hr_read
        from hr.models import SchedulingSettings
        on_site = hr_read.muster(now, SchedulingSettings.get().forgotten_after_hours)[0]
        items.append({'key': 'on_site', 'url': url_open(user, *TODAY), 'status': '',
                      'text': ngettext('%(count)d on site', '%(count)d on site', on_site) % {'count': on_site}})
    here = timezone.localtime(now, company_zone())
    items.append({'key': 'clock', 'url': '', 'status': '', 'text': f'{here:%d.%m.%Y, %H:%M} · {here.tzinfo.key}',
                  'day': f'{here:%d.%m.%Y}', 'time': f'{here:%H:%M}', 'zone': here.tzinfo.key})
    return items


def watch_item(user):
    """Whether the alarms are checked and sent, in a few words (alarms.watch.Watch.short, the one writer of them), or None while
    they are: critical when they are not, a warning while no way of sending is connected. It leads to where the whole of it
    stands: the Alarms page, or for a person who may not open it the page that says only this (alarms.views.alarm_state)."""
    from alarms import watch
    from alarms.models import Channel
    from alarms.transports import connected_channels

    text, status = watch.kept().short, 'critical'
    if not text and Channel.PUSH not in connected_channels() and any(user.has_perm(perm) for perm in WARNED):
        text, status = _('Alarms are not sent to anyone'), 'warning'
    if not text:
        return None
    return {'key': 'watch', 'text': text, 'status': status,
            'url': reverse('alarms:alarm_list' if user.has_perm('alarms.view_alarm') else 'alarms:alarm_state')}


ALARMS, UNITS = 'alarms', 'units'
MONITORING = 'monitoring:monitor'


def attention_words(attention):
    """An Attention (alarms.read) in words: [(ALARMS or UNITS, text)], every count that needs a look, worst first, none
    hidden behind another ("1 open alarm", "3 units critical", "2 units with no recent data"), in the cards' own words
    for their rungs. ALARMS: the open alarms, listed on the Alarms page; UNITS: the stocked units on a rung of the
    cards' ladder, listed on Operations › Monitoring screen. [] when nothing needs a look (`Attention.quiet`): only then may
    "No open alarms" be said. The one wording of an Attention: the strip's (`alarms_item`), the Alarms page's note and
    the company overview's."""
    counts = (
        (ALARMS, attention.alarms, lambda n: ngettext('%(count)d open alarm', '%(count)d open alarms', n)),
        (UNITS, attention.critical, lambda n: ngettext('%(count)d unit critical', '%(count)d units critical', n)),
        (UNITS, attention.unreadable,
         lambda n: ngettext('%(count)d unit cannot be read', '%(count)d units cannot be read', n)),
        (UNITS, attention.warning, lambda n: ngettext('%(count)d unit with a warning', '%(count)d units with a warning', n)),
        (UNITS, attention.blind,
         lambda n: ngettext('%(count)d unit with no recent data', '%(count)d units with no recent data', n)),
        (UNITS, attention.unjudged,
         lambda n: ngettext('%(count)d unit with values not judged', '%(count)d units with values not judged', n)))
    return [(what, words(count) % {'count': count}) for what, count, words in counts if count]


def attention_said(attention, alarms=True):
    """`attention_words` as text only, without the open alarms when `alarms` is False: the company overview's units line
    (config/company_props.py, whose figure is the alarms' count)."""
    return [text for what, text in attention_words(attention) if alarms or what != ALARMS]


def may_open(user, url_name):
    """Whether the person may open the page of this menu entry (its permission and its `show_when`); False when the menu
    in use has no such entry."""
    try:
        return navigation.page(url_name).entry.shown_to(user)
    except ImproperlyConfigured:
        return False


def url_open(user, *url_names):
    """The address of the first of these menu pages the person may open (`may_open`), or '' for none: a link is drawn only
    to a page that answers (COR-7). A page served twice names both: HR's own for the office, then Production's for a
    person whose HR is all there ('hr:today', 'hr:production_today')."""
    return next((reverse(url_name) for url_name in url_names if may_open(user, url_name)), '')


def _pieces(attention):
    """[(ALARMS or UNITS, words, the same for a phone or '')]: an Attention on one line, the worst first. The open alarms and the
    critical units always have their count; what else needs a look has its own words when it is one thing and is one count
    when it is more ("9 more units need a look"). Every count in full is the item's `text` and stands on the page it
    leads to."""
    words = attention_words(attention)
    short = {(ALARMS, attention.alarms): ngettext('%(count)d alarm', '%(count)d alarms', attention.alarms) % {'count': attention.alarms},
             (UNITS, attention.critical): ngettext('%(count)d critical', '%(count)d critical', attention.critical) % {'count': attention.critical}}
    first = [key for key in short if key[1]]
    said = [(what, text, short[what, count]) for (what, count), (_what, text) in zip(first, words)]
    rest = words[len(first):]
    if len(rest) > 1:
        count = attention.unreadable + attention.warning + attention.blind + attention.unjudged
        rest = [(UNITS, (_('%(count)d more units need a look') if attention.critical else _('%(count)d units need a look')) % {'count': count})]
    return said + [(what, text, '') for what, text in rest]


def alarms_item(attention, user=None):
    """The strip's alarms item from alarms.read.attention (`_pieces`), leading to where what it counts is listed: the open
    alarms to the Alarms page, the units to Operations › Monitoring screen (which shows every stocked unit by default, the ones that
    need a look in its band first; it has no filter by state). Both present: `parts`, one link each ("1 open alarm" · "1 unit
    critical"), so a red strip never leads to an empty page. The units' words are plain text for a person who may not open
    Monitoring (and with no `user`). "No open alarms" only when nothing needs a look (`Attention.quiet`). `text`: every count
    in the words of `attention_words`, what a pointer resting on it and a screen reader are told."""
    urls = {ALARMS: reverse('alarms:alarm_list'), UNITS: url_open(user, MONITORING) if user is not None else ''}
    parts = []
    for what, text, short in _pieces(attention):
        if not parts or parts[-1]['what'] != what:
            parts.append({'what': what, 'url': urls[what], 'pieces': []})
        parts[-1]['pieces'].append({'text': text, 'short': short})
    if not parts:
        return {'key': 'alarms', 'url': urls[ALARMS], 'text': _('No open alarms'), 'status': attention.status}
    return {'key': 'alarms', 'text': ' · '.join(attention_said(attention)), 'status': attention.status, 'parts': parts,
            'url': parts[0]['url'] if len(parts) == 1 else ''}


def strip_view(request):
    """The strip again (polled by the new look's top bar every 30 s): its items, the alarms read now."""
    from django.shortcuts import render

    from alarms import read as alarms_read
    found = alarms_read.attention() if request.user.has_perm('alarms.view_alarm') else None
    return render(request, 'core/_strip.html', {'items': strip(request.user, attention=found)})


def context(request):
    """UI_NEXT for <html data-ui>, and the line of state at the page's top, read only when a page draws it (context processor):
    its `items`, whether the alarms are among them already (`read`) or still asked for, and the clock's `zone`."""
    next_look = is_next(request)
    user = getattr(request, 'user', None)
    signed_in = user is not None and user.is_authenticated

    def drawn():
        from alarms import read as alarms_read
        kept = alarms_read.attention_kept() if user.has_perm('alarms.view_alarm') else None
        items = strip(user, attention=kept)
        return {'items': items, 'read': kept is not None, 'zone': items[-1]['zone']}
    return {'UI_NEXT': next_look, 'ui_strip': SimpleLazyObject(drawn) if next_look and signed_in else None}
