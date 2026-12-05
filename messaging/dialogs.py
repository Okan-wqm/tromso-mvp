"""Messages' dialogs in the new look (core/dialogs.py): New message, New channel, and the two questions asked before a
change the person cannot take back alone (Leave channel, Delete message), each opened as a page and drawn by the
record-form island from the same form, view and address as the classic dialog. A question has no field: the island posts
an empty form, as the classic dialog's form is, and a refusal (the last owner leaving) is said as the form's error. New
message with nobody else who can use Messages keeps the classic page: it says so, with nothing to send."""
from django import forms
from django.utils.translation import gettext_lazy as _

from core.dialogs import props, register


@register('messaging/start.html')
def start(request, context):
    if not context['form'].fields['person'].queryset.exists():
        return None
    return props(request, context, submit=_('Open conversation'))


@register('messaging/channel_form.html')
def channel(request, context):
    return props(request, context, submit=_('Create channel'))


def _said(text):
    """A sentence of the question as a help block; a message quoted line by line, as the classic dialog breaks it."""
    return [{'kind': 'help', 'text': line} for line in str(text or '').splitlines() if line.strip()]


@register('messaging/confirm.html')
def confirm(request, context):
    form = forms.Form({})
    form.is_valid()
    if context.get('error'):
        form.add_error(None, context['error'])
    intro = [*_said(context['question']), *_said(context.get('quote')), *_said(context['detail'])]
    return props(request, {**context, 'form': form}, intro, submit=context['action_label'],
                 danger=bool(context.get('danger')))
