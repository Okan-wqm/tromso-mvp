"""Tasks' dialogs in the new look (core/dialogs.py): a task's Complete and Cancel, opened as a page and drawn by the
record-form island from the same form, view and address as the classic dialog: the question and the task's place and due
day (tasks/_action_intro.html, the very partial the classic dialog includes), the one field, Back, and the submit (Cancel
task as the danger button)."""
from django.utils.translation import gettext_lazy as _

from core.dialogs import props, register, said


@register('tasks/task_action.html')
def action(request, context):
    return props(request, context, said(request, 'tasks/_action_intro.html', context), submit=context['submit'],
                 cancel_label=_('Back'), danger=context['danger'])
