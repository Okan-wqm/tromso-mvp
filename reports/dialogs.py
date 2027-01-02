"""Regulatory reports' dialogs in the new look (core/dialogs.py): Close without filing (a report owed that will not be
filed, with the reason), Record as done (a duty outside this system, its day and receipt) and Mattilsynet told (a notice of a
health event, reports/notice.py), each opened as a page and
drawn by the record-form island from the same form, view and address as the classic dialog, with what the classic dialog
asks first read from the very partial it includes (reports/_close_intro.html, _duty_intro.html). Its button is the
danger one and says what it does: "Close it" was Turkish "Kapat", the word of the dialog's own × beside it."""
from django.utils.translation import gettext_lazy as _

from core.dialogs import props, register, said


@register('reports/close_due.html')
def close(request, context):
    return props(request, context, said(request, 'reports/_close_intro.html', context), submit=_('Close without filing'), danger=True)


@register('reports/duty_done.html')
def duty_done(request, context):
    return props(request, context, said(request, 'reports/_duty_intro.html', context), submit=_('Record as done'))


@register('reports/notice.html')
def notice(request, context):
    return props(request, context, said(request, 'reports/_notice_intro.html', context), submit=_('Record that Mattilsynet was told'))
