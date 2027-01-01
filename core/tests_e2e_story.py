"""The behaviour catalogue's end-to-end story (docs/behaviour/, F:/dev/balik-notes/plan/BEHAVIOUR-CATALOGUE.md): one farm's
life walked through the real pages, chapter by chapter, in the farm's own order, on a fresh database. Every step that
changes something is a request a browser would send (the test client: the real POSTs, the real redirects); for at least
one form a chapter the data are read off the rendered form (`form_on`), hidden fields and all, so a form that lost its
version stamp would fail here. The few rows made in the ORM or a service read directly are named where they are (only
for a refusal to look at, or a number no page shows). Every number the pages compute is worked out by hand in a comment
beside its assertion.

The story is one object (`Story`) that a chapter's test drives: `Story(test).through(1)` walks chapter 0 and chapter 1,
each asserting what it does as it goes and leaving behind what the next chapter builds on (`facts`: the people, the
roles, the departments, the clients signed in). A later chapter adds its own method (`chapter_02`, ...) to the Story, in
a subclass or here, and its test walks `through(2)`: the chapters below it run first, every time, so a chapter always
stands on the state the chapters below it really leave, never on a fixture that could drift from them.

The clock: the story holds a clock of its own (`Story.travel`): every walk starts at `NOW` (a Wednesday), the clock runs
on from where it was put, and a step that says a time travels there first, so no assertion depends on how long the steps
before it took (a loaded machine, a coverage run, a longer walk). Later chapters move it forward by days or months the same
way. So the days the HR rules count (weekends, a holiday, the week of the schedule) are the same on every run and every
number can be worked out by hand; the midnight leg's clock never reaches inside it (a test's own clock holds over it,
core.testing.midnight_between).

Test data are fixture values only (names "Test ...", addresses @example.com): the repository is public."""
import os
import re
from datetime import date, datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from html.parser import HTMLParser
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core import mail
from django.core.management import call_command
from django.test import Client
from django.urls import reverse
from django.utils import timezone

# A Wednesday: 10:30 on the company's clock (Europe/Oslo, UTC+1 in November). The week of the shift schedule is Monday
# 16.11 to Sunday 22.11; the leave below runs over the weekend of 28/29.11 and the holiday of Monday 30.11.
NOW = datetime(2026, 11, 18, 9, 30, tzinfo=dt_timezone.utc)
BASE = 'https://farm.example'          # PUBLIC_BASE_URL: every link in a mail starts with it

OWNER, OWNER_PASSWORD = 'test.owner', 'Fjord-eier-2026!'
DEPUTY = 'test.deputy'                 # the second platform admin, signed in with the same password
LEAD_EMAIL = 'test.lead@example.com'
LEAD_PASSWORD, LEAD_CHANGED, LEAD_RESET = 'Laks-leder-2026!', 'Smolt-bytte-2026!', 'Merd-nullstill-2026!'
LEAVER_EMAIL, LEAVER_PASSWORD = 'test.leaver@example.com', 'Rogn-slutter-2026!'

# The role chapter 0 makes for the team lead: the boxes ticked in the matrix (Create, Edit and Delete tick Read too:
# core.access.implied).
LEAD_TICKED = ('hr.view_employee', 'hr.view_officedepartment', 'hr.add_leaverequest', 'hr.change_leaverequest',
               'hr.add_shiftassignment', 'hr.change_shiftassignment', 'hr.delete_shiftassignment',
               'hr.view_attendancerecord', 'core.view_auditlog')
# ... and what the role holds once saved: the nine ticked, plus Read on Leave requests (for its Create and Edit) and Read
# on Shift schedule (for its Create, Edit and Delete): 9 + 2 = 11 permissions.
LEAD_HOLDS = {*LEAD_TICKED, 'hr.view_leaverequest', 'hr.view_shiftassignment'}
# The role's permissions as the activity log says them (core.access.summary): area by area in config/access.py's order
# (Employees, Departments, ..., Shift schedule, Attendance, Leave requests, ..., Activity log), the actions in the
# matrix's column order (Read, Create, Edit, Delete), lower case.
LEAD_SUMMARY = ('Employees: read; Departments: read; Shift schedule: read, create, edit, delete; Attendance: read; '
                'Leave requests: read, create, edit; Activity log: read')


def perm_ids(*names):
    """The Permission rows' ids of 'app.codename' names, as the role form's matrix posts them."""
    found = []
    for name in names:
        app, codename = name.split('.')
        found.append(Permission.objects.get(content_type__app_label=app, codename=codename).pk)
    return found


def held(group):
    return {f'{p.content_type.app_label}.{p.codename}' for p in group.permissions.select_related('content_type')}


def link_in(message):
    """The set-password link of an account e-mail, as the path the test client opens."""
    return re.search(re.escape(BASE) + r'(/accounts/reset/\S+)', message.body).group(1)


def signed_in(client):
    return client.session.get('_auth_user_id')


def flashed(response):
    """The texts the page was told (django.contrib.messages) on a followed response."""
    return [str(item) for item in response.context['messages']] if response.context else []


class _Forms(HTMLParser):
    """The POST forms of a page as a browser would send them unchanged: {name: value or [values]} per form."""

    SKIPPED = ('submit', 'button', 'reset', 'image', 'file')

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.forms, self.current, self.select, self.textarea = [], None, None, None

    def put(self, name, value):
        if self.current is None or not name:
            return
        if name in self.current:
            held = self.current[name]
            self.current[name] = [*held, value] if isinstance(held, list) else [held, value]
        else:
            self.current[name] = value

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'form' and (attrs.get('method') or '').lower() == 'post':
            self.current = {}
            self.forms.append(self.current)
        elif tag == 'input' and (attrs.get('type') or 'text').lower() not in self.SKIPPED:
            if (attrs.get('type') or 'text').lower() in ('checkbox', 'radio'):
                if 'checked' in attrs:
                    self.put(attrs.get('name'), attrs.get('value') or 'on')
            else:
                self.put(attrs.get('name'), attrs.get('value') or '')
        elif tag == 'select':
            self.select = {'name': attrs.get('name'), 'multiple': 'multiple' in attrs, 'chosen': [], 'first': None}
        elif tag == 'option' and self.select is not None:
            value = attrs.get('value') or ''
            if self.select['first'] is None:
                self.select['first'] = value
            if 'selected' in attrs:
                self.select['chosen'].append(value)
        elif tag == 'textarea':
            self.textarea = [attrs.get('name'), '']

    def handle_data(self, data):
        if self.textarea is not None:
            self.textarea[1] += data

    def handle_endtag(self, tag):
        if tag == 'form':
            self.current = None
        elif tag == 'select' and self.select is not None:
            chosen = self.select['chosen'] or ([] if self.select['multiple'] else [self.select['first'] or ''])
            for value in chosen:
                self.put(self.select['name'], value)
            self.select = None
        elif tag == 'textarea' and self.textarea is not None:
            self.put(self.textarea[0], self.textarea[1].lstrip('\n'))
            self.textarea = None


def _saved(test, response):
    """Asserts a form was saved (the redirect after it); says the form's errors when it was not. A redirect to the
    sign-in page is no save: the session had ended, and what was sent is lost (7-G9). Every save of the story goes
    through it; the one 302 it does not check is the sign-in's own (`Story.sign_in`), which checks the browser is
    signed in instead."""
    form = response.context['form'] if response.context and 'form' in response.context else None
    test.assertEqual(response.status_code, 302, form.errors if form is not None else response.content[:2000])
    test.assertFalse(response['Location'].startswith(reverse('login')),
                     'sent to the sign-in page: the session had ended (7-G9)')


def form_on(response, field):
    """The data of the page's POST form that has `field`, read off the rendered HTML as a browser sends it untouched
    (hidden fields, ticked boxes, chosen options, text): the base a step changes a value or two of and posts."""
    reader = _Forms()
    reader.feed(response.content.decode())
    for found in reader.forms:
        if field in found:
            found.pop('csrfmiddlewaretoken', None)
            return found
    raise AssertionError(f'No form with a field {field!r} on the page.')


def user_data(**overrides):
    """What the Users form posts for a new person (core.forms.UserForm)."""
    data = {'username': '', 'first_name': 'Test', 'last_name': '', 'email': '', 'language': '', 'is_active': 'on',
            'groups': []}
    data.update(overrides)
    return data


class Story:
    """One farm's life through the pages, chapter by chapter (the module's docstring). `test` is the TestCase asserting it;
    `facts` what the chapters leave behind for the next."""

    def __init__(self, test):
        self.test = test
        self.facts = {}
        # The story's clock: the clock the test already runs on (its class's), read only for how much time has passed,
        # put at `_base` by travel(); held for the test and given back after it.
        self._outer = timezone.now
        self._base, self._began = NOW, self._outer()
        clock = mock.patch('django.utils.timezone.now', side_effect=lambda: self._base + (self._outer() - self._began))
        clock.start()
        test.addCleanup(clock.stop)

    def travel(self, moment):
        """Puts the story's clock at `moment`; it runs on from there. Forward only (a log in time order, a record dated
        after the one before it); a later chapter moves it by days or months the same way."""
        if moment < timezone.now():
            raise ValueError(f'The story travels forward only: {moment} is before {timezone.now()}.')
        self._base, self._began = moment, self._outer()

    # ---- the walk -----------------------------------------------------------------------------------------------
    def through(self, last):
        """Walks the chapters 0 to `last` in order, from NOW."""
        self._base, self._began = NOW, self._outer()
        for number in range(last + 1):
            getattr(self, f'chapter_{number:02d}')()
        return self

    # ---- helpers --------------------------------------------------------------------------------------------------
    def client(self, language='en'):
        """A browser of its own, with a language cookie (the sign-in pages follow it; a signed-in person's saved language
        wins over it: core.language.AccountLanguageMiddleware)."""
        browser = Client()
        browser.cookies['django_language'] = language
        return browser

    def sign_in(self, username, password, browser=None, language='en'):
        """Signs in through the sign-in page as a person does; the browser, signed in (asserted)."""
        browser = browser or self.client(language)
        response = browser.post(reverse('login'), {'username': username, 'password': password})
        self.test.assertEqual(response.status_code, 302, f'{username} could not sign in')
        self.test.assertEqual(signed_in(browser), str(get_user_model().objects.get(username=username).pk))
        return browser

    def signs_in_again(self):
        """The story's people come back after more than the session's idle time-out (settings.SESSION_IDLE_MINUTES, 8 hours:
        7-G9, REVIEW-06-08 M4): each browser is sent to the sign-in page, and its person signs in again in it, as a
        person at the farm does at the start of a shift. The people the story keeps signed in, those that exist by then:
        the platform admin, the deputy, the team lead and the reader."""
        people = (('admin', OWNER, OWNER_PASSWORD), ('deputy', DEPUTY, OWNER_PASSWORD),
                  ('lead_browser', 'test.lead', LEAD_RESET), ('reader_browser', 'test.reader', LEAVER_PASSWORD))
        for key, username, password in people:
            browser = self.facts.get(key)
            if browser is None:
                continue
            self.test.assertRedirects(browser.get(reverse('home')), f'{reverse("login")}?next=/',
                                      fetch_redirect_response=False, msg_prefix=f'{username} is still signed in')
            self.sign_in(username, password, browser)

    def refused_sign_in(self, username, password):
        browser = self.client()
        response = browser.post(reverse('login'), {'username': username, 'password': password})
        self.test.assertEqual(response.status_code, 200)            # the form again, with its error
        self.test.assertTrue(response.context['form'].errors)          # an empty field, or the pair unknown
        self.test.assertIsNone(signed_in(browser))

    def entries(self, entity_type, action=None, **lookups):
        from core.models import AuditLog
        found = AuditLog.objects.filter(entity_type=entity_type, **lookups)
        if action is not None:
            found = found.filter(action=action)
        return found.order_by('created_at', 'id')

    # =====================================================================================================================
    # Chapter 0: sign-in and members
    # =====================================================================================================================
    def chapter_00(self):
        t, User = self.test, get_user_model()
        from core.models import AuditLog

        # 0.1 The platform admin, made the way docs/ops/first-admin.md makes it: `manage.py createsuperuser`, never a page.
        with mock.patch.dict(os.environ, {'DJANGO_SUPERUSER_PASSWORD': OWNER_PASSWORD}):
            call_command('createsuperuser', interactive=False, username=OWNER, email='test.owner@example.com',
                         verbosity=0)
            # and a deputy (docs: "at most two, the owner and a deputy"): a second editor for the version conflicts
            call_command('createsuperuser', interactive=False, username=DEPUTY, email='test.deputy@example.com',
                         verbosity=0)
        owner = User.objects.get(username=OWNER)
        t.assertEqual((owner.is_superuser, owner.is_staff, owner.is_active), (True, True, True))

        # 0.2 Nobody signed in: every page sends to the sign-in page, which keeps where the person was going.
        anonymous = self.client()
        t.assertRedirects(anonymous.get(reverse('home')), f'{reverse("login")}?next=/', fetch_redirect_response=False)
        t.assertRedirects(anonymous.get(reverse('hr:officedepartment_list')),
                          f'{reverse("login")}?next={reverse("hr:officedepartment_list")}', fetch_redirect_response=False)
        # the sign-in page in the three languages, by the language cookie (nobody is signed in to have one saved)
        for language, heading, forgot in (('en', 'Sign in', 'Forgot your password?'),
                                          ('nb', 'Logg inn', 'Glemt passordet?'),
                                          ('tr', 'Giriş yap', 'Parolanızı mı unuttunuz?')):
            with t.subTest(language=language):
                page = self.client(language).get(reverse('login'))
                t.assertContains(page, f'<h1>{heading}</h1>', html=True)
                t.assertContains(page, forgot)
                # no second factor: the form asks for a username and a password only (GAPS 0-G1)
                t.assertEqual(sorted(page.context['form'].fields), ['password', 'username'])
        self.refused_sign_in(OWNER, 'not-the-password')
        self.refused_sign_in('test.nobody', OWNER_PASSWORD)
        admin = self.client()
        response = admin.post(reverse('login'), {'username': OWNER, 'password': OWNER_PASSWORD,
                                                 'next': reverse('hr:officedepartment_list')})
        t.assertRedirects(response, reverse('hr:officedepartment_list'), fetch_redirect_response=False)
        t.assertEqual(signed_in(admin), str(owner.pk))
        # the menu's own line to the password page and the sign-out button
        home = admin.get(reverse('home'))
        t.assertContains(home, f'href="{reverse("password_change")}"')
        t.assertContains(home, f'action="{reverse("logout")}"')

        # 0.3 A role, in the matrix (Company > Administration > Roles): Create, Edit and Delete tick Read.
        response = admin.post(reverse('core:group_create'), {'name': '  Test team lead  ', 'permissions':
                                                             perm_ids(*LEAD_TICKED)})
        _saved(t, response)
        role = Group.objects.get(name='Test team lead')                     # the name is stripped
        t.assertEqual(held(role), LEAD_HOLDS)
        t.assertEqual(len(held(role)), 11)                                  # 9 ticked + 2 Reads implied
        created = self.entries('role', AuditLog.Action.CREATE).get()
        t.assertEqual(created.changes, {'Role name': [None, 'Test team lead'], 'Permissions': [None, LEAD_SUMMARY]})
        # the same name again is refused on the form
        again = admin.post(reverse('core:group_create'), {'name': 'Test team lead', 'permissions': []})
        t.assertEqual(again.context['form'].errors['name'], ['Another role already uses this name.'])
        # a permission no area offers (here Users: Read) cannot be given: the matrix offers it to nobody
        users_read = Permission.objects.get(content_type__app_label='auth', codename='view_user')
        sneaky = admin.post(reverse('core:group_create'), {'name': 'Test sneaky', 'permissions': [users_read.pk]})
        t.assertIn('permissions', sneaky.context['form'].errors)
        t.assertFalse(Group.objects.filter(name='Test sneaky').exists())

        # 0.4 A member: the platform admin creates the account; saving it sends the invitation (core.accountmail). The
        # clock is put at 09:40 UTC first: 10:40 on the company's clock (Oslo, UTC+1), the time the row says.
        self.travel(NOW + timedelta(minutes=10))
        response = admin.post(reverse('core:user_create'), user_data(
            username='test.lead', last_name='Lead', email=LEAD_EMAIL, language='nb', groups=[role.pk]), follow=True)
        lead = User.objects.get(username='test.lead')
        t.assertFalse(lead.has_usable_password())                           # nobody hands out a password
        t.assertEqual(list(lead.groups.all()), [role])
        t.assertEqual(len(mail.outbox), 1)
        invitation = mail.outbox[0]
        t.assertEqual(invitation.to, [LEAD_EMAIL])
        # written in the language the admin chose for the person (Norwegian), not the admin's own
        t.assertEqual(invitation.subject, 'Kontoen din i driftskonsollen: velg passord')
        t.assertIn(f'{BASE}/accounts/reset/', invitation.body)
        t.assertIn(f'The invitation to {LEAD_EMAIL} is being sent: this person’s row says whether it went out.',
                   flashed(response))
        t.assertEqual(sorted(self.entries('user', entity_id=str(lead.pk)).values_list('action', flat=True)),
                      ['create', 'invite'])
        invited = self.entries('user', AuditLog.Action.INVITE, entity_id=str(lead.pk)).get()
        t.assertEqual((invited.user, invited.changes), (owner, {'Sent to': [None, LEAD_EMAIL]}))
        # the users tab says where the person stands, in the company's clock (10:30 in Oslo is 09:30 UTC)
        row = admin.get(reverse('core:user_list'))
        t.assertContains(row, f'Invitation sent 18.11.2026 10:40 to {LEAD_EMAIL}. Password not set yet.')
        # an account without a password cannot sign in, whatever is typed
        for password in ('', LEAD_PASSWORD, lead.password):
            self.refused_sign_in('test.lead', password)

        # 0.5 The member opens the link and sets a password; the link works once. Ten minutes later: 10:50 in Oslo.
        self.travel(NOW + timedelta(minutes=20))
        lead_browser = self.client('en')
        opened = lead_browser.get(link_in(invitation), follow=True)
        form_url = opened.redirect_chain[-1][0]
        t.assertTrue(opened.context['validlink'])
        set_page = lead_browser.post(form_url, {'new_password1': LEAD_PASSWORD, 'new_password2': LEAD_PASSWORD})
        t.assertRedirects(set_page, reverse('password_reset_complete'), fetch_redirect_response=False)
        t.assertIsNone(signed_in(lead_browser))                              # setting it does not sign in
        password_row = self.entries('user', AuditLog.Action.PASSWORD, entity_id=str(lead.pk)).get()
        t.assertEqual((password_row.user_id, password_row.changes), (lead.pk, {'Link sent to': [None, LEAD_EMAIL]}))
        dead = self.client().get(link_in(invitation), follow=True)
        t.assertFalse(dead.context['validlink'])
        t.assertContains(dead, 'This link no longer works')
        lead_browser = self.sign_in('test.lead', LEAD_PASSWORD, lead_browser)
        # her pages are in the language saved on her account (Norwegian), whatever her browser's cookie says (English)
        t.assertContains(lead_browser.get(reverse('home')), 'Endre passord')
        t.assertContains(admin.get(reverse('core:user_list')), 'Password set 18.11.2026 10:50 through an emailed link.')
        # the invitation is not sent again to someone who has set a password
        response = admin.post(reverse('core:user_invite', args=[lead.pk]), follow=True)
        t.assertIn('test.lead has already set a password: they sign in with it, or ask for a new link with “Forgot your '
                   'password?”.', flashed(response))
        t.assertEqual(len(mail.outbox), 1)

        # 0.6 The member changes her password on the menu's page: the old one stops working, she stays signed in.
        changed = lead_browser.post(reverse('password_change'), {
            'old_password': LEAD_PASSWORD, 'new_password1': LEAD_CHANGED, 'new_password2': LEAD_CHANGED})
        t.assertRedirects(changed, reverse('password_change_done'), fetch_redirect_response=False)
        t.assertEqual(lead_browser.get(reverse('home')).status_code, 200)    # still signed in (the session's hash moved)
        wrong_old = lead_browser.post(reverse('password_change'), {
            'old_password': 'not-it', 'new_password1': LEAD_CHANGED, 'new_password2': LEAD_CHANGED})
        t.assertIn('old_password', wrong_old.context['form'].errors)
        too_short = lead_browser.post(reverse('password_change'), {
            'old_password': LEAD_CHANGED, 'new_password1': 'short', 'new_password2': 'short'})
        t.assertIn('new_password2', too_short.context['form'].errors)        # Django's validators (length, common)
        self.refused_sign_in('test.lead', LEAD_PASSWORD)
        self.sign_in('test.lead', LEAD_CHANGED)

        # 0.7 "Forgot your password?": the same answer for every address; at most PASSWORD_RESET_MAILS_PER_HOUR (3) mails
        # an hour to one account, so four requests send three: 1 + 3 = 4 mails in the outbox.
        before = len(mail.outbox)
        for _attempt in range(4):
            answer = self.client().post(reverse('password_reset'), {'email': LEAD_EMAIL})
            t.assertRedirects(answer, reverse('password_reset_done'), fetch_redirect_response=False)
        unknown = self.client().post(reverse('password_reset'), {'email': 'test.nobody@example.com'})
        t.assertRedirects(unknown, reverse('password_reset_done'), fetch_redirect_response=False)
        t.assertEqual(len(mail.outbox) - before, 3)                          # 4 asked, 3 sent, the unknown one none
        first_reset, last_reset = mail.outbox[before], mail.outbox[-1]
        resetting = self.client()
        opened = resetting.get(link_in(last_reset), follow=True)
        resetting.post(opened.redirect_chain[-1][0], {'new_password1': LEAD_RESET, 'new_password2': LEAD_RESET})
        self.refused_sign_in('test.lead', LEAD_CHANGED)
        lead_browser = self.sign_in('test.lead', LEAD_RESET)
        # a password set through any link kills every other link of the account
        t.assertFalse(self.client().get(link_in(first_reset), follow=True).context['validlink'])

        # 0.8 A member without an address is created all the same; the admin is told that no invitation went out.
        response = admin.post(reverse('core:user_create'), user_data(username='test.reader', last_name='Reader'),
                              follow=True)
        reader = User.objects.get(username='test.reader')
        t.assertIn('No invitation was sent: test.reader has no email address. They cannot sign in until an address is '
                   'added and the invitation sent.', flashed(response))
        t.assertContains(admin.get(reverse('core:user_list')),
                         'Not invited: no email address. Add one, then send the invitation.')
        # an address is one person's
        taken = admin.post(reverse('core:user_create'), user_data(username='test.copy', last_name='Copy',
                                                                  email=LEAD_EMAIL.upper()))
        t.assertEqual(taken.context['form'].errors['email'], ['Another user already uses this email.'])

        # 0.9 Leaving: a person is deactivated, never deleted; their open session ends at their next page.
        admin.post(reverse('core:user_create'), user_data(username='test.leaver', last_name='Leaver',
                                                          email=LEAVER_EMAIL))
        leaver = User.objects.get(username='test.leaver')
        leaver_browser = self.client()
        opened = leaver_browser.get(link_in(mail.outbox[-1]), follow=True)
        leaver_browser.post(opened.redirect_chain[-1][0], {'new_password1': LEAVER_PASSWORD,
                                                           'new_password2': LEAVER_PASSWORD})
        leaver_browser = self.sign_in('test.leaver', LEAVER_PASSWORD)
        t.assertEqual(leaver_browser.get(reverse('home')).status_code, 200)
        # the form as the page draws it (core.forms.UserForm: every field, the language, the roles), its Active box
        # unticked: a browser sends no value for an unticked box
        edit_leaver = reverse('core:user_edit', args=[leaver.pk])
        data = form_on(admin.get(edit_leaver), 'username')
        t.assertEqual((data['username'], data['email'], data['is_active']), ('test.leaver', LEAVER_EMAIL, 'on'))
        del data['is_active']
        response = admin.post(edit_leaver, data)
        _saved(t, response)
        leaver.refresh_from_db()
        t.assertFalse(leaver.is_active)
        t.assertRedirects(leaver_browser.get(reverse('home')), f'{reverse("login")}?next=/',
                          fetch_redirect_response=False)
        self.refused_sign_in('test.leaver', LEAVER_PASSWORD)
        deactivated = self.entries('user', AuditLog.Action.UPDATE, entity_id=str(leaver.pk)).get()
        t.assertEqual(deactivated.changes, {'Active': [{'msgid': 'Yes'}, {'msgid': 'No'}]})
        t.assertEqual(User.objects.filter(username='test.leaver').count(), 1)        # kept, with its history
        t.assertNotIn('core:user_delete', _route_names())                     # no page deletes a person
        # nobody deactivates their own account
        own = admin.post(reverse('core:user_edit', args=[owner.pk]), user_data(
            username=OWNER, last_name='', email='test.owner@example.com', is_active=''))
        t.assertEqual(own.context['form'].errors['is_active'], ['You cannot deactivate your own account.'])

        # 0.10 Roles and users are the platform admin's alone: a member with every right the matrix offers is refused.
        everything = Group.objects.create(name='Test every area')
        from core import access
        everything.permissions.set(access.permissions())
        reader.groups.add(everything)
        reader.set_password(LEAVER_PASSWORD)          # a password the test gives directly: only to look at the refusal
        reader.save()
        reader_browser = self.sign_in('test.reader', LEAVER_PASSWORD)
        for name in ('core:user_list', 'core:user_create', 'core:group_list', 'core:group_create'):
            with t.subTest(page=name):
                t.assertEqual(reader_browser.get(reverse(name)).status_code, 403)
        t.assertEqual(reader_browser.post(reverse('core:user_invite', args=[lead.pk])).status_code, 403)
        reader.groups.remove(everything)
        everything.delete()

        # 0.11 Signing out: a POST; the next page asks to sign in again.
        bye = reader_browser.post(reverse('logout'))
        t.assertRedirects(bye, reverse('login'), fetch_redirect_response=False)
        t.assertRedirects(reader_browser.get(reverse('home')), f'{reverse("login")}?next=/',
                          fetch_redirect_response=False)

        deputy = self.sign_in(DEPUTY, OWNER_PASSWORD)
        self.facts.update(owner=owner, admin=admin, deputy=deputy, lead=lead, lead_browser=lead_browser, role=role, reader=reader,
                          leaver=leaver)

    # =====================================================================================================================
    # Chapter 1: the company, roles and rights, departments, people (HR)
    # =====================================================================================================================
    def chapter_01(self):
        t, f = self.test, self.facts
        admin, lead, lead_browser, role = f['admin'], f['lead'], f['lead_browser'], f['role']
        from core.models import AuditLog, PlatformSettings
        from core.testing import delete_confirmed, platform_settings_data
        from farm.models import Site
        from farm.tests.helpers import site_data
        from hr import leave as leave_rules
        from hr.models import (AttendanceRecord, Employee, Holiday, LeaveRequest, LeaveType, OfficeDepartment, Posting,
                               Shift, ShiftAssignment)
        from hr.units import token

        # 1.1 The company's settings (Company > Administration > Platform settings): one row, changed, never added.
        settings_row = PlatformSettings.get()
        t.assertEqual((settings_row.correction_window_days, settings_row.version), (31, 1))     # the seeded default
        edit = reverse('core:platformsettings_edit', args=[settings_row.pk])
        deputy = f['deputy']
        _saved(t, deputy.post(edit, platform_settings_data(correction_window_days=45)))
        settings_row.refresh_from_db()
        t.assertEqual((settings_row.correction_window_days, settings_row.version), (45, 2))
        changed = self.entries('platform settings', AuditLog.Action.UPDATE).get()
        t.assertEqual(list(changed.changes.values()), [['31', '45']])         # the log keeps values as shown
        # the owner's save from a form opened before the deputy's change (version 1) is refused: nothing is overwritten
        stale = admin.post(edit, platform_settings_data(correction_window_days=7, version=1), follow=True)
        t.assertIn('Someone else changed this platform settings while you were editing it. The form now shows their '
                   'version; make your changes again.', ' '.join(flashed(stale)))
        settings_row.refresh_from_db()
        t.assertEqual((settings_row.correction_window_days, settings_row.version), (45, 2))
        # the settings are the platform owner's: the team lead may not open them
        t.assertEqual(lead_browser.get(edit).status_code, 403)
        # what is not editable on a page (the company's name and time zone are the environment's: GAPS 1-G1)
        t.assertNotIn('company_name', admin.get(edit).context['form'].fields)

        # 1.2 Roles and rights: a role changed (the log says the permissions before and after), and one deleted.
        response = admin.post(reverse('core:group_edit', args=[role.pk]), {
            'name': 'Test team lead', 'permissions': perm_ids(*LEAD_TICKED, 'hr.add_attendancerecord')})
        _saved(t, response)
        role.refresh_from_db()
        t.assertEqual(held(role), LEAD_HOLDS | {'hr.add_attendancerecord'})           # 11 + 1 = 12
        update = self.entries('role', AuditLog.Action.UPDATE).get()
        t.assertEqual(update.changes, {'Permissions': [LEAD_SUMMARY, LEAD_SUMMARY.replace(
            'Attendance: read', 'Attendance: read, create')]})
        spare = Group.objects.create(name='Test spare role')
        f['reader'].groups.add(spare)
        response = delete_confirmed(admin, reverse('core:group_delete', args=[spare.pk]))
        _saved(t, response)
        t.assertFalse(Group.objects.filter(name='Test spare role').exists())       # deleted outright, off its people
        t.assertEqual(list(f['reader'].groups.all()), [])
        t.assertEqual(self.entries('role', AuditLog.Action.DELETE).count(), 1)

        # 1.3 A site for the departments' clock (chapter 2's page; here only so the HR pages have a clock).
        _saved(t, admin.post(reverse('farm:site_create'), site_data(
            name='Test Site North', code='TSN', timezone='Europe/Oslo', contact_email='north@example.com')))
        north = Site.objects.get(code='TSN')

        # 1.4 Office departments: a tree, its manager, its codes, the nesting rule, a version conflict, delete, restore.
        departments = reverse('hr:officedepartment_list')
        empty = admin.get(departments)
        t.assertEqual(list(empty.context['objects']), [])
        t.assertContains(empty, 'The office departments of the company, such as Finance.')
        made = admin.post(reverse('hr:officedepartment_create'), {
            'name': 'Test Office', 'code': 'tof', 'parent': '', 'site': north.pk, 'manager': lead.pk,
            'status': 'active', 'description': ''})
        _saved(t, made)
        office = OfficeDepartment.objects.get(code='TOF')                     # the code is stored upper case
        admin.post(reverse('hr:officedepartment_create'), {
            'name': 'Test Accounts', 'code': 'TAC', 'parent': office.pk, 'site': north.pk, 'manager': '',
            'status': 'active', 'description': ''})
        accounts = OfficeDepartment.objects.get(code='TAC')
        t.assertEqual(accounts.parent, office)
        # a new department needs a site; a code is one department's
        no_site = admin.post(reverse('hr:officedepartment_create'), {
            'name': 'Test Lost', 'code': 'TLO', 'parent': '', 'site': '', 'manager': '', 'status': 'active'})
        t.assertIn('site', no_site.context['form'].errors)
        taken = admin.post(reverse('hr:officedepartment_create'), {
            'name': 'Test Other', 'code': 'TOF', 'parent': '', 'site': north.pk, 'manager': '', 'status': 'active'})
        t.assertEqual(taken.context['form'].errors['code'], ['Another office department already uses this code.'])
        # nested under its own child: refused on the field
        office_edit = reverse('hr:officedepartment_edit', args=[office.pk])
        loop = admin.post(office_edit, {'name': 'Test Office', 'code': 'TOF', 'parent': accounts.pk, 'site': north.pk,
                                        'manager': lead.pk, 'status': 'active', 'description': '', 'version': 1})
        t.assertEqual(loop.context['form'].errors['parent'],
                      ['A department cannot be nested under itself or under one of its own departments.'])
        # Two editors open the form as the page draws it (every field and its hidden version stamp, 1); the deputy saves
        # first, then the owner's form, still at version 1, is refused and shown the stored version.
        owners_form = form_on(admin.get(office_edit), 'code')
        deputys_form = form_on(deputy.get(office_edit), 'code')
        t.assertEqual((owners_form['version'], owners_form['code'], owners_form['manager'], owners_form['site']),
                      ('1', 'TOF', str(lead.pk), str(north.pk)))
        saved = deputy.post(office_edit, {**deputys_form, 'description': 'The test office.'})
        _saved(t, saved)
        office.refresh_from_db()
        t.assertEqual((office.description, office.version), ('The test office.', 2))
        crossed = admin.post(office_edit, {**owners_form, 'name': 'Test Office renamed'}, follow=True)
        t.assertIn('Someone else changed this office department while you were editing it. The form now shows their '
                   'version; make your changes again.', ' '.join(flashed(crossed)))
        office.refresh_from_db()
        t.assertEqual((office.name, office.version), ('Test Office', 2))
        # a department with a department under it is not deleted from under it
        refused = delete_confirmed(admin, reverse('hr:officedepartment_delete', args=[office.pk]), follow=True)
        t.assertFalse(OfficeDepartment.all_objects.get(pk=office.pk).is_deleted)
        t.assertEqual(refused.status_code, 200)
        # deleted: hidden, kept, logged; restored in the admin (the platform admin's), logged again
        delete_confirmed(admin, reverse('hr:officedepartment_delete', args=[accounts.pk]))
        accounts = OfficeDepartment.all_objects.get(pk=accounts.pk)
        t.assertTrue(accounts.is_deleted)
        t.assertEqual([row.code for row in admin.get(departments).context['objects']], ['TOF'])
        restored = admin.post(reverse('admin:hr_officedepartment_changelist'),
                              {'action': 'restore', '_selected_action': [accounts.pk]}, follow=True)
        t.assertIn('1 record restored.', flashed(restored))
        accounts.refresh_from_db()
        t.assertEqual((accounts.is_deleted, accounts.version), (False, 3))      # created 1, deleted 2, restored 3
        t.assertEqual([row.action for row in self.entries('office department')],
                      ['create', 'create', 'update', 'delete', 'restore'])
        # rights: the team lead (Departments: Read only) reads the list and is refused the form
        t.assertEqual(lead_browser.get(departments).status_code, 200)
        t.assertEqual(lead_browser.get(reverse('hr:officedepartment_create')).status_code, 403)
        t.assertEqual(lead_browser.post(reverse('hr:officedepartment_create'), {
            'name': 'Test Sneaky', 'code': 'TSN', 'site': north.pk, 'status': 'active'}).status_code, 403)
        t.assertFalse(OfficeDepartment.objects.filter(code='TSN').exists())

        # 1.5 Shifts: the paid minutes are the span less the break (hr.models.scheduling.Shift.paid_minutes).
        def shift(name, code, starts, ends, **more):
            return admin.post(reverse('hr:shift_create'), {
                'name': name, 'code': code, 'starts_at': starts, 'ends_at': ends, 'break_minutes': '30',
                'grace_minutes': '10', 'tone': '3', 'status': 'active', **more})
        shift('Test day shift', 'TD', '07:00', '15:00')
        shift('Test night shift', 'TN', '22:00', '06:00')
        day_shift, night_shift = Shift.objects.get(code='TD'), Shift.objects.get(code='TN')
        # day: 07:00 to 15:00 is 8 h = 480 min, less 30 = 450; night: 22:00 to 06:00 the next day is also 480, so 450
        t.assertEqual((day_shift.span_minutes, day_shift.paid_minutes), (480, 450))
        t.assertEqual((night_shift.span_minutes, night_shift.paid_minutes), (480, 450))
        too_long = shift('Test long break', 'TLB', '07:00', '15:00', break_minutes='480')
        t.assertIn('break_minutes', too_long.context['form'].errors)

        # 1.6 A holiday (every site) and two leave types.
        admin.post(reverse('hr:holiday_create'), {'day': '2026-11-30', 'name': 'Test holiday', 'site': ''})
        t.assertEqual(Holiday.objects.get().day, date(2026, 11, 30))
        for name, code, days in (('Test annual leave', 'TAL', '25'), ('Test welfare leave', 'TWL', '2.5')):
            admin.post(reverse('hr:leavetype_create'), {'name': name, 'code': code, 'annual_days': days,
                                                        'needs_approval': 'on', 'status': 'active'})
        annual, welfare = LeaveType.objects.get(code='TAL'), LeaveType.objects.get(code='TWL')
        t.assertEqual((annual.annual_days, welfare.annual_days), (Decimal('25.00'), Decimal('2.50')))

        # 1.7 People: the lead (with her account), a clerk without one, and a board member outside the lead's tree (a
        # third department with no manager: a new person is always placed, hr/forms/employee.py, `department` required).
        admin.post(reverse('hr:officedepartment_create'), {
            'name': 'Test Board', 'code': 'TBO', 'parent': '', 'site': north.pk, 'manager': '', 'status': 'active',
            'description': ''})
        board = OfficeDepartment.objects.get(code='TBO')
        def person(number, placement=None, **fields):
            data = {'employee_number': number, 'user': '', 'first_name': '', 'last_name': '',
                    'employment_type': 'staff', 'joined_on': '2026-01-01', 'left_on': '', 'department': '',
                    'title': '', 'from_day': ''}
            if placement:
                data.update(department=token(placement[0]), title=placement[1], from_day=placement[2])
            data.update(fields)
            return admin.post(reverse('hr:employee_create'), data)
        _saved(t, person('E-1001', (office, 'Test office lead', '2026-01-01'), user=lead.pk))
        person('E-1002', (office, 'Test assistant', '2026-03-01'), first_name='Test', last_name='Clerk',
               joined_on='2026-03-01')
        person('E-1003', (board, 'Test board member', '2026-01-01'), first_name='Test', last_name='Member')
        unplaced = person('E-1006', None, first_name='Test', last_name='Unplaced')
        t.assertEqual(unplaced.context['form'].errors['department'], ['This field is required.'])
        lead_person, clerk = Employee.objects.get(employee_number='E-1001'), Employee.objects.get(employee_number='E-1002')
        t.assertEqual((lead_person.full_name, lead_person.first_name), ('Test Lead', ''))   # named by the account
        # a person without an account needs a last name; nobody leaves before they joined
        nameless = person('E-1004', None, first_name='Test')
        t.assertEqual(nameless.context['form'].errors['last_name'], ['A person without an account needs a last name.'])
        early = person('E-1005', None, last_name='Early', joined_on='2026-05-01', left_on='2026-04-30')
        t.assertEqual(early.context['form'].errors['left_on'], ['A person cannot leave before they joined.'])
        t.assertEqual(Employee.objects.count(), 3)
        # a move: the clerk to Test Accounts from 01.11.2026 closes the office placement the day before (31.10.2026)
        moved = admin.post(reverse('hr:employee_edit', args=[clerk.pk]), {
            'employee_number': 'E-1002', 'first_name': 'Test', 'last_name': 'Clerk', 'employment_type': 'staff',
            'joined_on': '2026-03-01', 'left_on': '', 'department': token(accounts), 'title': 'Test clerk',
            'from_day': '2026-11-01', 'version': 1})
        _saved(t, moved)
        t.assertEqual(list(Posting.objects.filter(employee=clerk).order_by('valid_from').values_list(
            'office_department__code', 'title', 'valid_from', 'valid_until')), [
            ('TOF', 'Test assistant', date(2026, 3, 1), date(2026, 10, 31)),
            ('TAC', 'Test clerk', date(2026, 11, 1), None)])
        # the team: the platform admin (every right, Everyone) reads all three; the lead herself and the people placed in
        # the department she manages or below it: herself (Test Office) and the clerk (Test Accounts, under it) = 2
        t.assertEqual(admin.get(reverse('hr:employee_list')).context['page'].paginator.count, 3)
        team = lead_browser.get(reverse('hr:employee_list'))
        t.assertEqual(sorted(row.employee_number for row in team.context['objects']), ['E-1001', 'E-1002'])
        member = Employee.objects.get(employee_number='E-1003')
        t.assertEqual(lead_browser.get(reverse('hr:employee_detail', args=[member.pk])).status_code, 404)
        t.assertEqual(lead_browser.get(reverse('hr:employee_create')).status_code, 403)     # Employees: Read only
        # the organisation chart counts the same people, each viewer as far as they reach (hr.read.Node: direct = placed
        # in the box today, total = with the boxes below it). The admin: Test Office has the lead (1) and, below it, Test
        # Accounts the clerk (1): 1 direct, 1 + 1 = 2 in all; Test Board its member, 1 and 1. The lead reaches herself and
        # the clerk only: the same for her two boxes, and 0 for Test Board.
        def boxes(browser):
            found, stack = {}, [browser.get(reverse('hr:orgchart')).context['root']]
            while stack:
                node = stack.pop()
                if node.kind == 'office':
                    found[node.obj.code] = (node.direct, node.total)
                stack.extend(node.children)
            return found
        t.assertEqual(boxes(admin), {'TOF': (1, 2), 'TAC': (1, 1), 'TBO': (1, 1)})
        t.assertEqual(boxes(lead_browser), {'TOF': (1, 2), 'TAC': (1, 1), 'TBO': (0, 0)})

        # 1.8 Leave: the days charged are worked out, never stored (hr.leave).
        def leave(browser, employee, kind, first, last, **more):
            return browser.post(reverse('hr:leaverequest_create'), {
                'employee': employee.pk, 'leave_type': kind.pk, 'first_day': first, 'last_day': last, 'reason': '',
                **more}, follow=True)
        leave(admin, clerk, annual, '2026-11-26', '2026-12-02')
        request = LeaveRequest.objects.get(employee=clerk)
        # Thu 26.11 to Wed 02.12 is 7 days: Sat 28 and Sun 29 are not working weekdays (Monday to Friday), Mon 30.11 is
        # the holiday: 7 - 2 - 1 = 4 days charged; 25 a year - 4 = 21 left
        from hr.placed import placements
        placed = placements([clerk.pk], request.first_day, request.last_day)
        t.assertEqual(leave_rules.leave_days(request.first_day, request.last_day, placed[clerk.pk]), Decimal(4))
        t.assertEqual(leave_rules.balance(clerk, annual, 2026), Decimal('21.00'))
        listed = admin.get(reverse('hr:leaverequest_list'), {'tab': 'pending'})
        t.assertEqual([(row['request'].pk, row['days']) for row in listed.context['objects']], [(request.pk, Decimal(4))])
        # more than the yearly allowance: Thu 19.11, Fri 20.11 and Mon 23.11 are 3 working days of 2.50 left (none used),
        # said as the Leave types list shows the allowance (floatformat -2: "2.50", in Norwegian "2,50")
        over = leave(admin, clerk, welfare, '2026-11-19', '2026-11-23')
        t.assertEqual(over.context['form'].errors['leave_type'],
                      ['This is 3 days of Test welfare leave in 2026 and 2.50 are left.'])
        over = leave(lead_browser, clerk, welfare, '2026-11-19', '2026-11-23')
        t.assertEqual(over.context['form'].errors['leave_type'],
                      ['Dette er 3 dager Test welfare leave i 2026, og 2,50 er igjen.'])
        deputy.post(reverse('core:set_language'), {'language': 'tr', 'next': reverse('home')})   # saved on his account
        over = leave(deputy, clerk, welfare, '2026-11-19', '2026-11-23')
        t.assertEqual(over.context['form'].errors['leave_type'],
                      ['2026 yılında Test welfare leave için 3 gün isteniyor, geriye 2,50 gün kaldı.'])
        t.assertFalse(LeaveRequest.objects.filter(leave_type=welfare).exists())
        # the lead decides her team's request; she files her own, which she cannot decide
        approved = lead_browser.post(reverse('hr:leaverequest_approve', args=[request.pk]), {'note': ''}, follow=True)
        t.assertIn('Søknaden ble godkjent.', flashed(approved))            # her pages are Norwegian ("The request was approved.")
        request.refresh_from_db()
        t.assertEqual((request.status, request.decided_by), ('approved', lead))
        leave(lead_browser, lead_person, annual, '2026-12-07', '2026-12-08', reason='Test reason.')
        own = LeaveRequest.objects.get(employee=lead_person)
        t.assertEqual(own.reason, 'Test reason.')
        t.assertEqual(lead_browser.post(reverse('hr:leaverequest_approve', args=[own.pk]), {'note': ''}).status_code, 403)
        own.refresh_from_db()
        t.assertEqual(own.status, 'pending')
        # the log keeps the person's own words out: "Private text"
        filed = self.entries('leave request', AuditLog.Action.CREATE, entity_id=str(own.pk)).get()
        t.assertEqual(filed.changes['Reason'][1]['msgid'], 'Private text')

        # 1.9 The shift schedule: the lead plans her team's days, never her own.
        def plan(browser, employee, day, chosen, note=''):
            return browser.post(reverse('hr:shiftassignment_create'), {
                'employee': employee.pk, 'day': day, 'shift': chosen.pk if chosen else '', 'note': note}, follow=True)
        plan(lead_browser, clerk, '2026-11-19', day_shift)
        plan(lead_browser, clerk, '2026-11-20', day_shift)
        plan(lead_browser, clerk, '2026-11-21', None, 'Test day off')
        t.assertEqual(ShiftAssignment.objects.filter(employee=clerk).count(), 3)
        mine = plan(lead_browser, lead_person, '2026-11-19', day_shift)
        t.assertEqual(ShiftAssignment.objects.filter(employee=lead_person).count(), 0)
        t.assertEqual(mine.status_code, 422)                                  # the form again, with the reason
        t.assertIn('Du planlegger ikke dine egne dager.', mine.context['form'].non_field_errors())
        # the week of Monday 16.11: two day shifts = 2 x 450 = 900 planned minutes, one day off; against the standard
        # week of 2400 minutes (40 h): 900 - 2400 = -1500
        week = admin.get(reverse('hr:overview'), {'week': '2026-11-16'}).context['overview']
        row = next(item for item in week.rows if item.employee == clerk)
        t.assertEqual((row.working, row.off, row.leave, row.planned_minutes, row.over_minutes), (2, 1, 0, 900, -1500))
        t.assertEqual(week.standard_minutes, 2400)

        # 1.10 Attendance: the lead clocks herself in and out at the server's time; the admin enters the clerk's day.
        punched = lead_browser.post(reverse('hr:punch', args=['in']), follow=True)
        t.assertEqual(punched.status_code, 200)
        stretch = AttendanceRecord.objects.get(employee=lead_person)
        t.assertEqual((stretch.via, stretch.clock_out), ('self', None))
        twice = lead_browser.post(reverse('hr:punch', args=['in']), follow=True)
        t.assertEqual(AttendanceRecord.objects.filter(employee=lead_person).count(), 1)
        t.assertIn('Du er allerede stemplet inn.', flashed(twice))           # "You are already clocked in."
        lead_browser.post(reverse('hr:punch', args=['out']))
        stretch.refresh_from_db()
        t.assertIsNotNone(stretch.clock_out)
        t.assertGreater(stretch.clock_out, stretch.clock_in)
        entered = admin.post(reverse('hr:attendancerecord_create'), {
            'employee': clerk.pk, 'clock_in': '2026-11-17 07:00', 'clock_out': '2026-11-17 15:30',
            'note': 'Test forgot the card.'})
        _saved(t, entered)
        day = AttendanceRecord.objects.get(employee=clerk)
        # typed on the site's clock (Oslo, UTC+1 on 17.11): 07:00 is 06:00 UTC, 15:30 is 14:30 UTC; 8 h 30 min = 510 min
        t.assertEqual((day.clock_in, day.clock_out), (datetime(2026, 11, 17, 6, 0, tzinfo=dt_timezone.utc),
                                                      datetime(2026, 11, 17, 14, 30, tzinfo=dt_timezone.utc)))
        t.assertEqual((day.clock_out - day.clock_in) // timedelta(minutes=1), 510)
        t.assertEqual(day.via, 'entered')

        # 1.11 The activity log: who did what, filtered; read in the reader's language.
        log = admin.get(reverse('core:activity_log'), {'type': 'office department'})
        t.assertEqual(sorted(entry.action for entry in log.context['page']),
                      ['create', 'create', 'create', 'delete', 'restore', 'update'])     # TOF, TAC, TBO; TOF; TAC; TAC
        t.assertEqual(lead_browser.get(reverse('core:activity_log')).status_code, 200)    # Activity log: Read
        reader_browser = self.client()
        reader_browser.force_login(f['reader'])                       # no role at all: refused
        t.assertEqual(reader_browser.get(reverse('core:activity_log')).status_code, 403)

        self.facts.update(north=north, office=office, accounts=accounts, clerk=clerk, lead_person=lead_person,
                          day_shift=day_shift, annual=annual, departments=departments)


def _route_names():
    """Every named route of the project, 'namespace:name'."""
    from django.urls import get_resolver
    names = set()

    def walk(resolver, prefix=''):
        for pattern in resolver.url_patterns:
            if hasattr(pattern, 'url_patterns'):
                walk(pattern, f'{prefix}{pattern.namespace}:' if pattern.namespace else prefix)
            elif pattern.name:
                names.add(f'{prefix}{pattern.name}')
    walk(get_resolver())
    return names
