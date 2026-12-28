"""Signing in: a growing wait after wrong passwords (0-G2) and the record of who signed in, was refused or signed out
(0-G4). One table for both, core.models.SignIn, and this module its one writer.

- **A wait, never a lock.** After `signin_tries` wrong passwords the next try waits `signin_wait_seconds`, twice as long
  after each wrong one, `signin_wait_max_minutes` at most (Platform settings › Sign-in). While it lasts no password is
  tried, the right one neither, and the page says how long. The right password clears the count; a try older than a day is
  not counted.
- **Nobody keeps another person out of a browser they use.** A browser somebody signed in on (or set a password on, by the
  mailed link) is remembered in a signed cookie, with the names signed in there, and has a count of its own for them:
  others' wrong passwords never hold it. Every other browser shares one count per name.
- **An unknown name is answered the same**, so the page never tells which names exist, and what was typed (now and then a
  password) is kept nowhere: the count goes by `name_key`, a few signs of a keyed hash, taken off after a day.
- A try is written as refused BEFORE the password is tried, one try of a name at a time, and becomes a sign-in when it was
  one: tries sent side by side are counted, and one that broke off counts as wrong.

`Held` is the part of every form that signs somebody in: the console's (core.forms.SignInForm) and Django's admin's
(core.admin). The record is not in the activity log, which keeps everything for good: when a person signs in is about
them and ends some day (`clear`, daily, after `signin_log_days`)."""
import secrets
from datetime import timedelta
from math import ceil

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.signals import user_logged_in, user_logged_out
from django.core import signing
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.dispatch import receiver
from django.utils.crypto import salted_hmac
from django.utils.timezone import now
from django.utils.translation import gettext as _

from . import platform
from .find import fold
from .models import SignIn

COOKIE = 'known_browser'                       # signed: [the browser's id, the name keys signed in on it, newest first]
COOKIE_AGE = 365 * 24 * 60 * 60
NAMES_KEPT = 50                                # names a browser is remembered for: a shared PC's whole crew
COUNTED = timedelta(days=1)                    # a try older than this is not counted; the wait is an hour at most
LOCK = 0x5167                                  # the first of the lock's two keys (one try of a name at a time)
Kind = SignIn.Kind


def name_key(name):
    """What a name is counted by: a few signs of a keyed hash of it, however its letters are written."""
    return salted_hmac('core.signin', fold(name), algorithm='sha256').hexdigest()[:8]


def _known(request):
    """(the browser's id, the name keys signed in on it) by its cookie; ('', []) without a good one."""
    try:
        browser, keys = signing.loads(request.COOKIES.get(COOKIE, ''), salt=COOKIE, max_age=COOKIE_AGE)
    except (signing.BadSignature, TypeError, ValueError):
        return '', []
    return browser, keys


def remember(request, name):
    """This browser is one that the person named `name` signs in on: its answer says so (`tell`)."""
    browser, keys = _known(request)
    key = name_key(name)
    request.known_browser = [browser or secrets.token_hex(8), [key, *(old for old in keys if old != key)][:NAMES_KEPT]]


def tell(request, response):
    """Puts what `remember` noted on the answer (core.middleware.SignInRequiredMiddleware)."""
    known = getattr(request, 'known_browser', None)
    if known:
        response.set_cookie(COOKIE, signing.dumps(known, salt=COOKIE), max_age=COOKIE_AGE, httponly=True,
                            secure=settings.SESSION_COOKIE_SECURE, samesite='Lax')


def _wait(key, browser):
    """(the seconds still to wait before the next try, the last wrong one or None)."""
    tries, first, longest = platform.signin_wait()
    counted = SignIn.objects.filter(name_key=key, browser=browser, at__gt=now() - COUNTED)
    success = counted.filter(kind=Kind.IN).order_by('-pk').values_list('pk', flat=True).first() or 0
    wrong = list(counted.filter(kind=Kind.REFUSED, pk__gt=success).order_by('-pk')[:200])
    if len(wrong) < tries:
        return 0, None
    wait = min(first * 2 ** min(len(wrong) - tries, 20), longest)
    return ceil((wrong[0].at + timedelta(seconds=wait) - now()).total_seconds()), wrong[0]


def begin(request, name):
    """A try to sign in as `name`: raises the ValidationError that says how long to wait, or writes the try."""
    key = name_key(name)
    browser, keys = _known(request)
    browser = browser if key in keys else ''
    person = get_user_model()._default_manager.filter(username=name).first()
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_advisory_xact_lock(%s, %s)', [LOCK, int(key, 16) - 2 ** 31])
        wait, last = _wait(key, browser)
        held = wait > 0
        if not held:
            request.sign_in = SignIn.objects.create(at=now(), user=person, kind=Kind.REFUSED, name_key=key,
                                                    browser=browser)
        elif not SignIn.objects.filter(name_key=key, browser=browser, kind=Kind.HELD, pk__gt=last.pk).exists():
            SignIn.objects.create(at=now(), user=person, kind=Kind.HELD, name_key=key, browser=browser)
    if held:
        shown = _('%(count)d s') % {'count': wait} if wait < 120 else _('%(count)d min') % {'count': ceil(wait / 60)}
        raise ValidationError(_('Too many wrong passwords for this username. The password was not tried: wait %(wait)s '
                                'and try again.') % {'wait': shown}, code='held')


class Held:
    """Goes before Django's AuthenticationForm in a sign-in form: no password is tried while a wait lasts."""

    def clean(self):
        name = self.cleaned_data.get('username')
        if name and self.cleaned_data.get('password'):
            begin(self.request, name)
        return super().clean()


@receiver(user_logged_in, dispatch_uid='core.signin.signed_in')
def signed_in(sender, request, user, **kwargs):
    """The try was right. A session made without a form (a test's, a script's) is no try and is not written."""
    tried = getattr(request, 'sign_in', None)
    if tried is not None:
        SignIn.objects.filter(pk=tried.pk).update(kind=Kind.IN, user=user)
        remember(request, user.get_username())


@receiver(user_logged_out, dispatch_uid='core.signin.signed_out')
def signed_out(sender, request, user, **kwargs):
    """Signed out by the person, or by the session's own time (core.middleware.SessionTimeMiddleware marks it)."""
    if user is not None and user.pk:
        SignIn.objects.create(at=now(), user=user,
                              kind=Kind.ENDED if getattr(request, 'session_ran_out', False) else Kind.OUT)


def clear():
    """The daily job's part (`manage.py clear_kept_sendings`): the rows older than Platform settings says go; what an
    unknown name was counted by goes once it no longer counts. Returns how many rows went."""
    SignIn.objects.filter(user=None, at__lt=now() - COUNTED).exclude(name_key='').update(name_key='', browser='')
    return SignIn.objects.filter(at__lt=now() - timedelta(days=platform.signin_log_days())).delete()[0]
