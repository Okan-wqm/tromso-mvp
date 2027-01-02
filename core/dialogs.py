"""Dialogs in the new look, for every app: a dialog that is not a tab's form (a stock operation, a feeding, a void, a
task's completion, a leave decision, an experiment's start) opened as a page and drawn by the record-form island
(core.formprops.dialog_props) from the same form, view, address and context as the classic dialog, behind the new look
(core.ui.is_next). A request for the classic dialog (X-Modal) keeps it: the island's module could not run inside a fetched
dialog. In the new look no link opens the classic dialog (frontend/components.ts), so a dialog's link opens this page.

`page(request, template, context, refused=False)` is what a view calls where it rendered its classic dialog's template:
the classic template in the classic look, else the island with the props of the template's builder. An app registers a
builder for its dialog's template in its own `dialogs.py` (`@register('tasks/task_action.html')`), found at start
(CoreConfig.ready: every app's `dialogs` module is imported), so a view never depends on importing it. A builder returns
the island's props, or None where the island cannot draw the dialog whole (a state the classic dialog says with no form):
then the classic template is drawn, as before. A form or rows with a widget the island does not draw keep the classic
dialog before any builder is asked (`drawable`, one check for all).

What a dialog says before its fields is rendered by the very partial its classic template includes and read as the
island's blocks (`said`, core.formpanels.blocks_of), so its words have one source. A refused save (422) is drawn again with
the server's reasons on their fields; the withdrawal guard's question is core.formpanels.question; the acknowledgement
boxes a service asks for (`form.ack_fields`) are drawn last, next to the submit, and only once the classic dialog shows
them (`form.shown_acks`)."""
from django.core.exceptions import ImproperlyConfigured
from django.template.loader import render_to_string
from django.utils.translation import gettext_lazy as _

from . import formpanels
from .crud import is_modal, render_page
from .formprops import DRAWN, dialog_props
from .ui import is_next

# {classic dialog template: builder(request, context) -> the island's props or None}
BUILDERS = {}


def register(*templates):
    """Registers a builder for the classic dialogs `templates`; one builder a template."""
    def add(builder):
        for template in templates:
            if template in BUILDERS:
                raise ImproperlyConfigured(f'{template} has a dialog builder already: {BUILDERS[template].__module__}')
            BUILDERS[template] = builder
        return builder
    return add


def page(request, template, context, refused=False):
    """The dialog `template` with `context`: classic, or the island in the new look; `refused`: the 422 of a save refused."""
    builder = BUILDERS.get(template)
    # one check for every builder: a field of a kind the island does not draw keeps the classic dialog, never an error
    drawn = builder is not None and is_next(request) and not is_modal(request) and drawable(context.get('form'),
                                                                                           context.get('rows'))
    props = builder(request, context) if drawn else None
    if props is not None:
        response = render_page(request, 'crud/dialog_next.html', {**context, 'props': props})
    else:
        response = render_page(request, template, context)
    if refused:
        response.status_code = 422
    return response


def said(request, partial, context):
    """The blocks of a classic partial rendered with the dialog's context."""
    return formpanels.blocks_of(render_to_string(partial, context, request=request))


def unshown_acks(form):
    """The acknowledgement boxes the classic dialog does not show yet (asked for by the service, or ticked: shown_acks)."""
    shown = {bound.name for bound in getattr(form, 'shown_acks', ())}
    return [name for name in getattr(form, 'ack_fields', ()) if name in form.fields and name not in shown]


def drawable(*forms):
    """Whether the island draws every field of `forms` (a form, a formset's rows and its empty row): a widget of a kind it
    does not draw keeps the classic dialog, never a server error."""
    from django.forms import BaseFormSet

    from .formpayload import UnknownWidget, kind_of
    each = [one for form in forms if form is not None
            for one in ((*form.forms, form.empty_form) if isinstance(form, BaseFormSet) else (form,))]
    try:
        return all(kind_of(bound.field.widget) in DRAWN for one in each for bound in one)
    except UnknownWidget:
        return False


def rows_grid(rows, *, legend, add):
    """A dialog's rows posted with its form (a transfer's units, a new batch's units: the classic farm/_input_row.html, a
    row's shown fields under their labels) as core.formpanels.grid draws them, the list's name in sight above them as the
    classic dialog's legend; a row of more than MANY fields (a delivery's line) with each field under its name, as there."""
    shown = [bound.name for bound in rows.empty_form.visible_fields()]
    return formpanels.grid(rows, [rows.empty_form[name].label for name in shown], lambda row: [[row[name]] for name in shown],
                           legend=legend, empty_text='', add=add, caption=True, labelled=len(shown) > formpanels.MANY)


def props(request, context, intro=(), *, submit=None, cancel_label=None, fieldsets=None, danger=False, grid=None,
          leave_out=(), last=(), submit_disabled=False, after=(), again=None):
    """The island's props of the dialog in `context` (its `form`, `heading` and `back_url`): posted to the page's own
    address, `submit` its button's word (the heading by default), `cancel_label` the way back's word (Cancel by default),
    `intro` its blocks before the fields, `after` its blocks after them (what the fields will do: Move device's landing);
    the boxes a service asks for drawn last, once the classic dialog shows them; `again` the save that goes on with the next
    one (core.formprops.again)."""
    form = context['form']
    return dialog_props(request, form, action=request.get_full_path(), submit=submit or context['heading'],
                        cancel=context['back_url'], cancel_label=cancel_label, intro=intro, fieldsets=fieldsets,
                        leave_out=[*unshown_acks(form), *leave_out],
                        question=formpanels.question(getattr(form, 'withdrawal_change', None)), danger=danger, grid=grid,
                        last=[*last, *getattr(form, 'ack_fields', ())], submit_disabled=submit_disabled, after=after,
                        again=again)


def voiding(partial, submit=_('Void')):
    """The builder of a void: what is voided (`partial`, the classic dialog's own entry), the reason, and `submit` as the
    danger button."""
    def build(request, context):
        return props(request, context, said(request, partial, context), submit=submit, danger=True)
    return build
