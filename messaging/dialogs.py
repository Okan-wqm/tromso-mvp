"""Messages' dialogs in the new look (core/dialogs.py): New message, New channel, Rename channel, and the two questions asked before a
change the person cannot take back alone (Leave channel, Delete message), each opened as a page and drawn by the
record-form island from the same form, view and address as the classic dialog. A question has no field: the island posts
an empty form, as the classic dialog's form is, a deleted message's words are set apart as a notice, and a refusal
(the last owner leaving) is said as the form's error. New
message with nobody else who can use Messages keeps the classic page: it says so, with nothing to send."""
from django import forms
from django.utils.translation import gettext_lazy as _

from core import formpanels
from core.dialogs import props, register


@register('messaging/start.html')
def start(request, context):
    if not context['form'].fields['person'].queryset.exists():
        return None
    return props(request, context, submit=_('Open conversation'))


@register('messaging/channel_form.html')
def channel(request, context):
    return props(request, context, submit=_('Create channel'))


@register('messaging/rename.html')
def rename(request, context):
    return props(request, context, submit=_('Save'))


def _said(text):
    """A sentence of the question as a help block."""
    return [{'kind': 'help', 'text': str(text)}] if str(text or '').strip() else []


@register('messaging/confirm.html')
def confirm(request, context):
    form = forms.Form({})
    form.is_valid()
    if context.get('error'):
        form.add_error(None, context['error'])
    # the message quoted is set apart from the dialog's own words (the classic dialog's blockquote): a notice of its own
    quote = context.get('quote')
    intro = [*_said(context['question']), *([formpanels.notice(quote)] if quote else []), *_said(context['detail'])]
    return props(request, {**context, 'form': form}, intro, submit=context['action_label'],
                 danger=bool(context.get('danger')))
