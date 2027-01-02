"""The props of the new look's record form and delete confirmation (islands `record-form` and `confirm-delete`,
frontend/islands/pages/RecordForm.tsx and ConfirmDelete.tsx), drawn behind `?ui=next` by the one CRUD layer
(core.crud.FormView.page, DeleteView.get): the form as core.formpayload gives it, and the page's own words, each the old
page's msgid (crud/form.html, crud/confirm_delete.html), so the new page says nothing the old one did not.

A form is drawn by the island only when the island can draw the whole page (`drawable`): its page is the shared
crud/form.html or a template of its own whose panels the tab words for the island (Resource.next_panels,
core/formpanels.py), the question a save may ask first is one the island draws, every other context of the page is drawn,
and every widget kind, the rows' too, is one the island draws. Any other form keeps its classic page in the new look too,
and says so to nobody: it is simply the old page. A request for a dialog (X-Modal) keeps the classic dialog: the island's
module would not run inside a fetched dialog."""
from django.utils import formats, timezone
from django.utils.html import strip_tags
from django.utils.translation import gettext as _

from .formpayload import UnknownWidget, arrange, delete_payload, form_payload, kind_of, wrong
from .text import capfirst


def when(moment):
    """A moment as the activity log says it: dd.mm.yyyy HH:MM on the company's clock."""
    from .dates import company_zone
    return formats.date_format(timezone.localtime(moment, company_zone()), 'DATETIME_FORMAT')


def by(name):
    """'by <strong>name</strong>' of the activity log, as its words around the name: no markup crosses to an island."""
    before, _sep, after = _('by <strong>%(name)s</strong>').partition('<strong>%(name)s</strong>')
    return {'before': strip_tags(before).strip(), 'name': name, 'after': strip_tags(after).strip()}


# The name of the save that goes on with the next one (`again`).
AGAIN = '_again'

# The widget kinds frontend/islands/pages/RecordForm.tsx draws.
DRAWN = {'hidden', 'unshown', 'text', 'email', 'url', 'number', 'password', 'textarea', 'day', 'moment', 'time',
         'select', 'multiselect', 'checks', 'radio', 'checkbox', 'file', 'output', 'matrix', 'links', 'acknowledge'}


# What the island draws of a page's own context besides the form: the tab to open after a draft refresh or a refused
# list, and the question a refused save asks (the guard's change, and the template the classic page asks it with).
DRAWN_EXTRAS = {'open_tab', 'withdrawal_change', 'question_template'}


def drawable(resource, form, extra=(), panels=()):
    """Whether the record-form island can draw this tab's form page, whole: its own template's panels worded (`panels`,
    Resource.next_panels: None for a template not ported), no question the page asks before a save but one the island
    draws (core.formpanels.QUESTIONS: the withdrawal guard's box and its text), no other context of the page's own
    (`extra`'s keys besides DRAWN_EXTRAS, the formsets of its row lists and the tab's `next_extras`), and every field's
    kind drawn, the rows' fields too. Anything else keeps the classic page; an unknown widget too, never a server error."""
    from django.forms import BaseForm, BaseFormSet

    from .formpanels import QUESTIONS
    if panels is None or resource.question_template and resource.question_template not in QUESTIONS:
        return False
    if set(extra) - DRAWN_EXTRAS - {rows.key for rows in resource.row_lists} - set(resource.next_extras):
        return False
    # the page's other forms too: a list's rows, a grid's, the fields of a form of its own (an experiment's pool)
    forms = [form, *(each for value in dict(extra).values() if isinstance(value, BaseFormSet)
                     for each in [*value.forms, value.empty_form]),
             *(value for value in dict(extra).values() if isinstance(value, BaseForm))]
    try:
        return all(kind_of(bound.field.widget) in DRAWN for each in forms for bound in each)
    except UnknownWidget:
        return False


def drafted(request, form):
    """The field of `form` whose change asked for the draft refresh a POST is (its marker's value, TabbedForm.refresh_on),
    or None: none for another POST, and none for a marker that names no field of the form (a button's own draft, an
    experiment's Add factor)."""
    from .crud import DRAFT
    name = request.POST.get(DRAFT) if request.method == 'POST' else None
    return name if name and name in {bound.html_name for bound in form} else None


def record_form_props(request, form, *, action, name, obj, list_url, delete_url, history, history_url, open_tab='',
                      panels=(), question=None, after=(), again=None):
    """Everything the record-form island draws: the form, its submit and cancel, the question a refused save asks
    (core.formpanels.question), the panels the tab's own template adds (core.formpanels), what it says after the fields
    (`after`, said only then), the History tab, the delete link, and the save that goes on with the next one (`again`). A new
    record's tabs follow one another on one page (`flow`), so what must be answered is never on a tab nobody opened."""
    props = _form_props(request, form, action=action, name=name, obj=obj, list_url=list_url, delete_url=delete_url, history=history,
                        history_url=history_url, open_tab=open_tab, panels=panels, question=question, after=after)
    if again:
        props['again'] = again
    return _asked(props, flow=obj is None and len(props['form']['tabs']) > 1 and all(panel['tab'] for panel in props['panels']))


def _asked(props, flow=False):
    """The props with their form as it asks (core.formpayload.arrange: what is rare folded, what is optional said once) and,
    over a refused one, how many things are to be put right and where (core.formpayload.wrong)."""
    form = props['form']
    arrange(form['tabs'], flow)
    if flow:
        props['flow'] = True
    fields = [(field, '') for tab in form['tabs'] for fieldset in tab['fieldsets'] for field in fieldset['fields']]
    grid = props.get('grid')
    for number, row in enumerate(grid['rows'] if grid else (), 1):
        fields += [(field, row['head'] or _('Row %(number)s') % {'number': number}) for cell in row['cells'] for field in cell]
    fields += [(field, '') for field in props.get('last') or ()]
    found = wrong(fields, len(form['errors']) + sum(len(row['errors']) for row in (grid['rows'] if grid else ())))
    if found:
        props['wrong'] = found
    return props


def again(label, value='1'):
    """The second save of a form that is one of a round: it saves and goes on to the next (`_again`; its value says which)."""
    return {'name': AGAIN, 'value': str(value), 'label': str(label)}


def _form_props(request, form, *, action, name, obj, list_url, delete_url, history, history_url, open_tab='', panels=(),
                question=None, after=()):
    from django.middleware.csrf import get_token

    return {
        'form': form_payload(form, action=action),
        'csrfToken': get_token(request),
        'submit': (_('Save %(name)s') % {'name': name}) if obj is not None else (_('Create %(name)s') % {'name': name}),
        'cancel': {'href': list_url, 'label': _('Cancel')},
        'optional': _('optional'),
        'about': _('More about this'),          # the press that shows the rest of a field's long help
        'tabsLabel': _('%(kind)s form sections') % {'kind': capfirst(str(name))},
        'hasErrors': _('(has errors)'),
        'openTab': open_tab or None,     # the tab of the field whose change asked for a draft refresh, or of a refused list
        # that field: it has the focus again on the page drawn from the draft (said only then: the recorded fixtures of
        # every other page are unchanged)
        **({'focus': drafted(request, form)} if drafted(request, form) else {}),
        'question': question,
        'panels': list(panels),
        **({'after': list(after)} if after else {}),
        'delete': {'href': delete_url, 'label': _('Delete %(name)s') % {'name': name}} if delete_url else None,
        'history': None if obj is None else {
            'label': _('History'),
            'intro': _('The latest changes to this %(name)s.') % {'name': name},
            'link': {'href': history_url, 'label': _('See all in the activity log')} if history_url else None,
            'empty': _('No changes to show.'), 'critical': _('Critical'), 'empty_value': _('empty'),
            'entries': [{'key': str(entry.pk), 'action': str(entry.get_action_display()),
                         'critical': entry.severity == 'critical', 'by': by(entry.recorder), 'when': when(entry.created_at),
                         'changes': [{'label': str(label), 'old': None if entry.action in ('create', 'void', 'invite', 'password')
                                      else (str(old) if old else None), 'new': str(new) if new else None}
                                     for label, old, new in entry.shown_changes()]}
                        for entry in history]},
        # said, as an alert, when Esc stopped a save of the page's forms (its own and every form of its panels): it may have
        # reached the server (a create's key records it once; an edit's own earlier save is recognised: core.crud)
        'stopped': _('The save was stopped; it may already be recorded: check the list before saving again.'),
    }


def confirm_delete_props(request, obj, plan, *, name, action, cancel, losing=()):
    from django.middleware.csrf import get_token
    return {**delete_payload(obj, plan, name, action=action, cancel=cancel, losing=losing), 'csrfToken': get_token(request)}


def dialog_props(request, form, *, action, submit, cancel, intro=(), fieldsets=None, leave_out=(), question=None,
                 danger=False, grid=None, last=(), cancel_label=None, submit_disabled=False, after=(), again=None):
    """The record-form island's props of a dialog that is not a tab's form (a feeding, a treatment, a void: the classic
    dialog opened as a page in the new look): the form as core.formpayload gives it, posted to `action`, `submit` its
    button's word (the dialog's heading: Record feeding, Void), `cancel` the way back, `intro` the blocks the dialog says
    before its fields (core.formpanels.blocks_of over the classic partial), the withdrawal guard's `question`, `danger`
    for a submit that undoes (Void). `fieldsets`: its groups (core.crud.Fieldset) in the order they are
    asked, the fields no group names last; `leave_out`: the fields the classic dialog does not show now (a box not asked for yet), never
    sent; `grid`: the dialog's rows posted with its form (core.formpanels.grid: a transfer's units); `last`: the fields
    drawn after the rows, next to the submit (the boxes that go on past a check's warnings, as the classic dialog's);
    `cancel_label`: the way back's word where the classic dialog says another than Cancel (a task's Back);
    `submit_disabled`: the submit switched off, as the classic dialog's (Start while the design has errors); `after`: the
    blocks after the fields and rows, before the submit (what the fields will do: Move device's landing), in a polite
    live region a draft's answer fills; `again`: the save that goes on with the next one (`again()`)."""
    props = _form_props(request, form, action=action, name='', obj=None, list_url=cancel, delete_url='', history=(),
                        history_url='', question=question)
    gone, ending = set(leave_out), []
    for tab in props['form']['tabs']:
        for fieldset in tab['fieldsets']:
            ending += [field for field in fieldset['fields'] if field['name'] in last and field['name'] not in gone]
        gone |= {field['name'] for field in ending}
        fields = [field for fieldset in tab['fieldsets'] for field in fieldset['fields'] if field['name'] not in gone]
        if fieldsets:
            by_name = {field['name']: field for field in fields}
            grouped = [{'label': str(group.label), 'help': None, **({'rare': True} if group.rare else {}),
                        'fields': [by_name.pop(name) for name in group.names if name in by_name]} for group in fieldsets]
            left = [field for field in fields if field['name'] in by_name]
            tab['fieldsets'] = [each for each in grouped if each['fields']] + (
                [{'label': '', 'help': None, 'fields': left}] if left else [])
        else:
            for fieldset in tab['fieldsets']:
                fieldset['fields'] = [field for field in fieldset['fields'] if field['name'] not in gone]
    if cancel_label:
        props['cancel']['label'] = str(cancel_label)
    props.update(submit=str(submit), tabsLabel=str(submit), intro=[block for block in intro if block], danger=bool(danger),
                 grid=grid, last=ending, after=[block for block in after if block],
                 **({'submitDisabled': True} if submit_disabled else {}), **({'again': again} if again else {}))
    return _asked(props)
