"""Roles and users, declared on top of core.crud. Their permissions (auth.*_group, auth.*_user) are
not in the access matrix, so only the platform admin manages them."""
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.models import Group
from django.db import transaction
from django.db.models import Prefetch
from django.urls import path, reverse
from django.utils import timezone
from django.utils.http import urlencode
from django.utils.translation import get_language, gettext, gettext_lazy as _, ngettext

from . import access, accountmail, audit, formpanels, listprops as L, readable, roles
from .crud import Resource, ResourceView, done, render_page, tab_fields
from .forms import PlatformSettingsForm, RoleForm, User, UserForm
from .language import account_language
from .models import AccountMail, AuditLog, PlatformSettings



class ReadyRolesView(ResourceView):
    """The ready roles (core.roles) in words, each a way into the new-role form filled in with it: nothing is made here. One
    whose name a role has already is not offered again; that role is named, with the rights the ready role has and it has not (the
    program gives a ready role more as it grows, and never writes over a farm's own), and a way into its form with them ticked."""
    action = 'add'

    def get(self, request):
        taken = roles.taken()
        return render_page(request, 'core/role_ready.html', self.context(
            heading=gettext('Ready roles'), left_out=[str(area.label) for area in roles.left_out()],
            ready=[{'preset': preset, 'name': preset.name_in(get_language()), 'taken': taken.get(preset.key),
                    'start_url': f'{self.url("create")}?{urlencode({RoleResource.READY: preset.key})}',
                    'more': roles.more(preset, taken.get(preset.key)),
                    'more_url': f'{self.url("edit", taken[preset.key].pk)}?{urlencode({RoleResource.ADDED: preset.key})}'
                    if preset.key in taken else ''}
                   for preset in roles.ready()]))


class RoleOpensView(ResourceView):
    """What a role opens, on one page to print: the menu's own answer for its rights (core.access.opened_by), never the
    console as somebody else sees it."""

    def get(self, request, pk):
        role = self.get_object(pk)
        return render_page(request, 'core/role_opens.html', self.context(
            object=role, now=timezone.now(), **access.opened_by({access.perm_name(each) for each in role.permissions.all()})))


class RoleResource(Resource):
    READY = 'ready'          # ?ready=fish-health on the new-role form: filled in with that ready role
    ADDED = 'with'           # ?with=fish-health on a role's own form: what that ready role has more is ticked too
    model = Group
    form_class = RoleForm
    name, plural = _('role'), _('roles')
    url_prefix = 'roles'
    namespace = 'core'
    search_fields = ['name']
    list_template = 'core/role_list.html'
    icon = 'shield'
    # The list in the new look (core/listprops.py), in the classic list's words (core/role_list.html).
    search_placeholder = _('Search by name')
    empty_text = _('Add the first role, then give it to people on the Users page.')
    list_above_next = 'core/_role_above.html'

    @classmethod
    def urls(cls):
        return [path(f'{cls.url_prefix}/ready/', ReadyRolesView.as_view(resource=cls), name='group_ready'),
                path(f'{cls.url_prefix}/<int:pk>/opens/', RoleOpensView.as_view(resource=cls), name='group_opens'),
                *super().urls()]

    @classmethod
    def form(cls, request, *args, **kwargs):
        """The new-role page opened from a ready role is filled in with its name and rights: a form like any other from there,
        changed and saved, or left, by the platform admin; so is a role's own form opened with what its ready role has more."""
        role = kwargs.get('instance')
        added = roles.ready_role(request.GET.get(cls.ADDED)) if request.method == 'GET' and role is not None else None
        if added is not None:
            form = super().form(request, *args, **kwargs)
            form.initial['permissions'] = [*role.permissions.all(), *map(roles.permission, roles.missing(added, role))]
            form.fields['permissions'].help_text = _('The rights of the ready role %(name)s that this role does not have are ticked '
                                                     'too: nothing is changed until you save.') % {'name': added.name_in(get_language())}
            return form
        preset = roles.ready_role(request.GET.get(cls.READY)) if request.method == 'GET' and not args and not kwargs else None
        if preset is None:
            return super().form(request, *args, **kwargs)
        form = cls.form_class(initial={
            'name': preset.name_in(get_language()), 'permissions': [roles.permission(right) for right in preset.permissions]})
        form.fields['name'].help_text = _('Filled in from a ready role. Change the name and the rights as the farm needs them: '
                                          'there is no role until you save, and nobody has it until you give it to them.')
        return form

    @classmethod
    def queryset(cls):
        return Group.objects.order_by('name').prefetch_related('permissions__content_type', 'user_set')

    list_sorts = {'role': 'name'}

    @classmethod
    def list_rows(cls, view, objects, context):
        """Each role: its name (its edit page), how many people hold it and what it allows, as the access matrix reads it."""
        return {
            'columns': [L.column('role', _('Role')), L.column('users', _('Users'), numeric=True),
                        L.column('allows', _('Allows'))],
            'rows': [L.row(role.pk, {
                'role': L.title(view, context, role, role.name),
                'users': L.cell(len(role.user_set.all())),
                'allows': L.cell(access.summary(role.permissions.all()) or gettext('Nothing yet'), cut=True),
            }, [L.link(reverse('core:group_opens', args=[role.pk]), gettext('What the role “%(name)s” opens') % {'name': role.name}, 'printer'),
                *L.edit_delete(view, context, role, role.name)]) for role in objects],
        }

    @classmethod
    def losing(cls, role):
        """Who loses the role with its delete, named on the confirmation (0-G6: it said nothing of them)."""
        holders = list(role.user_set.order_by('username'))
        return [{'label': _('Users'), 'link': cls.name, 'records': holders}] if holders else []

    @classmethod
    def erase(cls, request, role):
        """Takes the role off its people, each with a row of their own in the log (their History, as an edit of their roles),
        and names them on the role's delete entry."""
        holders = list(role.user_set.order_by('username'))
        with audit.source_language():
            for person in holders:
                before = audit.snapshot(person, ['groups'], UserForm.Meta.labels)
                person.groups.remove(role)
                audit.record_update(request.user, person, before, audit.snapshot(person, ['groups'], UserForm.Meta.labels),
                                    entity_type=UserResource.entity_type())
            return {str(_('Users')): [', '.join(person.get_username() for person in holders), None]} if holders else None

    @classmethod
    def snapshot(cls, role):
        """The name, and the permissions as the matrix reads them ('Sites: read, create; ...')."""
        values = audit.snapshot(role, ['name'], RoleForm.Meta.labels)
        values[str(RoleForm.Meta.labels['permissions'])] = (
            access.summary(role.permissions.select_related('content_type')) or None)
        return values


class InviteView(ResourceView):
    """The users tab's "Send invitation" button: the invitation of a person who has not set a password, sent (again)
    by who may change users, the platform admin. POST only; the person's row is locked while it is sent, so two
    clicks send one after the other."""
    action = 'change'

    def post(self, request, pk):
        mail = None
        with transaction.atomic():
            user = self.locked_object(pk)
            accountmail.sweep(user)      # an invitation a stopped server left waiting is closed, not waited for
            refusal = accountmail.cannot_invite(user)
            if refusal:
                messages.error(request, refusal)
            else:
                mail = self.resource.invite(request, user)
        if mail is not None:
            self.resource.send_off(request, mail)
        return done(request, self.url('list'))


class UserResource(Resource):
    model = User
    form_class = UserForm
    name, plural = _('user'), _('users')
    url_prefix = 'users'
    namespace = 'core'
    actions = ('add', 'change')     # people are deactivated, not deleted
    search_fields = ['username', 'first_name', 'last_name', 'email']
    list_template = 'core/user_list.html'
    icon = 'users'
    # The list in the new look (core/listprops.py), in the classic list's words (core/user_list.html).
    search_placeholder = _('Search by name, username or email')
    empty_text = _('Add the first user; they get an email to set their password.')

    @classmethod
    def queryset(cls):
        # each person's last invitation, for their row (accountmail.standing): one mail a person, however many were sent
        invitations = (AccountMail.objects.filter(kind=accountmail.INVITATION)
                       .order_by('user', '-created_at', '-id').distinct('user'))
        # and when each last set a password through a link (the activity log's own row of it)
        return accountmail.with_password_set(User.objects.order_by('username')).prefetch_related(
            'groups', Prefetch('account_mails', queryset=invitations, to_attr='invitations'))

    @classmethod
    def list_queryset(cls, request):
        """Before the list is drawn, the mails nobody is sending any more are closed (accountmail.sweep), so a row
        says "not sent" only of a mail that is written down as such. The list is drawn all the same when that cannot
        be written (a database that takes no writes just now): it is logged, and those rows still read "being sent"
        (accountmail.sweep_before_reading, review T3)."""
        accountmail.sweep_before_reading()
        return super().list_queryset(request)

    list_sorts = {'username': 'username', 'email': 'email', 'status': 'is_active', 'signed_in': 'last_login'}

    @classmethod
    def list_rows(cls, view, objects, context):
        """Each person: the username (the edit page) and Platform admin, the name, address and roles, Active or Inactive,
        where they stand with their invitation (its words: core/templatetags/accounts.py) and when they last signed in;
        Send invitation (again) posts at once, as the classic row's button does."""
        from .formprops import when
        from .templatetags.accounts import said

        def invitation(person):
            standing = accountmail.standing(person)
            words = said(standing)
            # a chip draws no text beside it (ListPage Cell): the sentence is its line then
            if words['chip']:
                return L.cell(chip=L.chip('critical', words['chip']), sub=[words['text']]), standing
            return L.cell(words['text']), standing

        def actions(person, standing):
            found = []
            if standing.can_send and context.get('can_change'):
                found.append(L.post(reverse('core:user_invite', args=[person.pk]),
                                    gettext('Send invitation again') if standing.mail else gettext('Send invitation'),
                                    'send', labelled=True))
            if context.get('can_change'):
                found.append(L.link(view.url('edit', person.pk), gettext('Edit %(name)s') % {'name': person.username},
                                    'pencil', word=gettext('Edit')))
            return found

        rows = []
        for person in objects:
            said_cell, standing = invitation(person)
            rows.append(L.row(person.pk, {
                'username': L.cell(person.username, href=L.opens(view, context, person),
                                     strong=True, sub=[person.get_full_name()],
                                     chips=[L.chip('accent', gettext('Platform admin'))] if person.is_superuser else ()),
                'email': L.cell(person.email),
                'roles': L.cell(', '.join(str(group) for group in person.groups.all())),
                'status': L.cell(chip=L.chip('ok', gettext('Active')) if person.is_active
                                  else L.chip('neutral', gettext('Inactive'))),
                'invitation': said_cell,
                'signed_in': L.cell(when(person.last_login) if person.last_login else gettext('Never')),
            }, actions(person, standing)))
        return {
            'columns': [L.column('username', _('Username')), L.column('email', _('Email')),
                        L.column('roles', _('Roles')), L.column('status', _('Status')),
                        L.column('invitation', _('Invitation')), L.column('signed_in', _('Last sign-in'))],
            'rows': rows,
        }

    @classmethod
    def routes(cls, mount=None):
        return super().routes(mount) + [
            path(f'{cls.url_prefix}/<int:pk>/invite/', InviteView.as_view(resource=cls), name='user_invite')]

    @classmethod
    def form(cls, request, *args, **kwargs):
        return cls.form_class(*args, editor=request.user, **kwargs)

    # The person's page adds a tab, Sign-in: the mails that led to their password (0-G13).
    form_template = 'core/user_form.html'
    next_extras = frozenset({'account_mails', 'sign_ins'})
    mails_help = _('The invitations and password resets sent to this person, the newest first (at most 20). A reset that '
                   'the person did not ask for means that somebody knows the address.')

    sign_ins_help = _('Who signed in with this account, was refused or signed out, the newest first (at most 50), as long as '
                      'Platform settings › Sign-in keeps it. Wrong passwords from a browser that is new for the person can '
                      'be somebody else trying.')

    @classmethod
    def edit_extras(cls, request, person):
        """When a person signs in is about them: the platform admin alone sees it (0-G4), nobody who only edits accounts."""
        from .templatetags.accounts import mail_rows, sign_in_rows
        accountmail.sweep_before_reading()
        return {**super().edit_extras(request, person), 'account_mails': mail_rows(person),
                'sign_ins': sign_in_rows(person) if request.user.is_superuser else None}

    @classmethod
    def next_panels(cls, view, form, person, extra):
        """core/user_form.html in the new look: the Sign-in tab."""
        if person is None or person.pk is None:
            return []
        columns = [L.column('when', _('When')), L.column('kind', _('Kind')), L.column('to', _('To')),
                   L.column('by', _('Asked for by')), L.column('outcome', _('Outcome'))]
        rows = [L.row(mail['key'], {**{key: L.cell(mail[key]) for key in ('when', 'kind', 'to', 'by')},
                                    'outcome': L.cell(chip=L.chip('critical', mail['outcome'])) if mail['failed']
                                    else L.cell(mail['outcome'])}) for mail in extra['account_mails']]
        tries = extra['sign_ins']
        shown = [] if tries is None else [formpanels.heading(_('Sign-ins')), formpanels.help_text(cls.sign_ins_help),
            formpanels.table(_('Sign-ins'), [L.column('when', _('When')), L.column('what', _('What')),
                                             L.column('browser', _('Browser'))],
                             [L.row(row['key'], {'when': L.cell(row['when']), 'browser': L.cell(row['browser']),
                                                 'what': L.cell(chip=L.chip('critical', row['what'])) if row['bad']
                                                 else L.cell(row['what'])}) for row in tries]) if tries
            else formpanels.help_text(gettext('Nobody has tried to sign in with this account.'))]
        return [formpanels.panel('sign-in', _('Sign-in'), [*shown,
            formpanels.heading(_('Emails about the password')), formpanels.help_text(cls.mails_help),
            formpanels.table(_('Emails about the password'), columns, rows) if rows
            else formpanels.help_text(gettext('No email was sent to this person.'))])]

    @classmethod
    def snapshot(cls, user):
        """The account fields, and the language the form keeps on the profile (by its native name)."""
        fields = [name for name in tab_fields(UserForm.tabs) if name != 'language']
        values = audit.snapshot(user, fields, UserForm.Meta.labels)
        values[str(UserForm.base_fields['language'].label)] = dict(settings.LANGUAGES).get(account_language(user))
        return values

    @classmethod
    def after_save(cls, request, user, created):
        """A new person is invited: the link in the mail sets their first password (core.accountmail). The invitation
        is written here, as waiting, with the user; it is handed over to be sent once both are committed
        (after_commit). One without an address is created all the same, and the admin is told what that means; an
        edit sends nothing (the row offers the invitation)."""
        if not created:
            return
        if accountmail.cannot_invite(user) is None:
            user.queued_invitation = cls.invite(request, user)
        elif not user.email:
            messages.warning(request, _(
                'No invitation was sent: %(name)s has no email address. They cannot sign in until an address is added '
                'and the invitation sent.') % {'name': user.get_username()})

    @classmethod
    def after_commit(cls, request, user, created):
        mail = getattr(user, 'queued_invitation', None)
        if mail is not None:
            cls.send_off(request, mail)

    @classmethod
    def invite(cls, request, user):
        """Inside the caller's transaction: writes `user`'s invitation as waiting (accountmail.queue) and the activity
        log's row of it: who invited whom, when, to which address; never the link. Returns the mail, for `send_off`
        once the transaction has committed. Should it then not go out, the platform adds its own row
        (accountmail._close)."""
        mail = accountmail.queue(user, accountmail.INVITATION, by=request.user)
        audit.record(request.user, AuditLog.Action.INVITE, user, {accountmail.SENT_TO_LABEL: [None, mail.address]},
                     entity_type=cls.entity_type())
        return mail

    @classmethod
    def send_off(cls, request, mail):
        """After the commit, outside any lock: hands the waiting invitation to the mail worker and tells the admin
        where its outcome shows. The answer does not wait for the mail server."""
        if accountmail.hand_over(mail):
            messages.success(request, _('The invitation to %(address)s is being sent: this person’s row says whether '
                                        'it went out.') % {'address': mail.address})
        else:
            messages.error(request, _('The invitation to %(address)s was not sent: %(reason)s')
                           % {'address': mail.address, 'reason': _(accountmail.BUSY)})


def _records_said(row):
    return ngettext('A record can be dated at most %(days)s day back, and voided while it is no older. Older records stay as '
                    'they are.', 'A record can be dated at most %(days)s days back, and voided while it is no older. Older '
                    'records stay as they are.', row.correction_window_days) % {'days': row.correction_window_days}


def _unknown_end_said(row):
    return ngettext('A medicine withdrawal whose end is unknown holds the fish for %(days)s day after the course’s last day '
                    'and for at least %(degrees)s degree-days; after that the course is listed as unresolved on the Treatments page.',
                    'A medicine withdrawal whose end is unknown holds the fish for %(days)s days after the course’s last day '
                    'and for at least %(degrees)s degree-days; after that the course is listed as unresolved on the Treatments page.',
                    row.unknown_withdrawal_days) % {'days': row.unknown_withdrawal_days,
                                                       'degrees': row.minimum_withdrawal_degree_days}


class PlatformSettingsResource(Resource):
    """The platform owner's settings, one row: changed, never added or deleted (Platform settings: Edit is the platform
    owner's right). Every change is logged with its old and new value."""

    model = PlatformSettings
    form_class = PlatformSettingsForm
    name, plural = _('platform settings'), _('platform settings')
    url_prefix = 'administration/platform-settings'
    namespace = 'core'
    actions = ('change',)
    list_template = 'core/platform_settings.html'
    icon = 'settings'
    # How long an unknown withdrawal end holds fish is a rule a medicine withdrawal is worked out from: its change goes
    # through the withdrawal guard, which asks before it frees fish held today (the owner's decision of 17.11.2026).
    question_template, question_field = 'farm/_withdrawal_change.html', 'withdrawal_ack'

    @classmethod
    def edited(cls, request, record, write, seen):
        from farm.health import withdrawal
        return withdrawal.guarded_ceiling(request.user, write, seen)

    # What the page says of a tab before and after its settings: (before, after(row)).
    NOTES = {
        'records': (_('The rules every daily record follows. Every change is in the activity log with its old and new value.'),
                    lambda row: [_records_said(row), _unknown_end_said(row)]),
        'degree_days': (_('How a day’s water temperature counts for a medicine withdrawal and a purging fast. A change goes '
                          'through the withdrawal question when it would move a withdrawal.'), lambda row: []),
        'sign_in': (_('What happens after wrong passwords, and how long it is kept who signed in.'), lambda row: []),
    }

    @classmethod
    def filter_list(cls, request, objects):
        """The page shows every setting: the parts of the one row's read page (core.readable), each with its notes."""
        found = []
        for row in objects:
            for part in readable.parts(cls, request, row):
                before, after = cls.NOTES.get(part['key'], ('', lambda row: []))
                found.append({**part, 'blocks': [*([{'text': before}] if before else []), *part['blocks'],
                                                 *({'text': text} for text in after(row))]})
        return objects, {'parts': found}

