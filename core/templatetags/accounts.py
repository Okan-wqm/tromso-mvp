"""`{{ person|invitation }}`: where a person stands with their invitation, for their row on the users tab
(core.accountmail.standing); `{{ standing|invitation_said }}`: what the row says of it (`said`), the one source of its words
for the classic row (core/_invitation.html) and the new look's (core.resources.UserResource.list_rows)."""
from django import template
from django.utils.translation import gettext as _

from .. import accountmail

register = template.Library()


@register.filter
def invitation(user):
    return accountmail.standing(user)


@register.filter
def invitation_said(standing):
    return said(standing)


def said(standing):
    """{'chip': the words of a chip ('Invitation not sent') or '', 'text': the sentence}: where a person stands with their
    invitation, its moments on the company's clock (dd.mm.yyyy HH:MM)."""
    from ..formprops import when
    Standing, mail = accountmail.Standing, standing.mail
    state = standing.state
    if state == Standing.PASSWORD_SET:
        if standing.link_erased:
            text = _('Password set %(when)s through the link sent to an address that was erased on request, which is not '
                     'this account’s address now.') % {'when': when(standing.set_at)}
        elif standing.link_address:
            text = _('Password set %(when)s through the link sent to %(address)s, which is not this account’s address '
                     'now.') % {'when': when(standing.set_at), 'address': standing.link_address}
        elif standing.set_at:
            text = _('Password set %(when)s through an emailed link.') % {'when': when(standing.set_at)}
        else:
            text = _('Password set')
        if standing.changed_at:
            changed = _('Changed by the person %(when)s.') % {'when': when(standing.changed_at)}
            text = f'{text} {changed}' if standing.set_at else changed
        return {'chip': '', 'text': text}
    if state == Standing.INACTIVE:
        return {'chip': '', 'text': _('Not invited: the account is inactive.')}
    if state == Standing.NO_ADDRESS:
        return {'chip': '', 'text': _('Not invited: no email address. Add one, then send the invitation.')}
    if state == Standing.NOT_INVITED:
        return {'chip': '', 'text': _('Not invited yet.')}
    if state == Standing.SENDING:
        return {'chip': '', 'text': _('The invitation to %(address)s is being sent (%(when)s).')
                % {'address': mail.address, 'when': when(mail.created_at)}}
    if state == Standing.NOT_SENT:
        if standing.mail_erased:
            why = _('%(when)s, to an address that was erased on request: %(reason)s') % {
                'when': when(mail.created_at), 'reason': standing.reason}
        else:
            why = _('%(when)s, to %(address)s: %(reason)s') % {
                'when': when(mail.created_at), 'address': mail.address, 'reason': standing.reason}
        return {'chip': _('Invitation not sent'), 'text': why}
    if state == Standing.EXPIRED:
        return {'chip': '', 'text': _('Invitation sent %(when)s to %(address)s; its link has expired.')
                % {'when': when(mail.sent_at), 'address': mail.address}}
    if state == Standing.ADDRESS_CHANGED and standing.mail_erased:
        return {'chip': '', 'text': _('Invitation sent %(when)s to an address that was erased on request; the address has '
                                      'changed since, so its link no longer works.') % {'when': when(mail.sent_at)}}
    if state == Standing.ADDRESS_CHANGED:
        return {'chip': '', 'text': _('Invitation sent %(when)s to %(address)s; the address has changed since, so its link '
                                      'no longer works.') % {'when': when(mail.sent_at), 'address': mail.address}}
    return {'chip': '', 'text': _('Invitation sent %(when)s to %(address)s. Password not set yet.')
            % {'when': when(mail.sent_at), 'address': mail.address}}


MAILS_SHOWN = 20


def mail_rows(person):
    """The account e-mails of a person as their page lists them, newest first (at most MAILS_SHOWN): each {'key', 'when',
    'kind', 'to', 'by', 'outcome', 'failed'} in words. A reset is asked for by whoever is at the sign-in page: it leaves no
    row in the activity log, which anybody outside could then fill (0-G13), so it is seen here."""
    from ..formprops import when
    rows = []
    for mail in person.account_mails.select_related('requested_by')[:MAILS_SHOWN]:
        became = accountmail.state(mail)
        rows.append({
            'key': mail.pk, 'when': when(mail.created_at), 'kind': str(mail.get_kind_display()),
            'to': _('Erased on request') if mail.address == accountmail.ERASED_ADDRESS else mail.address,
            'by': mail.requested_by.get_username() if mail.requested_by else (
                _('Someone at the sign-in page') if mail.kind == accountmail.RESET else '—'),
            'outcome': _('Sent %(when)s') % {'when': when(mail.sent_at)} if became == accountmail.SENT
            else _('Not sent: %(reason)s') % {'reason': accountmail.shown_reason(mail)} if became == accountmail.FAILED
            else _('Being sent'),
            'failed': became == accountmail.FAILED})
    return rows


SIGN_INS_SHOWN = 50


def sign_in_rows(person):
    """The person's sign-ins, refused tries and sign-outs as their page lists them to the platform admin, newest first (at
    most SIGN_INS_SHOWN; core.signin, 0-G4): each {'key', 'when', 'what', 'browser', 'bad'} in words."""
    from ..formprops import when
    from ..models import SignIn
    kinds = SignIn.Kind
    rows = []
    for row in person.sign_ins.all()[:SIGN_INS_SHOWN]:
        tried = row.kind in (kinds.IN, kinds.REFUSED, kinds.HELD)
        rows.append({'key': row.pk, 'when': when(row.at), 'what': str(row.get_kind_display()),
                     'browser': (_('Used by the person before') if row.browser else _('New for the person')) if tried else '—',
                     'bad': row.kind in (kinds.REFUSED, kinds.HELD)})
    return rows
