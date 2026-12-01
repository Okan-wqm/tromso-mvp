"""HR's dialogs in the new look (core/dialogs.py): a leave request's Approve and Reject, opened as a page and drawn by the
record-form island from the same view and address as the classic dialog: what it asks (hr/_leave_decision.html, the very
partial the classic dialog includes: the request, and for an approval the person's planned shifts in it), the note
(hr.forms.leave.LeaveDecisionForm), Cancel, and Approve or Reject. Served under HR and again under Production › Team."""
from django.utils.translation import gettext_lazy as _

from core.dialogs import props, register, said


@register('hr/leave_approve.html', 'hr/leave_reject.html')
def decision(request, context):
    return props(request, context, said(request, 'hr/_leave_decision.html', context),
                 submit=_('Approve') if context['decision'] == 'approve' else _('Reject'))
