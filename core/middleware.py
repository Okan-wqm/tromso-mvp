from urllib.parse import urlsplit

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.models import AnonymousUser
from django.contrib.auth.middleware import LoginRequiredMiddleware
from django.core.exceptions import PermissionDenied
from django.db import DataError, OperationalError
from django.http import HttpResponseRedirect
from django.urls import Resolver404, resolve, reverse
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext
from django.views.defaults import bad_request

from . import navigation, platform, signin

# The session's own clocks (7-G9, REVIEW-1 M2), in seconds since the epoch (a session is JSON): when its person signed
# in; when it was last renewed by use, a wall's polls included (Django's expiry: the wall stays up); and when by use
# that was not the wall's (a page, a form sent): what any other page counts the idle time from.
SIGNED_IN, USED, WORKED = 'session_signed_in', 'session_used', 'session_worked'
POLL = 'X-Poll'                 # the header frontend/poll.ts sends with a poll: no use of the session
# A form sent after its session ended (REVIEW-1 M6): the sign-in page and the first page after it say it was not saved.
# A mark in the session (the moment it was made, whose form it was, and the page it was sent from), never in an address
# (REVIEW-2 L2), dropped after UNSAVED_MINUTES.
UNSAVED = 'unsaved'
UNSAVED_MINUTES = 30
# Who signed in last on this browser, as a cookie that outlives the session (a keyed hash of their id, never the id):
# whose form a form sent after the session ended was, so only they are told it was not saved (REVIEW-2 L2, NIT A).
SIGNED_IN_AS = 'signed_in_as'


STAY = 'X-Stay'                 # the header of a form the page sends itself and stays for (StayMiddleware)


def stays(request):
    return request.headers.get(STAY) == '1'


def signed_in_as(user):
    """The browser's mark of `user` (SIGNED_IN_AS): a keyed hash of their id."""
    return salted_hmac('core.middleware.signed_in_as', str(user.pk), algorithm='sha256').hexdigest()


def sent_from(request):
    """The page a request came from, by its Referer: its address within this site; None for another site's, for none, and
    for the request's own address."""
    referer = request.headers.get('Referer', '')
    if not url_has_allowed_host_and_scheme(referer, {request.get_host()}, require_https=request.is_secure()):
        return None
    page = urlsplit(referer)
    if page.path == request.path or not page.path.startswith('/'):
        return None
    return '/' + page.path.lstrip('/\\') + (f'?{page.query}' if page.query else '')


def renew_seconds():
    """How often use renews a session at most (a session write: a changed session is saved with a new expiry): never on
    every request, SESSION_RENEW_SECONDS, and at most every half of the idle time, so a short one is renewed before it
    ends (REVIEW-1 L7)."""
    return min(settings.SESSION_RENEW_SECONDS, settings.SESSION_IDLE_MINUTES * 60 // 2)


def signed_in(sender, request, user, **kwargs):
    """A sign-in (django.contrib.auth.signals.user_logged_in): the session's maximum counts from now, and it is in use;
    the browser is told who signed in (SIGNED_IN_AS, set on the answer by SignInRequiredMiddleware)."""
    request.session[SIGNED_IN] = request.session[USED] = request.session[WORKED] = timezone.now().timestamp()
    request.signed_in_as = signed_in_as(user)


def polls_are_use(predicate):
    """Marks a view whose polls are use of the session when `predicate(request)` holds: a monitoring wall's (the owner,
    2026-11-04: a wall must not sign itself out; it stays up until SESSION_MAX_DAYS). They keep the wall up, never the
    person: any other page counts the idle time from the last use that was not the wall's (REVIEW-1 M2)."""
    def mark(view):
        view.polls_are_use = predicate
        return view
    return mark


class StayMiddleware:
    """A form a page sends itself (frontend/save.ts, the header X-Stay: every Save of both looks) is told where to go next
    instead of being sent there: a redirect becomes an empty answer with the address in X-Go-To. The page stays, with what
    was typed, until that answer has come; a form the browser sends leaves it at once, and on a network that breaks off
    the browser's own error page stood in its place (FIELD, point 1). The page it goes to is asked for once, by the
    browser, so it still says the message the save left. Outside the session's middleware: cookies are kept."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if stays(request) and response.status_code in (301, 302, 303) and response.has_header('Location'):
            response.headers['X-Go-To'] = response.headers['Location']
            del response.headers['Location']
            response.status_code = 204
        return response


class NulMiddleware:
    """A NUL character, which PostgreSQL's text cannot hold, never fails a page (COR-8, FAC-10, HR-23, COM-11). In an
    address (`?q=%00`) it means nothing, so it is dropped before anything reads the address (the rule of core.query: a
    malformed value never fails); a cookie that holds one is no cookie of this site, so it is taken as not given. What is
    posted is not touched: a form refuses it on the field, and a text a view reads by itself that still reached the
    database is answered as a bad request, nothing saved, never a server error."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        address = request.META.get('QUERY_STRING', '')
        while '%00' in address:                                 # again: %0%000 is %00 after one pass
            address = address.replace('%00', '')
        request.META['QUERY_STRING'] = address
        for name in [name for name, value in request.COOKIES.items() if '\0' in value]:
            del request.COOKIES[name]
        return self.get_response(request)

    def process_exception(self, request, exception):
        if isinstance(exception, (DataError, ValueError)) and 'NUL (0x00)' in str(exception):
            return bad_request(request, exception)
        return None


class SessionTimeMiddleware:
    """How long a session lasts (7-G9, 0-G8; README › Security in the pages, How long a session lasts): it ends
    SESSION_IDLE_MINUTES after its last use (Django's own expiry, SESSION_COOKIE_AGE from the session's last save) and,
    whatever the use, SESSION_MAX_DAYS after its sign-in (signed out here, so the sign-in page follows with the address
    asked for). Use renews it: a page, a form sent, a person's own click on a polled part; a poll (X-Poll) is no use, so
    a page left open idles out, except a view's whose polls are use (`polls_are_use`: a wall). A wall's requests keep the
    wall up and nothing else: any request that is not the wall's own is signed out when the session's last use that was
    not the wall's is SESSION_IDLE_MINUTES old (REVIEW-1 M2: the lead pressed Wall on a shared PC and walked away; whoever
    pressed Leave the wall worked as the lead), a timed poll of another part answered as signed out without ending it. The renewal is a session write at most every `renew_seconds()` (a changed
    session is saved with a new expiry), never one per request (SESSION_SAVE_EVERY_REQUEST stays off). A session from
    before these rules (no sign-in time) is ended: everyone signs in once after the deploy (REVIEW-1 L7; a fresh 14 days
    from its next request let one live 28). After AuthenticationMiddleware, before anything reads the person
    (core.sealing) or asks for a signed-in one."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, 'user', None)
        if user is not None and user.is_authenticated:
            self.keep(request)
        return self.get_response(request)

    def keep(self, request):
        session, now = request.session, timezone.now().timestamp()
        started = session.get(SIGNED_IN)
        if started is None or now - started > settings.SESSION_MAX_DAYS * 24 * 60 * 60:
            request.session_ran_out = True
            logout(request)
            return
        wall = self.polls_are_use(request)
        if not wall and now - session.get(WORKED, started) > settings.SESSION_IDLE_MINUTES * 60:
            if request.headers.get(POLL):
                # A timed poll of another part (a rail badge the wall's page hides, polled while hidden; a desk page in
                # another tab) is answered as signed out, the session kept: the wall beside it stays up, and the poll
                # does nothing as the person. Any other request ends the session.
                request.user = AnonymousUser()
                return
            request.session_ran_out = True
            logout(request)
            return
        if request.headers.get(POLL) and not wall:
            return
        every = renew_seconds()
        if not wall and not request.headers.get(POLL) and now - session.get(WORKED, 0) >= every:
            session[WORKED] = now
        if now - session.get(USED, 0) >= every:
            session[USED] = now

    @staticmethod
    def polls_are_use(request):
        """Whether the request is a wall's own: a view marked `polls_are_use` whose predicate holds, read only (a form
        sent never counts as the wall's)."""
        if request.method not in ('GET', 'HEAD'):
            return False
        try:
            view = resolve(request.path_info).func
        except Resolver404:
            return False
        predicate = getattr(view, 'polls_are_use', None)
        return bool(predicate and predicate(request))


class _Said:
    """The notice of a page after the sign-in: true once, taken from the session when the page first asks whether to say
    it (templates/app_base.html), so only a page that says it takes it; a page or a fragment that never asks leaves it
    for the next."""

    def __init__(self, session):
        self.session, self.said = session, None

    def __bool__(self):
        if self.said is None:
            self.said = self.session.pop(UNSAVED, None) is not None
        return self.said


def _mark(session):
    """(the moment, whose form, the page it was sent from or None) of the session's mark, or None (none, or one of
    another shape: dropped). A mark a server before COR-1 made has no page."""
    marked = session.get(UNSAVED)
    if isinstance(marked, list) and len(marked) in (2, 3):
        return [*marked, None][:3]
    if marked is not None:
        del session[UNSAVED]
    return None


class SignInRequiredMiddleware(LoginRequiredMiddleware):
    """Every page needs a signed-in person unless its view is marked @login_not_required (Django's
    LoginRequiredMiddleware), and a form sent by someone no longer signed in says so on the way back (REVIEW-1 M6): the
    session ended with a form open (8 hours without use, the 14-day maximum in the middle of an entry), the form is sent,
    nothing is saved, and the sign-in page and the page it leads back to say "What you entered was NOT saved — enter it
    again" (templates/registration/login.html, app_base.html), as the page they come back to looks like the one they
    sent, empty or prefilled. The mark is the session's, set on the way to the sign-in page (a session from nobody
    signed in keeps it through the sign-in) and taken by the first page after the sign-in that says it: Back to that
    page, a reload, or any address typed say nothing (REVIEW-2 L2: the mark lived in the address, so after the meal was
    entered again and saved, Back said "NOT saved" again and invited a second meal). It is for the person whose form it
    was, the one last signed in on the browser (SIGNED_IN_AS): someone else signing in there is never told, and the mark
    goes (REVIEW-2 NIT A).

    A button's own address (Clock in, Acknowledge) only takes a form sent, so the way back to it was an empty page
    (405, COR-1): the person is taken to the page that held the button, which says the notice, or to the overview."""

    # Forms that save nothing the person entered: Sign out.
    SAVES_NOTHING = frozenset({'logout'})

    def process_request(self, request):
        """`request.unsaved`: whether the page says the notice. While nobody is signed in it is the mark itself (the
        sign-in page, and again after a wrong password); once someone is, the first page asked for (GET) that asks takes
        it (`_Said`): a form sent or a poll neither says nor takes it. A mark older than UNSAVED_MINUTES is dropped: on a
        shared PC it would greet whoever signs in next; so is one whose form was another person's, once someone is
        signed in."""
        request.unsaved = False
        if request.headers.get(POLL):
            return None
        marked = _mark(request.session)
        if marked is None:
            return None
        when, whose, _page = marked
        if timezone.now().timestamp() - when > UNSAVED_MINUTES * 60:
            del request.session[UNSAVED]
            return None
        if not request.user.is_authenticated:
            request.unsaved = True
        elif whose != signed_in_as(request.user):
            del request.session[UNSAVED]
        elif request.method in ('GET', 'HEAD'):
            request.unsaved = _Said(request.session)
        return None

    def handle_no_permission(self, request, view_func):
        response = super().handle_no_permission(request, view_func)
        if request.method not in ('GET', 'HEAD', 'OPTIONS') and not self.saves_nothing(request):
            request.session[UNSAVED] = [timezone.now().timestamp(), request.COOKIES.get(SIGNED_IN_AS, ''),
                                        sent_from(request)]
        return response

    def process_response(self, request, response):
        """A sign-in's answer tells the browser who signed in (SIGNED_IN_AS; `signed_in`), for as long as a session may
        last. An empty answer to a person who opened a button's address is the page to go to instead (`page_for`)."""
        if response.status_code == 405:
            page = self.page_for(request)
            if page:
                response = HttpResponseRedirect(page)
        mine = getattr(request, 'signed_in_as', None)
        if mine and request.COOKIES.get(SIGNED_IN_AS) != mine:
            response.set_cookie(SIGNED_IN_AS, mine, max_age=settings.SESSION_MAX_DAYS * 24 * 60 * 60, httponly=True,
                                secure=settings.SESSION_COOKIE_SECURE, samesite='Lax')
        signin.tell(request, response)
        return response

    @staticmethod
    def page_for(request):
        """Where a signed-in person goes from an address that only takes a form sent: back to the page their unsaved form
        was sent from, else to the overview; never to the same address again. Only when the browser opens it as a page:
        the way back of a sign-in, or an address typed or kept (the browser says so: Sec-Fetch-Dest). A poll, a dialog's
        request and a script's keep the plain refusal."""
        user = getattr(request, 'user', None)
        if request.method != 'GET' or user is None or not user.is_authenticated \
                or request.headers.get(POLL) or request.headers.get('X-Modal'):
            return None
        marked = _mark(request.session)
        if marked is None and request.headers.get('Sec-Fetch-Dest') != 'document':
            return None
        home = reverse('home')
        page = marked[2] if marked else None
        if not page or urlsplit(page).path == request.path:
            page = home
        return page if urlsplit(page).path != request.path else None

    def saves_nothing(self, request):
        if stays(request):          # the page the form stands on keeps what was entered, and says it is not saved
            return True
        try:
            return resolve(request.path_info).url_name in self.SAVES_NOTHING
        except Resolver404:
            return False


class WorkspaceMiddleware:
    """Remembers the panel (workspace) the person is working in, so that a page that belongs to
    none, such as changing the password, shows the menu of the panel they came from."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # a poll's address is a fragment's (a rail badge of another panel), never the panel the person is in: it moves
        # nothing, and writes no session (a write renews it, 7-G9: a page left open would never idle out)
        key = None if request.headers.get(POLL) else navigation.workspace_of(request.path)
        if key and request.session.get(navigation.SESSION_KEY) != key:
            request.session[navigation.SESSION_KEY] = key
        return self.get_response(request)


class PlatformSettingsMiddleware:
    """Opens the request's memo of the platform owner's settings (core.platform): the row is read once per request, not
    once per record a page lists."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        token = platform.open_memo()
        try:
            return self.get_response(request)
        finally:
            platform.close_memo(token)


class MenuAccessMiddleware:
    """One rule for the menu and the address bar: a page whose menu line is left out for the person (`Entry.show_when`,
    e.g. Team overview for someone who leads nobody) is refused at its address too, with the 403 page."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        user = getattr(request, 'user', None)
        if user is not None and user.is_authenticated and navigation.refused(user, request.path):
            raise PermissionDenied
        return None


# The SQLSTATEs of a write the database aborted for another one at the same moment: a deadlock, a serialization failure.
CROSSED = {'40P01', '40001'}


class CrossedWritesMiddleware:
    """The backstop of the lock order (core.softdelete, LOCK ORDER): a write the database aborted for another one at the
    same moment rolled back whole, so nothing was saved; the person is told to send it again and comes back to the page
    they sent it from (a button's own address, Complete or Clock in, is no page: COR-9), instead of a server error. Any
    other database error stays a fault."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_exception(self, request, exception):
        if not isinstance(exception, OperationalError) or request.method != 'POST':
            return None
        if getattr(exception.__cause__, 'sqlstate', None) not in CROSSED:
            return None
        from .crud import done
        messages.error(request, gettext('Someone else saved at the same moment: nothing was saved. Send it again.'))
        return done(request, sent_from(request) or request.get_full_path())
