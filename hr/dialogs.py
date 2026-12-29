"""HR's dialogs in the new look (core/dialogs.py): a leave request's Approve, Reject and Cancel, opened as a page and drawn by the
record-form island from the same view and address as the classic dialog: what it asks (hr/_leave_decision.html, the very
partial the classic dialog includes: the request, and for an approval the person's planned shifts in it), the note
(hr.forms.leave.LeaveDecisionForm; none for a cancellation), the way back, and Approve, Reject or Cancel. Served under HR and again under Production › Team.
And Add Norway's public holidays: the year and a tick a day (hr.forms.scheduling.NorwayHolidaysForm); and Copy the plan of a
week: the week it goes to, a tick a person, and what the rules say of the plan it would make (hr.forms.roster.CopyWeekForm).
And the time a person gives for a forgotten clock-out, and the lead's closing with it (hr.forms.attendance)."""
from django.utils.translation import gettext_lazy as _

from core import formpanels, listprops as L
from core.dialogs import props, register, said


SUBMIT = {'approve': _('Approve'), 'reject': _('Reject'), 'cancel': _('Cancel the request')}


@register('hr/leave_approve.html', 'hr/leave_reject.html', 'hr/leave_cancel.html')
def decision(request, context):
    return props(request, context, said(request, 'hr/_leave_decision.html', context),
                 submit=SUBMIT[context['decision']],
                 **({'danger': True, 'cancel_label': _('Back')} if context['decision'] == 'cancel' else {}))


@register('hr/holiday_norway.html')
def norway_holidays(request, context):
    offered = context['form'].offered
    return props(request, context, said(request, 'hr/_holiday_norway_intro.html', context), submit=_('Add the ticked days'),
                 leave_out=() if offered else ['days'], submit_disabled=not offered)


@register('hr/roster_copy.html')
def copy_week(request, context):
    """What the rules say of each person's copied days after the ticks, as the classic dialog's table: a person the rules
    stop first, in a polite live region another week's answer fills."""
    form = context['form']
    said_of = [L.row(row.employee.pk, {
        'person': L.cell(row.employee.full_name, strong=True, sub=[_('Not ticked: this stops the copy')] if row.blocks else []),
        'says': L.cell(sub=sentences)}) for row, sentences in form.marked()]
    marked = formpanels.table(_('What the rules say of the copied days'), [
        L.column('person', _('Employee')), L.column('says', _('What the marks say'))], said_of, caption=True) if said_of else None
    return props(request, context, said(request, 'hr/_roster_copy_intro.html', context), submit=_('Copy the plan'),
                 leave_out=() if form.offered else ['people'], submit_disabled=not form.offered, after=[marked])


@register('hr/clock_out_given.html')
def clock_out_given(request, context):
    return props(request, context, said(request, 'hr/_clock_out_given.html', context))
