"""The form layer of the new pages (`?ui=next`): a Django form as the JSON its page's island draws.

Nothing here decides anything about a form. The payload is what Django's own form renderer is handed for the old page
(BoundField, Widget.get_context: the field's label, help, required, errors, the widget's formatted value, its attributes
with the server's min/max/step and maxlength, its options with the selected ones), projected to JSON. So the server
stays the only validator (frontend decision 4): the island shows the errors of the payload, posts the same field names
to the same address, and the next answer is a payload again (with the errors) or the redirect of a save.

Every widget a form of the project uses has a `kind` the island knows how to draw (KINDS, most specific class first). A
widget of another class is refused (UnknownWidget), never drawn as a guess: core/tests_formpayload.py builds the form of
every tab (core.crud.Resource.registry) and fails on one, so a new widget cannot reach a new page undrawn.

A value the payload carries is a string, a number, a boolean, None, or a list or dict of those: a lazy translation is
said in the request's language, a model choice by its key; anything else is refused (UnsafeValue) instead of being
turned into a string nobody checked."""
import re
import uuid
from html.parser import HTMLParser

from django import forms
from django.core.exceptions import NON_FIELD_ERRORS, ImproperlyConfigured
from django.forms.models import ModelChoiceIteratorValue
from django.utils.functional import Promise
from django.utils.safestring import SafeData
from django.utils.translation import gettext, ngettext, pgettext

from . import asking, navigation
from .confirmed import confirmation
from .widgets import DayInput, DependentSelect, MomentInput, Output


class UnknownWidget(TypeError):
    pass


class UnsafeValue(TypeError):
    pass


def _kinds():
    """(widget class, kind), most specific first. Imported late: the apps' widgets import core."""
    from experiments.forms import BookableSelect
    from farm.forms.stock import AcknowledgeInput, Unshown
    from knowledge.forms.document import DocumentFileInput
    from monitoring.forms import CardDesignerWidget

    from .forms import PermissionMatrix
    from .links import LinkListWidget
    return [
        (Unshown, 'unshown'),                    # carried, drawn by the page's own question (farm/_withdrawal_change.html)
        (forms.MultipleHiddenInput, 'hidden_multiple'),   # one input per value: not drawn by the island (formprops.DRAWN)
        (forms.HiddenInput, 'hidden'),
        (AcknowledgeInput, 'acknowledge'),       # the box that goes on past handling warnings (its value: their fingerprint)
        (PermissionMatrix, 'matrix'),            # a role's rights, area by action
        (LinkListWidget, 'links'),               # a record's links with their details (core.links)
        (CardDesignerWidget, 'designer'),        # a card template's layout (frontend/designer.ts)
        (DocumentFileInput, 'file'),
        (forms.ClearableFileInput, 'file'),
        (forms.FileInput, 'file'),
        (Output, 'output'),                      # a value worked out, never typed
        (DayInput, 'day'),                       # dd.mm.yyyy (frontend/date-input.ts)
        (MomentInput, 'moment'),                 # dd.mm.yyyy HH:MM
        (forms.TimeInput, 'time'),
        (forms.CheckboxSelectMultiple, 'checks'),
        (forms.RadioSelect, 'radio'),
        (BookableSelect, 'multiselect'),
        (forms.SelectMultiple, 'multiselect'),
        (DependentSelect, 'select'),
        (forms.NullBooleanSelect, 'select'),
        (forms.Select, 'select'),
        (forms.CheckboxInput, 'checkbox'),
        (forms.Textarea, 'textarea'),
        (forms.PasswordInput, 'password'),
        (forms.EmailInput, 'email'),
        (forms.URLInput, 'url'),
        (forms.NumberInput, 'number'),
        (forms.DateTimeInput, 'moment'),         # a plain one is never given a form of the project (core/tests_date_inputs.py)
        (forms.DateInput, 'day'),
        (forms.TextInput, 'text'),
    ]


def kind_of(widget):
    for cls, kind in _kinds():
        if isinstance(widget, cls):
            return kind
    raise UnknownWidget(f'{type(widget).__module__}.{type(widget).__qualname__} has no kind in core.formpayload')


def plain(value):
    """`value` as JSON: lazy text said now, a model choice by its key (a UUID key as the text the markup writes: a choice
    list built by hand, the feeding form's feeds); refused when it is anything else."""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, (str, Promise, uuid.UUID)):
        return str(value)
    if isinstance(value, ModelChoiceIteratorValue):
        return str(value)
    if isinstance(value, (list, tuple)):
        return [plain(item) for item in value]
    if isinstance(value, dict):
        return {str(key): plain(item) for key, item in value.items()}
    raise UnsafeValue(f'{type(value).__qualname__} in a form payload')


def _attrs(attrs):
    """A widget's attributes as the old page writes them: a False or None one is not written, True is written bare."""
    return {name: plain(value) for name, value in attrs.items() if value is not False and value is not None}


def _option(option):
    """One choice, its value as the browser posts it (the old markup writes `value="{{ value }}"`: always text)."""
    value = option['value']
    return {'value': '' if value is None else str(plain(value)), 'label': plain(option['label']),
            'selected': bool(option['selected']), 'attrs': _attrs(option.get('attrs') or {})}


def _initial(bound):
    """The hidden copy of a field's first value (`show_hidden_initial`: a field that says whether it was changed, a site's
    time zone), as BoundField.as_hidden(only_initial=True) writes it; None for a field without one."""
    if not bound.field.show_hidden_initial:
        return None
    hidden = bound.field.hidden_widget()
    if bound.form.is_bound and bound.html_initial_name in bound.form.data:
        value = bound.form._widget_data_value(hidden, bound.html_initial_name)
    else:
        value = bound.value()
    context = hidden.get_context(bound.html_initial_name, value, {})['widget']
    # One hidden input per value: a list field's copy (MultipleHiddenInput) writes one per chosen value, none for none.
    subwidgets = context.get('subwidgets')
    values = [sub['value'] for sub in subwidgets] if subwidgets is not None else [context.get('value')]
    return {'name': bound.html_initial_name, 'values': ['' if each is None else str(plain(each)) for each in values]}


# An address of the application's own: a path starting with one "/" and a letter, digit or one of these, never a backslash
# or a control character (a browser reads "/\evil.example" and "/<TAB>/evil.example" as "//evil.example").
_OWN_PATH = re.compile(r"/(?:[A-Za-z0-9_.~%-][A-Za-z0-9_.~%/?#=&;:@+,!$'()*-]*)?")


def own_path(href):
    """Whether `href` is a path of this application (a help's link may lead there): one leading "/", then the characters
    of a plain path and query; never a scheme, another host, a backslash or a control character."""
    return bool(_OWN_PATH.fullmatch(href)) and '//' not in href.split('?', 1)[0]


class _Segments(HTMLParser):
    """The words of markup a project's own code built, as text and link segments: an <a> becomes {'href', 'label'} when its
    address is the application's own (a path, never a scheme or another host), any other element gives only its words."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.segments, self.href, self.label = [], None, []

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            href = dict(attrs).get('href') or ''
            self.href = href if own_path(href) else ''
            self.label = []

    def handle_endtag(self, tag):
        if tag == 'a' and self.href is not None:
            label = ''.join(self.label)
            self.segments.append({'href': self.href, 'label': label} if self.href else {'text': label})
            self.href = None

    def handle_data(self, data):
        if self.href is not None:
            self.label.append(data)
        elif self.segments and 'text' in self.segments[-1]:
            self.segments[-1]['text'] += data
        else:
            self.segments.append({'text': data})


def _text(value):
    """A help text: {'text'}, or, for markup the project's own code built (format_html, mark_safe), {'segments'}: its words
    and its links to the application's own pages (_Segments), so an island draws links without drawing markup."""
    if not value:
        return None
    if not isinstance(value, SafeData):
        return {'text': str(value)}
    parser = _Segments()
    parser.feed(str(value))
    parser.close()
    return {'segments': parser.segments}


def widget_payload(bound):
    """What the widget of a bound field is drawn from: its kind, name, id, formatted value, attributes and options."""
    widget = bound.field.widget
    kind = kind_of(widget)
    attrs = bound.build_widget_attrs({})
    if bound.auto_id and 'id' not in widget.attrs:
        attrs.setdefault('id', bound.auto_id)
    context = widget.get_context(bound.html_name, bound.value(), attrs)['widget']
    # A file input never carries a value: the stored file is said apart (`current`).
    value = None if kind == 'file' else context.get('value')
    found = {'kind': kind, 'name': context['name'], 'value': plain(value),
             'attrs': _attrs(context.get('attrs') or {})}
    if 'optgroups' in context:
        found['groups'] = [{'label': plain(label), 'options': [_option(option) for option in options]}
                           for label, options, _index in context['optgroups']]
    if kind == 'matrix':
        found['columns'] = plain(list(context['columns']))
        found['areaLabel'] = pgettext('access area', 'Area')
        found['sections'] = [
            {'label': plain(group), 'areas': [
                {'label': plain(area['label']), 'notes': plain(list(area['notes'])),
                 # each box's name for a screen reader, as the old page words it ("Sites: Read")
                 'cells': [{'action': plain(label), 'said': f"{plain(area['label'])}: {plain(label)}",
                            'option': _option(cell) if cell else None}
                           for label, cell in area['cells']]}
                for area in areas]}
            for group, areas in context['sections']]
    elif kind == 'links':
        # the primary mark's head, its radio's name and its words for a screen reader, as core/widgets/link_list.html says
        primary = bool(context['primary'])
        found.update(primaryLabel=pgettext('link', 'Primary') if primary else None,
                     primaryName=f"{context['name']}-primary" if primary else None,
                     primaryWords=gettext('%(record)s is the primary one') if primary else None)
        found.update(columns=plain(list(context['columns'])), primary=primary,
                     dependsOn=plain(context['depends_on']), emptyText=plain(context['empty_text']),
                     rows=[{'pk': row['pk'], 'label': row['label'], 'group': row['group'], 'id': row['id'],
                            'checked': row['checked'], 'primary': row['primary'],
                            # its primary mark's words for a screen reader, said with the record (link_list.html)
                            'primarySaid': gettext('%(record)s is the primary one') % {'record': row['label']}
                            if primary else None,
                            'details': [field_payload(detail) for detail in row['details']] if row['details'] else []}
                           for row in context['rows']])
    elif kind == 'designer':
        found.update(catalogue=plain(context['catalogue']), previewUrl=plain(context['preview_url']),
                     units=plain(context['units']))
    elif kind == 'output':
        # what the widget shows (templates/core/widgets/output.html): its value, or its own mark for none
        found['shown'] = str(plain(context.get('value'))) if context.get('value') else '–'
    elif kind == 'file':
        current_url = getattr(widget, 'current_url', None)
        found['current'] = (
            {'name': str(bound.value()).rsplit('/', 1)[-1],
             'href': current_url(bound.value()) if current_url else None,
             'clearName': plain(context.get('checkbox_name')), 'clearId': plain(context.get('checkbox_id')),
             'clearLabel': plain(getattr(widget, 'clear_checkbox_label', '')),
             # the widget's own words before the stored file and the new one, as the old page says them ("Currently:")
             'intro': f"{plain(getattr(widget, 'initial_text', ''))}:", 'changeLabel': f"{plain(getattr(widget, 'input_text', ''))}:"}
            if context.get('is_initial') else None)
    return found


def none_yet(bound, offers):
    """What a picklist says that must be answered (required, or `needed`: a page that shows nothing before it is chosen) and
    offers nothing (`offers`: whether it lists anything to choose): that there is none yet, and where the menu has it
    added; '' for every other field. On a farm's first day there is no site, no
    supplier and no place in the store, and an empty list said nothing of why. The words are the same whatever a list leaves
    out (units without fish, work the person may not see), so they tell nobody what they may not read. Both looks say it:
    here for the island, core.templatetags.crud.nothing_to_choose for registration/_field.html and the rows."""
    if offers or bound.field.disabled or not (bound.field.required or getattr(bound.field, 'needed', False)):
        return ''
    model = getattr(getattr(bound.field, 'queryset', None), 'model', None)
    try:
        where = navigation.place(f'{model._meta.app_label}.view_{model._meta.model_name}').trail if model else ''
    except ImproperlyConfigured:
        where = ''
    return gettext('There is none to choose yet: add it under %(place)s.') % {'place': where} if where else \
        gettext('There is none to choose yet.')


def _asked(bound, widget):
    """How the field is asked (core/asking.py), said only where there is something to say: `optional`; a figure's `unit` and
    the label without it (`words`); the rest of a long help (`more`), its first sentence being the `help`; a short picklist
    drawn as buttons; what was filled in for the person (`suggested`); `rare`, and whether a person `filled` it."""
    words, unit = asking.unit_of(bound)
    said = {'optional': asking.may_be_empty(bound), 'unit': unit, 'words': words, 'more': str(asking.help_parts(bound)[1]),
            'suggested': asking.suggested(bound), 'rare': asking.is_rare(bound)}
    if widget['kind'] == 'select':
        options = [option for group in widget['groups'] for option in group['options']]
        chosen = [option for option in options if option['value'] != '']
        said['buttons'] = ((bound.field.required or len(chosen) == len(options)) and not any(group['label'] for group in widget['groups'])
                           and asking.as_buttons(bound.field, [(option['value'], option['label']) for option in chosen]))
    if said['rare'] or getattr(getattr(bound.form, 'instance', None), '_state', None) is None or bound.form.instance._state.adding:
        said['filled'] = not widget['kind'].startswith('hidden') and asking.filled(bound)
    return {key: value for key, value in said.items() if value}


def field_payload(bound):
    """One field: what the server's own field template (registration/_field.html) says of it, and its widget."""
    widget = widget_payload(bound)
    none = none_yet(bound, any(option['value'] for group in widget.get('groups', ()) for option in group['options'])) \
        if widget['kind'] in ('select', 'multiselect') else ''
    return {
        **({'noneYet': none} if none else {}),
        **_asked(bound, widget),
        'name': bound.html_name,
        'label': plain(bound.label),
        'help': _text(asking.help_parts(bound)[0]),
        'required': bool(bound.field.required),
        'disabled': bool(bound.field.disabled),
        'fieldset': bool(bound.use_fieldset),
        'errors': [str(error) for error in bound.errors],
        'widget': widget,
        'initial': _initial(bound),
    }


def _sections(form):
    """The form's inner tabs (TabbedForm.tab_list) or, for any other form, one tab of its visible fields."""
    if hasattr(form, 'tab_list'):
        return [{'key': tab['key'], 'label': plain(tab['label']), 'help': _text(tab['help']),
                 'hasErrors': bool(tab['has_errors']),
                 'fieldsets': [{'label': plain(fieldset['label']) or '', 'help': _text(fieldset['help']),
                                **({'rare': True} if fieldset.get('rare') else {}),
                                'fields': [field_payload(bound) for bound in fieldset['fields']]}
                               for fieldset in tab['fieldsets']]}
                for tab in form.tab_list()]
    fields = [field_payload(bound) for bound in form.visible_fields()]
    return [{'key': 'form', 'label': '', 'help': None, 'hasErrors': any(field['errors'] for field in fields),
             'fieldsets': [{'label': '', 'help': None, 'fields': fields}]}]


def form_payload(form, *, action):
    """The whole form: where it posts, whether it carries files, its hidden fields (the record's version, a new form's
    entry key), the errors above it and its tabs. A hidden field is carried; a visible field no tab shows is left out, as
    the old page leaves it out (TabbedForm.tab_list; unshown_visible_fields names them for the tests)."""
    tabs = _sections(form)
    shown = {field['name'] for tab in tabs for fieldset in tab['fieldsets'] for field in fieldset['fields']}
    hidden = []
    for bound in form:
        if bound.html_name in shown:
            continue
        if bound.is_hidden:
            hidden.append({'name': bound.html_name, 'value': plain(widget_payload(bound)['value']),
                           'kind': kind_of(bound.field.widget)})
    return {
        'action': action,
        'multipart': bool(form.is_multipart()),
        'hidden': hidden,
        'errors': [str(error) for error in form.errors.get(NON_FIELD_ERRORS, [])],
        'tabs': tabs,
    }


def _value_said(field):
    """What a box that starts with a value holds, in words, for the fold it lies in; '' for an empty one."""
    widget = field['widget']
    if 'groups' in widget:
        return ', '.join(option['label'] for group in widget['groups'] for option in group['options']
                         if option['selected'] and option['value'] != '')
    if widget['kind'] == 'checkbox':
        return '✓' if widget['attrs'].get('checked') else ''
    value = widget['value']
    return str(value) if isinstance(value, (str, int, float)) and not isinstance(value, bool) else ''


# What a label says in brackets at its end, its unit and its basis: said at the box, left out of a fold's list of names.
_BASIS = re.compile(r'(?<=\S)\s*\([^()]*\)$')
NAMED = 4         # as many names as a fold says; the others are counted


def _fold(fields, label):
    """A closed part of a form: its `label`, the names of what is in it (`holds`), a name with its value where the box starts
    with one, and whether it stands open: something in it is wrong, or a person filled it in."""
    words = [_BASIS.sub('', field.get('words') or field['label']) for field in fields]
    values = [_value_said(field) for field in fields]
    said = [f'{word}: {value}' if value else word for word, value in zip(words, values)]
    valued = [each for each, value in zip(said, values) if value]            # never left out: it is saved with the form
    named = [each for index, each in enumerate(said) if values[index] or index < NAMED]
    left = len(said) - len(named)
    optional = all(field.get('optional') for field in fields)
    for field in fields if optional else ():
        field.pop('optional')                                               # said once, on the fold
    return {**({'optional': True} if optional else {}), 'label': str(label), 'holds': ' · '.join(named) + (f' · +{left}' if left else ''), 'valued': bool(valued),
            'open': any(field['errors'] or field.get('filled') for field in fields)}


def arrange(tabs, flow=False):
    """Folds what is rarely asked, in place, once a form's fields stand in their groups (core.formprops): a group its tab
    calls rare (core.crud.Fieldset) under its own name, a tab's rare fields (core/asking.py) under "More", last in the tab.
    `flow`: the tabs follow one another on one page, as a new record's do; one after the first with nothing that must be
    answered is folded under its name. And a group whose every box may stay empty says so once, over them."""
    for index, tab in enumerate(tabs):
        fields = [field for fieldset in tab['fieldsets'] for field in fieldset['fields']]
        if flow and index and fields and not any(field['required'] and not field['disabled'] for field in fields):
            tab['fold'] = _fold(fields, tab['label'])
        rare = []
        for fieldset in tab['fieldsets']:
            own = fieldset['fields']
            if fieldset.pop('rare', False) and own:
                fieldset['fold'] = _fold(own, fieldset['label'])
                for field in own:
                    field.pop('rare', None)
            elif not tab.get('fold'):
                rare += [field for field in own if field.get('rare')]
            asked = [field for field in own if not field.get('rare')]
            if fieldset['label'] and len(asked) > 1 and all(field.get('optional') for field in asked):
                fieldset['optional'] = True
                for field in asked:
                    field.pop('optional')
        if tab.get('fold'):
            for field in fields:
                field.pop('rare', None)
        elif rare:
            tab['more'] = _fold(rare, gettext('More'))
        for field in fields:
            field.pop('filled', None)
    return tabs


def folded(fields, card=True):
    """{'more': the fold} of a row drawn as a card, over the fields its form calls rare; {} for one without. A row of a table
    (`card` False) has a column for each and folds none."""
    rare = [field for field in fields if field.get('rare')] if card else []
    found = {'more': _fold(rare, gettext('More'))} if rare else {}
    for field in fields:
        field.pop('filled', None)
        if not card:
            field.pop('rare', None)
    return found


def wrong(fields, others=0):
    """What the page says over a form that was refused: how many things are to be put right, and each box it is about, by its
    name. `fields`: every field the page draws, a row's with its row's name (`at`); `others`: what is said over the form of no
    one box. None when nothing is wrong."""
    boxes = [{'name': field['name'], 'label': f"{at}: {field['label']}" if at else field['label']}
             for field, at in fields if field['errors']]
    count = len(boxes) + others
    if not boxes:
        return None
    return {'said': ngettext('%(count)d thing to put right:', '%(count)d things to put right:', count) % {'count': count},
            'boxes': boxes}


def unshown_visible_fields(form):
    """The visible fields of a TabbedForm that no tab shows (the old page leaves them out without a word)."""
    if not hasattr(form, 'tab_list'):
        return []
    shown = {bound.name for tab in form.tab_list() for fieldset in tab['fieldsets'] for bound in fieldset['fields']}
    return [bound.name for bound in form if not bound.is_hidden and bound.name not in shown]


def delete_outcome(obj, plan):
    """What deleting does, said on the delete confirmation in both looks (the one place it is chosen): erased outright,
    or soft deleted and brought back on the page Deleted records, or, for one that page does not bring back
    (core.datamap.restorable: a record its service alone writes), entered again on its page (the data map says the same)."""
    from django.utils.translation import gettext as _

    from .datamap import restorable
    if plan is None:
        return _('This removes it permanently. The activity log keeps a record that it was deleted.')
    if not restorable(type(obj)):
        return _('It disappears from every list but is not erased: the record stays in the database and the activity '
                 'log keeps its history. It does not come back: one deleted by mistake is entered again on its page.')
    return _('It disappears from every list but is not erased: the record stays in the database, the activity log keeps '
             'its history, and the platform admin can bring it back on the page Deleted records.')


def delete_payload(obj, plan, name, *, action, cancel, losing=()):
    """The delete confirmation (crud/confirm_delete.html) as the native dialog draws it: the question, what is in the way,
    what goes with the record, what loses its link, what is kept and what stays linked, and what deleting does (said by
    `delete_outcome`, for both looks). Every sentence is a msgid the classic page says too, said here in the request's
    language: the dialog adds no text of its own. `version` is what the delete posts back (core.confirmed.confirmation).
    `plan` is core.softdelete.plan_delete's (None for a record erased outright: `losing` names what loses it,
    core.crud.Resource.losing)."""
    from django.utils.translation import gettext as _

    def records(items):
        return [str(item) for item in items]

    found = {'action': action, 'cancel': cancel,
             'question': _('Delete “%(object)s”?') % {'object': obj},
             'submit': _('Delete %(name)s') % {'name': name},
             'cancelLabel': _('Cancel'),
             'blocked': None, 'groups': [], 'canDelete': plan is None or plan.can_delete,
             'outcome': delete_outcome(obj, plan),
             # the record as the person confirms it: a delete of one changed since is refused (core.crud.DeleteView)
             'version': confirmation(obj, plan)}

    def detached(groups):
        return [{'kind': 'detached', 'count': len(group['records']), 'records': records(group['records']),
                 'title': _('%(label)s that lose their %(link)s') % {'label': group['label'], 'link': group['link']},
                 'note': None} for group in groups]

    if plan is None:
        found['groups'] = detached(losing)
        return found
    if plan.blockers:
        found['blocked'] = {'title': _('This %(name)s cannot be deleted yet.') % {'name': name},
                            'reasons': [str(blocker) for blocker in plan.blockers]}
    for group in plan.deleted_groups():
        found['groups'].append({'kind': 'deleted', 'count': len(group['records']), 'records': records(group['records']),
                                'title': _('%(label)s deleted with it') % {'label': group['label']}, 'note': None})
    found['groups'] += detached(plan.detached_groups())
    for group in plan.kept_groups():
        found['groups'].append({'kind': 'kept', 'count': group['count'], 'records': [],
                                'title': _('%(label)s kept with it') % {'label': group['label']},
                                'note': str(group['note'])})
    for group in plan.unlinked_groups():
        found['groups'].append({'kind': 'unlinked', 'count': len(group['records']), 'records': records(group['records']),
                                'title': _('%(label)s linked to it') % {'label': group['label']},
                                'note': _('They keep the link, but it does not count while this is deleted; restoring '
                                          'it brings the link back.')})
    return found
