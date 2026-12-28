"""HR's dialogs in the new look (core/dialogs.py): a leave request's Approve, Reject and Cancel, opened as a page and drawn by the
record-form island from the same view and address as the classic dialog: what it asks (hr/_leave_decision.html, the very
partial the classic dialog includes: the request, and for an approval the person's planned shifts in it), the note
(hr.forms.leave.LeaveDecisionForm; none for a cancellation), the way back, and Approve, Reject or Cancel. Served under HR and again under Production › Team."""
from django.utils.translation import gettext_lazy as _

from core.dialogs import props, register, said


SUBMIT = {'approve': _('Approve'), 'reject': _('Reject'), 'cancel': _('Cancel the request')}


@register('hr/leave_approve.html', 'hr/leave_reject.html', 'hr/leave_cancel.html')
def decision(request, context):
    return props(request, context, said(request, 'hr/_leave_decision.html', context),
                 submit=SUBMIT[context['decision']],
                 **({'danger': True, 'cancel_label': _('Back')} if context['decision'] == 'cancel' else {}))
