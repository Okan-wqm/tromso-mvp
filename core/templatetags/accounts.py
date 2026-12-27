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
