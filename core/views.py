from datetime import datetime, time

from django.conf import settings
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_not_required, permission_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.middleware.csrf import get_token
from django.shortcuts import render
from django.urls import Resolver404, resolve
from django.utils import timezone, translation
from django.utils.formats import number_format
from django.utils.functional import cached_property
from django.utils.translation import gettext
from django.views import i18n

from .crud import is_modal
from .dates import company_zone, read_day
from . import accountmail, audit, logsaid, sealing, signin
from .find import matching
from .language import account_language, is_supported, remember_in_browser, save_account_language
from .middleware import sent_from, stays
from .models import AuditLog


class ChangePasswordView(auth_views.PasswordChangeView):
    """Django's page where a person signed in changes their password, written to the activity log in the same transaction
    (0-G3): an account taken over on an unlocked tablet left no trace of it, and Users kept the day of the old one."""

    def form_valid(self, form):
        with transaction.atomic():
            response = super().form_valid(form)
            audit.record(self.request.user, AuditLog.Action.PASSWORD, self.request.user, accountmail.PASSWORD_CHANGED,
                         entity_type=audit.entity_type_of(form.user))
        return response


class SetPasswordView(auth_views.PasswordResetConfirmView):
    """Django's page behind the link of an account e-mail (core.accountmail), shown in the language saved on the
    account the link is for: the admin chose it with the invitation, and the mail was written in it. Only a link
    that works says whose it is; one that does not follows the browser like every page before sign-in.

    The link is checked with the account e-mails' own token (accountmail.tokens: Django's, with `is_active` in it). A
    password set here is written to the activity log in the same transaction: by the person, with the address the
    link went to. A link works only while the account's address is the one it was sent to, so that address is the
    account's at this moment; should it be put right later, the log and the users row still name it."""
    token_generator = accountmail.tokens

    def form_valid(self, form):
        with transaction.atomic():
            response = super().form_valid(form)
            audit.record(self.user, AuditLog.Action.PASSWORD, self.user,
                         {accountmail.LINK_SENT_TO_LABEL: [None, self.user.email]},
                         entity_type=audit.entity_type_of(type(self.user)))
        signin.remember(self.request, self.user.get_username())     # the way in past others' wrong passwords
        language = account_language(self.user)
        if language:                       # the pages that follow, "Password saved" and the sign-in, know nobody yet
            remember_in_browser(response, language)
        return response

    def get_form(self, form_class=None):
        """The form of a link that works, in the person's saved language from here on: before the form is checked,
        so the reasons a password is refused for are in it too, and before the page is drawn."""
        language = account_language(self.user) if self.validlink else None
        if language:
            translation.activate(language)
            self.request.LANGUAGE_CODE = language
        return super().get_form(form_class)


@login_not_required
def set_language(request):
    """Django's language switch (it sets the language cookie), which also saves the choice on the
    signed-in person's account. Open to everyone: the sign-in pages have it too."""
    response = i18n.set_language(request)
    chosen = response.cookies.get(settings.LANGUAGE_COOKIE_NAME)
    if chosen and is_supported(chosen.value) and request.user.is_authenticated:
        save_account_language(request.user, chosen.value)
    return response


def _day(request, value, end=False):
    """The start (or the end) of the day typed in a filter, in the language's format or ISO (core.dates.read_day)."""
    day = read_day(value, request)
    if day is None:
        return None
    return timezone.make_aware(datetime.combine(day, time.max if end else time.min), company_zone())


class CountedPages(Paginator):
    """Pages of a list that may be millions of rows long: it asks for at most MOST and one more, so the page costs the same
    after ten years as after one. `more` says there are more; the pages then end at MOST."""
    MOST = 10_000

    @cached_property
    def found(self):
        return self.object_list.order_by()[:self.MOST + 1].count()

    @property
    def count(self):
        return min(self.found, self.MOST)

    @property
    def more(self):
        return self.found > self.MOST


def _entry_named(readable, pk):
    """The entry `?before=` names, when the person may read it; None else (as for an id that is none)."""
    try:
        return readable.filter(pk=pk).first() if pk else None
    except ValidationError:
        return None


@permission_required('core.view_auditlog', raise_exception=True)
def activity_log(request):
    """Every recorded change, newest first, filterable by person, record type, action and dates; `?record=<type>:<id>` is
    one record's, whatever it was called then (the History of its form leads here, COR-6). More than 10,000 entries are not
    counted (the owner's program is kept for years): the pages end there, and Older goes on from the last entry shown,
    `?before=<its id>`, so every entry is still reached."""
    readable = audit.readable(request.user)
    entries = readable
    filters = {key: request.GET.get(key, '').strip()
               for key in ('q', 'user', 'type', 'action', 'severity', 'from', 'to', 'record')}
    kind, _colon, pk = filters['record'].rpartition(':')
    record = ''
    if kind and pk:
        entries = entries.filter(entity_type=kind, entity_id=pk)
        last = entries.order_by('-created_at', '-pk').first()
        record = last.shown_label() if last is not None else pk
    else:
        filters['record'] = ''
    if filters['q']:
        entries = entries.filter(matching(filters['q'], 'entity_label') | logsaid.finding(filters['q']))
    if filters['user']:
        entries = entries.filter(user_name=filters['user'])
    if filters['type']:
        entries = entries.filter(entity_type=filters['type'])
    if filters['action']:
        entries = entries.filter(action=filters['action'])
    if filters['severity'] in AuditLog.Severity.values:
        entries = entries.filter(severity=filters['severity'])
    else:
        filters['severity'] = ''
    if start := _day(request, filters['from']):
        entries = entries.filter(created_at__gte=start)
    if end := _day(request, filters['to'], end=True):
        entries = entries.filter(created_at__lte=end)

    before = _entry_named(readable, request.GET.get('before', ''))
    if before is not None:
        entries = entries.filter(created_at__lte=before.created_at).exclude(created_at=before.created_at, id__gte=before.pk)

    page = CountedPages(entries, 50).get_page(request.GET.get('page'))
    # An entry about confidential work outside the person's team is a read of it (core.sealing, review F8).
    sealing.note_reads([entry.entity_id for entry in page], 'core:activity_log')
    query = request.GET.copy()
    query.pop('page', None)
    from . import ui
    query.pop(ui.PARAM, None)       # the look is the cookie's: a page link keeps the filters, not a look asked once
    newest = query.copy()
    newest.pop('before', None)
    if before is None:
        query = newest
    older = newest.copy()
    if page.paginator.more and not page.has_next():
        older['before'] = page.object_list[len(page) - 1].pk
    # the new look's page draws the same entries, filters and pager (core/activity_log_next.html)
    return render(request, 'core/activity_log_next.html' if ui.is_next(request) else 'core/activity_log.html', {
        'page': page,
        'filters': filters,
        'record': record,        # what the one record is called now, as the log's newest entry names it
        'query': query.urlencode(),
        'before': before,
        'newest': newest.urlencode(),
        'older': older.urlencode() if 'before' in older else '',
        'most': number_format(CountedPages.MOST, use_l10n=True, force_grouping=True),
        # the people and the record types of the entries this person may read, never one that only hidden entries hold
        'users': audit.values_told(request.user, 'user_name'),
        'types': [(name, gettext(name)) for name in audit.values_told(request.user, 'entity_type')],
        'actions': AuditLog.Action.choices,
        'severities': AuditLog.Severity.choices,
    })


def not_saved(request, reason=''):
    """A form whose page is not known to be this browser's any more (settings.CSRF_FAILURE_VIEW; COR-2): someone signed
    in since it was opened (another tab, the next person on a shared tablet), and it was refused with "You do not have
    permission", what was typed gone from the dialog. It says that nothing was saved, in the frame of the page it was sent
    from. For the dialog the answer is marked X-Not-Saved and carries this browser's form token of now (X-CSRFToken), so
    that it keeps what was typed and the person presses Save again; it is never sent again by itself, as another person
    may be signed in. Only this site's own pages can read the answer; a form of another site gets no token."""
    signed_in_since = reason.startswith('CSRF token from')      # the origin was this site's, the token an older one
    try:
        login = resolve(request.path_info).url_name == 'login'
    except Resolver404:
        login = False
    response = render(request, '403_csrf.html', {
        'signed_in_since': signed_in_since, 'dialog': is_modal(request) or stays(request),
        'page': None if login else sent_from(request) or request.get_full_path()}, status=403)
    if signed_in_since:
        response.headers['X-Not-Saved'] = '1'
        response.headers['X-CSRFToken'] = get_token(request)
    return response


def server_error(request):
    """The page of a request that broke (config.urls.handler500), as Django's own server_error draws it: 500.html with a
    plain context, never the request's context processors, the person or the database, which may be what broke. Only
    the look and the theme are read, from the address and the cookies (core.ui.is_next, core.theme.chosen), so the page is
    drawn in the person's look before and after the default look changes; whatever reading them raises leaves the classic
    look. With no template to draw (a broken deployment), the plain words Django's own handler answers (COVERAGE.md C6;
    review 1, N2 and N3)."""
    from django.http import HttpResponseServerError
    from django.template import TemplateDoesNotExist, loader

    from . import theme, ui
    try:
        next_look = ui.is_next(request)
        shade = theme.chosen(request) if next_look else ''
    except Exception:  # noqa: BLE001  a page that broke must still be said
        next_look, shade = False, ''
    try:
        template = loader.get_template('500.html')
    except TemplateDoesNotExist:
        return HttpResponseServerError('<h1>Server Error (500)</h1>', content_type='text/html')
    return HttpResponseServerError(template.render({'UI_NEXT': next_look, 'THEME': shade}))
