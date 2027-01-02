"""One format for every farm tab: list, create, edit and delete pages built from a `Resource`.

A tab declares its model, form, labels and list template once; these views add what every tab
needs the same way:
- permissions: the role must hold view/add/change/delete on the model (the platform admin holds all);
- audit log: every create, change and delete is recorded in the same transaction, in English whatever
  language the person uses (core.audit);
- optimistic locking: a save based on an outdated `version` is refused;
- soft delete: models with `soft_delete()` are hidden, not erased;
- modal or page: opened from a `data-modal` link the same view renders inside a dialog, opened
  directly it renders as a full page (see core/templates and static/js/components.js);
- languages: a tab's name, plural and group are translatable text (gettext_lazy); the pages put them
  into sentences, so write them in the lower case a noun has in the middle of a sentence;
- rows saved as a list: a tab's `row_lists` (a site's contacts) get their URL, their formset on the
  edit page and a logged save (RowList);
- files: a form with a file field gets the uploaded files (a library document's PDF);
- a read page: every tab has a page that shows one record to everyone who may read the tab (the edit form needs the
  change permission), made from the tab's form (core/readable.py), or the tab's own (`detail_template`), e.g. a document
  with its citation; the list's title opens it for who may not edit the record;
- a form sent twice creates once: every new-record form carries a key (TabbedForm), stored with the record it
  created in one table for every kind of record (core.models.EntryKey), and the same form sent again opens the
  record the first one created;
- a second place: a tab's `mounts` serve the same Resource, views and records again under another address and
  panel (HR's people pages under Production › Team); the request carries the mount it came by (`mount_of`), the
  tab's `scoped` narrows the rows to it, and every link and redirect stays in it;
- one writer: a tab whose records its area's service writes (`service_writes`) hands every write to that service, which
  checks its own rules, locks in its own order and logs; crud keeps the form, the verb, the scope, the version and the
  pages (core/tests_data_access.py, rule S, holds a record to one writer; a service tab with something crud would
  have saved beside the record is refused when it is declared).
"""
import copy
import uuid
from dataclasses import dataclass, field as dataclass_field
from functools import wraps
from urllib.parse import urlencode

from django import forms
from django.contrib import messages
from django.contrib.postgres.constraints import ExclusionConstraint
from django.core.exceptions import NON_FIELD_ERRORS, PermissionDenied, ValidationError
from django.db import IntegrityError, models, transaction
from django.db.models import F
from django.http import Http404, HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path, reverse
from django.utils.crypto import salted_hmac
from django.utils.text import format_lazy
from django.utils.translation import gettext as _, gettext_lazy

from . import asking, audit, formpanels, formpayload, formprops, listprops, navigation, query as address, readable, seeded, softdelete
from .confirmed import (ChangedMeanwhile, NotConfirmed, as_confirmed, changed_meanwhile, confirmation, not_saved, own_save_crossed,
                        unchanged)
from .find import matching
from .models import AuditedModel, AuditLog, EntryKey, code_of, name_of, trigger_said, violated_constraint
from .numbers import takes_negative
from .people import SAME_NAME
from .softdelete import plan_delete
from .ui import PARAM as LOOK, is_next
from .widgets import NONE
from .text import capfirst


@dataclass(frozen=True)
class Mount:
    """A second place a tab is served: the same Resource, views and records under another address, in another panel of the
    menu (HR's leave requests under Production › Team as well as under Company › HR). `key` names it: it prefixes the URL
    names ('hr:production_leaverequest_list') and tells the tab's `scoped` which rows belong there; `url_prefix` is the
    address of the tab's list there ('production/team/leave'). A record outside the mount's rows is a 404 there, as any
    record out of scope; the record itself, its rules and its log are the same."""
    key: str
    url_prefix: str


def mounted_name(url_name, mount):
    """The name of the route `url_name` ('hr:punch') as served under `mount`: 'hr:production_punch'. Unchanged without one."""
    if mount is None:
        return url_name
    namespace, _separator, name = url_name.rpartition(':')
    return f'{namespace}:{mount.key}_{name}' if namespace else f'{mount.key}_{name}'


def mount_of(request):
    """The mount the request came by (`serve_mounted`); None for a plain route, or no request."""
    return getattr(request, 'mount', None)


def serve_mounted(view, mount):
    """`view` as served under `mount`: the request carries the mount (`mount_of`), so the scope, the page's heading and
    every link and redirect it builds are the mount's. Without a mount the view is returned as it is."""
    if mount is None:
        return view

    @wraps(view)
    def mounted(request, *args, **kwargs):
        request.mount = mount
        return view(request, *args, **kwargs)
    return mounted


def is_modal(request):
    return request.headers.get('X-Modal') == '1'


def render_page(request, template, context):
    """Renders `template` inside the console page or, for a modal request, inside the dialog."""
    context.setdefault('base_template', 'modal_base.html' if is_modal(request) else 'app_base.html')
    return render(request, template, context)


def flash(request, text, resource, obj):
    """Tells the person what happened to a record. `text` has %(name)s (the kind of record, capitalised
    as it starts the sentence) and %(object)s (the record)."""
    messages.success(request, text % {'name': capfirst(resource.name), 'object': obj})


def done(request, url, stay=False):
    """After a successful save. A page follows the redirect to `url`. A dialog either loads `url`
    into itself (`stay`, e.g. a new record opens for editing) or closes and reloads its page."""
    if is_modal(request):
        header = 'X-Modal-Load' if stay else 'X-Modal-Redirect'
        return HttpResponse(status=204, headers={header: url})
    return redirect(url)


# The marker of a posted form to render again with what was entered, nothing saved (TabbedForm.refresh_on).
DRAFT = '_draft'
# The hidden field of a new-record form that keys it (not a secret): the same form sent twice (a double click, a
# retried request) creates one record (core.models.EntryKey). The form carries it hidden (TabbedForm).
ENTRY_KEY = 'entry_key'
# The hidden field of an edit form on a record without a version (a person's account, a role): the mark of what the form
# showed (TabbedForm.mark), so an edit that crossed another one is refused there too (UpdateView).
SHOWN = 'shown_mark'
# The parameter of the New address that names the record its form starts as a copy of (`…/new/?copy=<id>`, Resource.copies).
COPY = 'copy'
# The parameter of the New address that names the record made just before, in a row of new ones (TabbedForm.again).
AFTER = 'after'


@dataclass(frozen=True)
class Fieldset:
    """Fields of an inner tab shown together under a heading, e.g. an equipment type's "Performance"; `rare`: a group asked
    now and then, folded under its name with what is in it (core.formpayload.arrange)."""
    label: str
    names: list = dataclass_field(default_factory=list)
    help: str = ''
    rare: bool = False


def bounded_inputs(form):
    """Gives each number input of a model form the bounds its model field holds (its MinValueValidator and
    MaxValueValidator: the same figures as the database's check), so the browser says them as the save does. Only the
    fields the form takes from the model (a field the form declares itself says its own bounds) and only a NumberInput
    (a decimal given a plain text box has none); a number box of either kind whose lowest value is below 0 gets its ± button
    (core.numbers.SIGN). The field itself refuses a figure its column refuses, the type's own range too, in the column's words:
    a form's `clean` works with what its fields let through, and a duration of thirty digits was an error of the server
    there before the record was ever checked. Applied once, by BoundedModelForm."""
    from django.core.exceptions import FieldDoesNotExist
    from django.core.validators import MaxValueValidator, MinValueValidator
    from django.db import connection
    declared = type(form).declared_fields
    for name, field in form.fields.items():
        if name in declared or not isinstance(field, forms.IntegerField):           # the decimals and floats are its kinds
            continue
        try:
            column = form._meta.model._meta.get_field(name)
        except FieldDoesNotExist:
            continue
        # the column type's own range (an integer's 2147483647) is no bound the model sets: not said
        storable = connection.ops.integer_field_ranges.get(column.get_internal_type(), ())
        for validator in column.validators:
            if not isinstance(validator, (MinValueValidator, MaxValueValidator)) or callable(validator.limit_value):
                continue                        # another rule, or a bound worked out at each check
            if validator not in field.validators:
                field.validators.append(validator)
            if validator.limit_value in storable:
                continue
            # a whole number as it is, a decimal as its text (an attribute, and a form payload, carry no Decimal)
            limit = validator.limit_value if isinstance(validator.limit_value, int) else str(validator.limit_value)
            if isinstance(field.widget, forms.NumberInput):
                field.widget.attrs['min' if isinstance(validator, MinValueValidator) else 'max'] = limit
            if isinstance(validator, MinValueValidator) and validator.limit_value < 0:
                takes_negative(field)


class BoundedModelForm(forms.ModelForm):
    """The model form every form of the project derives from (core/tests_forms_bounded.py holds it): its number
    inputs say the bounds their model fields hold (`bounded_inputs`), so no form sets them by hand."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        bounded_inputs(self)


# What the form says of a column nothing works with (the data map's `information`, `information_columns`).
INFORMATION = gettext_lazy('Information only: nothing is worked out from it.')
# What a form says of a column a list shows or a check reads, and that no rule follows (`TabbedForm.words_only`).
NO_RULE = gettext_lazy('Information only: nothing stops or warns by it.')


def information_columns(model):
    """The columns `<app>/screens.py` declares as information: read when a form is made, since the screens import the
    views (core.datamap), once per table."""
    from .datamap import information_columns as declared
    return declared(model)


class TabbedForm(BoundedModelForm):
    """A model form whose fields are split over inner tabs: `tabs = [(key, label, [fields])]`, where a
    tab can group some of its fields under a heading (Fieldset) and say a word about itself (`tab_help`).
    `fixed_after_creation` names the fields chosen once: they are shown but cannot be changed on an
    existing record (a production department stays on its site); a form may open one again for a record that never
    got a value (a department a deleted site left without a site).

    `refresh_on` names fields whose value changes the form itself (an equipment type decides its
    specification fields): changing one posts the form with the `_draft` marker and the server renders
    it again with everything entered so far, validating and saving nothing (frontend/components.ts,
    data-refresh). The values travel in the request body, not the address, so long texts fit and stay out
    of access logs. They reach the form as a `draft`; an unbound form starts from them instead of the
    stored record. The marker carries the name of the field that changed, and the form opens again on
    that field's tab.

    A form can drop fields for one record (`del self.fields[name]` in `__init__`, e.g. the measures a
    pond does not have); the tabs then show the fields it kept, and a heading left without fields goes.

    `copied` names the fields a copy of a record takes over: with it the tab offers Copy (Resource.copies), and the new
    record's form is handed the record as `copy_of` and starts from its values. What a form does not name there starts as
    on any new record; the form says what is to be looked at again (`tab_help`).

    `again` names what the next new one keeps when records of the tab are entered one after another (a hall's points, a
    store's places): with it the New form offers "Create and add another", and the next form is handed the record just made as
    `after` and says of each box it filled that it is as the last one. `()`: offered, nothing is kept. A form with `copied`
    offers it by itself: the next one starts as a copy.

    A new record's form gets a hidden key (ENTRY_KEY); `note_sent()` stores it with the record it created
    (core.models.EntryKey) and `sent_before()` finds the record a form with the same key already created (CreateView).

    A box that looks like a rule and is only words says so: a column nothing works with (the data map's `information`), and
    one its tab lists or checks and nothing stops or warns by, named here with its sentence (`words_only`). The read page
    notes both (`is_words_only`).

    A text the product itself wrote into the record (core.seeded) is shown in the person's language, as the pages say it, and
    saved as it was while nobody changed it: a save in Turkish stores no translation.

    An edit form carries the record's version; a record that has none (Django's own accounts and roles) carries the
    `mark()` of what the form showed instead (SHOWN)."""

    tabs = []
    fixed_after_creation = ()
    refresh_on = ()
    words_only = {}
    copied = ()
    again = None
    version = forms.IntegerField(widget=forms.HiddenInput, required=False)

    def __init__(self, *args, draft=None, copy_of=None, after=None, **kwargs):
        self.draft, self.copy_of = draft, copy_of
        self.tab_help = {}
        if copy_of is not None:
            kwargs['initial'] = forms.model_to_dict(copy_of, fields=self.copied)
        super().__init__(*args, **kwargs)
        for name in self.refresh_on:
            self.fields[name].widget.attrs['data-refresh'] = DRAFT
        if not self.instance._state.adding:
            for name in self.fixed_after_creation:
                self.fields[name].disabled = True
                self.fields[name].required = False
        for name, field in self.fields.items():
            field.help_text = self.informed(name, field.help_text)
        if not any(f.name == 'version' for f in self._meta.model._meta.fields):
            del self.fields['version']
        elif not self.instance._state.adding and not self.is_bound:
            self.initial['version'] = self.instance.version
        if after is not None:
            kept = forms.model_to_dict(after, fields=self.again)
            self.initial.update(kept)
            for name, value in kept.items():
                if value not in (None, '', []) and name in self.fields:
                    asking.say_filled(self, name, value, _('As the last one'))
        if self.instance._state.adding:
            self.fields[ENTRY_KEY] = forms.UUIDField(widget=forms.HiddenInput, initial=uuid.uuid4, required=False)
        elif 'version' not in self.fields:
            # worked out when the page draws it: the form's own __init__ goes on after this one
            self.fields[SHOWN] = forms.CharField(widget=forms.HiddenInput, initial=self.mark, required=False)

    def mark(self):
        """A digest of what the form shows of its record as stored, field by field (the groups of a person, the
        permissions of a role, a language kept elsewhere): never a figure the page does not show (a password, a last
        sign-in). The order rows come in is no difference."""
        shown = {}
        for name in tab_fields(self.tabs):
            if name in self.fields:
                value = self.fields[name].prepare_value(super().get_initial_for_field(self.fields[name], name))
                shown[name] = sorted(map(str, value)) if isinstance(value, (list, tuple, set)) else str(value)
        return salted_hmac('core.crud.shown', repr(sorted(shown.items())), algorithm='sha256').hexdigest()

    def get_initial_for_field(self, field, field_name):
        """A draft starts from the values it carries; a field it does not carry, or one that cannot be
        changed, from the record as usual."""
        key = self.add_prefix(field_name)
        if self.draft is not None and not field.disabled and not field.widget.value_omitted_from_data(self.draft, {}, key):
            return field.widget.value_from_datadict(self.draft, {}, key)
        return seeded.words(self._meta.model, field_name, super().get_initial_for_field(field, field_name))

    def _clean_fields(self):
        super()._clean_fields()
        if not self.instance._state.adding:                # the record still holds its stored values: it is filled after this
            for name in self.cleaned_data.keys() & seeded.fields(self._meta.model):
                self.cleaned_data[name] = seeded.stored(self._meta.model, name, self.cleaned_data[name], getattr(self.instance, name))

    def current(self, name):
        """A field's value as the form has it now (posted, drafted or stored), cleaned; None when it is not valid."""
        try:
            return self.fields[name].clean(self[name].value())
        except ValidationError:
            return None

    def informed(self, name, text):
        """A field's help, with "Information only" after it when it is only words; also for a form that words its help itself
        (a unit's measures)."""
        if not self.is_words_only(name):
            return text
        said = self.words_only.get(name, INFORMATION)
        return format_lazy('{} {}', text, said) if text else said

    def note_of(self, name):
        """That sentence of a field that is only words, '' for another: it stays in sight (core.asking.help_parts)."""
        return str(self.words_only.get(name, INFORMATION)) if self.is_words_only(name) else ''

    @classmethod
    def is_words_only(cls, name):
        return name in cls.words_only or name in information_columns(cls._meta.model)

    def clean(self):
        cleaned = super().clean()
        self._check_conditional_constraints(cleaned)
        return cleaned

    def sent_key(self):
        """The key the form was sent with, read from what was posted (before or without the form's checks); None for a
        form without one or a key that is not a key."""
        if ENTRY_KEY not in self.fields or not self.is_bound:
            return None
        try:
            return self.fields[ENTRY_KEY].clean(self[ENTRY_KEY].value())
        except ValidationError:
            return None

    def sent_before(self):
        """The record a form with this form's key already created (the same form sent twice); None for a
        first sending or a form without a key. It needs no check of the form: ask it first."""
        key = self.sent_key()
        return None if key is None else EntryKey.record_of(key, self._meta.model)

    def note_sent(self, record):
        """Stores the form's key with the record it created (in the creating transaction)."""
        key = self.sent_key()
        if key is not None:
            EntryKey.note(key, record)

    def _check_conditional_constraints(self, cleaned):
        """Conditional unique and exclusion constraints, e.g. "code unique among live records", "scientific
        name unique among live records whatever its case" (a constraint on an expression, Lower(...)), or "one
        protocol in force per unit among live assignments" (days that overlap). Django leaves them out of form
        validation when the condition uses a field the form does not edit (is_deleted), so check them here:
        the record as the form would save it, by the constraint itself. The error goes on the constraint's
        last field the form shows, with its message. An empty value never clashes in a unique constraint,
        unless it counts empty values as equal (`nulls_distinct=False`: one handling rule for every species, the
        one with no species); in an exclusion constraint it may mean something (an open end of a period), so it
        is checked too. A period whose end is before its start overlaps nothing: the database refuses to compare it, which Django
        takes for a clash, so the rule of its own two ends is asked first and its words are said (a leave with its days the wrong way
        round was told that the person had another one)."""
        model = self._meta.model
        for constraint in model._meta.constraints:
            unique = isinstance(constraint, models.UniqueConstraint)
            if not (unique or isinstance(constraint, ExclusionConstraint)) or constraint.condition is None:
                continue
            names = constrained_fields(constraint)
            candidate = copy.copy(self.instance)
            for name in names:
                value = cleaned.get(name) if name in self.fields else getattr(self.instance, name, None)
                if unique and value in (None, '') and constraint.nulls_distinct is not False:
                    break
                setattr(candidate, name, value)
            else:
                error_field = next((f for f in reversed(names) if f in self.fields), None)
                if error_field is None or error_field in self.errors:
                    continue
                if not unique and (broken := self._broken_ends(candidate, names)):
                    said = str(broken.get_violation_error_message())
                    if said != str(broken.default_violation_error_message % {'name': broken.name}):
                        self.add_error(error_field, said)
                    continue                               # else the form or the record's own check says it
                try:
                    constraint.validate(model, candidate)
                except ValidationError:
                    self.add_error(error_field, str(constraint.get_violation_error_message()))

    def _broken_ends(self, candidate, names):
        """The check constraint between two of these fields that the record would break, or None."""
        for constraint in self._meta.model._meta.constraints:
            if isinstance(constraint, models.CheckConstraint) and len(read := checked_fields(constraint)) > 1 and read <= set(names):
                try:
                    constraint.validate(self._meta.model, candidate)
                except ValidationError:
                    return constraint
        return None

    def tab_list(self):
        """The inner tabs: their fieldsets of bound fields (fields outside a Fieldset form one without a
        heading), their help, and whether a field on them has an error, or the form as a whole one about such a field
        (`fields_meant`). Fields the form dropped for this record are left out, and so is a fieldset left without fields."""
        tabs, wrong = [], {*self.errors, *self.fields_meant()}
        for key, label, names in self.tabs:
            fieldsets = []
            for item in names:
                if isinstance(item, Fieldset):
                    fieldsets.append({'label': item.label, 'help': item.help, 'rare': item.rare,
                                      'fields': [self[n] for n in item.names if n in self.fields]})
                elif item not in self.fields:
                    continue
                elif fieldsets and not fieldsets[-1]['label']:
                    fieldsets[-1]['fields'].append(self[item])
                else:
                    fieldsets.append({'label': '', 'help': '', 'fields': [self[item]]})
            names = tab_fields([(key, label, names)])
            tabs.append({'key': key, 'label': label, 'help': self.tab_help.get(key, ''),
                         'fieldsets': [fieldset for fieldset in fieldsets if fieldset['fields']],
                         'has_errors': any(name in wrong for name in names)})
        return tabs

    def fields_meant(self):
        """The fields the refusals above the form are about: the last field shown of each check constraint that says so ("Choose
        a role or a person."). Its message stands above the form, and the form opens on the tab where it is put right."""
        refused = {str(message) for message in self.errors.get(NON_FIELD_ERRORS, ())}
        shown = [name for name in tab_fields(self.tabs) if name in self.fields]
        found = []
        for constraint in self._meta.model._meta.constraints if refused else ():
            if isinstance(constraint, models.CheckConstraint) and str(constraint.get_violation_error_message()) in refused:
                found += [name for name in shown if name in checked_fields(constraint)][-1:]
        return found

    def tab_of(self, name):
        """The key of the inner tab that shows the field `name`; '' when no tab shows it."""
        return next((key for key, label, names in self.tabs if name in tab_fields([(key, label, names)])), '')


class CodedFormMixin:
    """Name and code as the source validates them: both at least 2 characters, the code upper-case."""

    def clean_code(self):
        return code_of(self.cleaned_data['code'])

    def clean_name(self):
        return name_of(self.cleaned_data['name'])


def tab_fields(tabs):
    """Every field name of the tabs, the ones inside a Fieldset too."""
    return [name for _, _, names in tabs for item in names
            for name in (item.names if isinstance(item, Fieldset) else [item])]


def refusal_on_form(form, error):
    """Puts a ValidationError raised at the save (a service's refusal, a rule under a lock) on the form: each message on
    its field when the error names fields the form has, else above the form."""
    if hasattr(error, 'error_dict') and set(error.error_dict) <= {*form.fields, NON_FIELD_ERRORS}:
        form.add_error(None, error)
        return
    form.add_error(None, error.message_dict.get(NON_FIELD_ERRORS, error.messages) if hasattr(error, 'error_dict')
                   else error.messages)


def constraint_error(form, error):
    """Puts a database constraint's refusal (`error`, an IntegrityError) on the form, on the constraint's last field
    the form shows, with its message. False when the error names no constraint of the form's model, nor an index the form
    names (`unique_indexes`: a name of Django's own tables, core.people.same_name)."""
    constraint = violated_constraint(form._meta.model, error)
    if constraint is None:
        field = getattr(form, 'unique_indexes', {}).get(getattr(getattr(error.__cause__, 'diag', None), 'constraint_name', None))
        if field is None:
            return False
        form.add_error(field, SAME_NAME % {'name': form.cleaned_data[field]})
        return True
    names = []
    if isinstance(constraint, (models.UniqueConstraint, ExclusionConstraint)):
        names = [item for item in constrained_fields(constraint) if item in form.fields]
    form.add_error(names[-1] if names else None, str(constraint.get_violation_error_message()))
    return True


def trigger_refusal(form, error):
    """Puts a constraint trigger's refusal (core.models.trigger_said) on the form, with the database's message. False for any
    other error."""
    said = trigger_said(error)
    if said:
        form.add_error(None, said)
    return bool(said)


def constrained_fields(constraint):
    """The fields a unique or exclusion constraint covers: its `fields`, or the fields its expressions read
    (Lower('scientific_name') covers scientific_name; an assignment's daterange its first and last day)."""
    if getattr(constraint, 'fields', None):
        return list(constraint.fields)
    expressions = [item[0] if isinstance(item, tuple) else item for item in constraint.expressions]
    nodes = [node for expression in expressions
             for node in ([expression] if isinstance(expression, F) else expression.flatten())]
    return list(dict.fromkeys(node.name for node in nodes if isinstance(node, F)))


def checked_fields(constraint):
    """The fields a check constraint reads. Its condition is a Q or, where one is written as an expression (a comparison of a
    Coalesce), a lookup, which Django gives no such list of its own."""
    return models.Q(constraint.condition).referenced_base_fields


class RowFormSet(forms.BaseInlineFormSet):
    """The rows of a RowList."""

    def kept_rows(self):
        """Cleaned data of the rows to keep: not marked for removal and not an untouched blank row."""
        return [
            form.cleaned_data for form in self.forms
            if form.cleaned_data and not form.cleaned_data.get('DELETE')
            and (form.instance.pk or form.has_changed())
        ]


class HistoryFormSet(RowFormSet):
    """The rows of a RowHistory a person sees and sends: the newest ones and new ones. That no two begin at the same moment
    is asked of every stored row, the older ones it does not hold too."""

    moment = 'valid_from'

    def clean(self):
        super().clean()
        kept = [form for form in self.forms if self.moment in form.cleaned_data and not form.cleaned_data.get('DELETE')]
        taken = set(self.model.objects.filter(**{
            self.fk.name: self.instance, f'{self.moment}__in': [form.cleaned_data[self.moment] for form in kept],
        }).exclude(pk__in=[form.instance.pk for form in self.initial_forms if form.instance.pk])
            .values_list(self.moment, flat=True))
        for form in kept:
            if form.cleaned_data[self.moment] in taken:
                form.add_error(self.moment, self.get_unique_error_message([self.moment]))


class RowList:
    """Rows a record owns that are edited as one list on a tab of the record's form and saved
    together, replacing the stored rows: a site's contacts, a feeder's calibrations. Saving needs the
    record's change permission and is logged on the record as one change, the list before and after
    (`describe` each row, in English like every log row). Declare it in the Resource's `row_lists`;
    its URL, its formset on the edit page and its save follow from there."""

    key = ''          # 'contacts': URL part, formset prefix and the edit page's context name
    tab = ''          # the inner tab it is shown on
    label = ''        # how the activity log names the list, e.g. _('Contacts')
    formset = None    # an inline formset over the row model (RowFormSet); the rows have `created_by`
    saved = ''        # the flash message: ngettext_lazy('%(count)d ... saved.', '...', 'count')
    recent = None     # a history (RowHistory) shows and sends its newest rows only: how many
    question_field = None   # the box that answers what its save may ask first (`save`'s `seen`), when it may
    # Its panel on the record's page in the new look (core/formpanels.py), in the words its classic template says
    # (crud/_row_list.html's): the heading and tab, the help, the sentence of no rows, the two buttons, the sentence said
    # instead of the list while the record cannot have one ('' says nothing), one row's name for a screen reader (the
    # heading when ''), whether the panel stands on the record's own tab `tab` (a site's contacts on Contact), and a
    # field's words in a row besides its label.
    title = help_text = empty_text = add_label = save_label = pending_text = legend = ''
    on_record_tab = False
    field_labels = {}

    @classmethod
    def words(cls, obj):
        """The panel's words for `obj` (None: a new record): a list may say another `pending` for a record it does not
        apply to yet (a piece of equipment whose type takes no calibrations)."""
        return {'title': cls.title, 'help': cls.help_text, 'empty': cls.empty_text, 'add': cls.add_label,
                'save': cls.save_label, 'pending': cls.pending_text, 'legend': cls.legend or cls.title}

    @classmethod
    def field_words(cls):
        """The words of a row's fields that the template says in place of their labels: Remove for the DELETE box."""
        return {'DELETE': _('Remove'), **cls.field_labels}

    @classmethod
    def applies_to(cls, obj):
        """Whether the record has this list at all (only a feeder has calibrations)."""
        return True

    @classmethod
    def allowed(cls, request, obj):
        """Whether the person may save this list of the record, beyond editing the record (an experiment's team: its
        lead alone). The default allows it."""
        return True

    @classmethod
    def describe(cls, row):
        """One row as the activity log shows it."""
        return str(row)

    @classmethod
    def rows(cls, obj):
        return cls.formset.model.objects.filter(**{cls.formset.fk.name: obj})

    @classmethod
    def editor(cls, obj, data=None):
        """The formset of the rows a person edits, bound to what was sent (`data`)."""
        return cls.formset(data, instance=obj, prefix=cls.key)

    @classmethod
    def read(cls, obj, number=None):
        """The rows as the record's read page shows them (core/readable.py): (their formset, its page). `number`: the page
        asked for; None is the only page of a list that is not a history."""
        return cls.editor(obj), None

    @classmethod
    def summary(cls, obj, rows):
        """These `rows` of `obj` as the activity log keeps them."""
        return '; '.join(audit.names(row, cls.describe(row)) for row in rows) or None

    @classmethod
    def values(cls, user, row, fields):
        """The stored row's values from one cleaned row: the form's model fields as they are. A list whose
        rows choose something the stored row reaches through another record (a storage location's reorder
        levels choose a feed and store its item of the store) maps it here, as `user`."""
        return {name: row[name] for name in fields}

    @classmethod
    def severity(cls, obj):
        """The severity of the log entry of a change of the list: normal; a list whose change protects or endangers fish
        or food says critical (a medicine's withdrawal already given, audit F-196)."""
        return AuditLog.Severity.NORMAL

    @classmethod
    def write(cls, user, obj, formset, entity_type, **asked):
        """Saves a valid `formset` on `obj` (locked by the caller)."""
        cls.save(user, obj, formset.kept_rows(), entity_type, **asked)

    @classmethod
    def save(cls, user, obj, rows, entity_type, seen=None):
        """Replaces the stored rows with `rows` (cleaned data) and logs the change on `obj`."""
        cls.replace(user, obj, cls.rows(obj), rows, entity_type)

    @classmethod
    def replace(cls, user, obj, stored, rows, entity_type):
        """Replaces the `stored` rows with `rows` (cleaned data) and logs on `obj` what was and what came for it."""
        model, link = cls.formset.model, cls.formset.fk.name
        # The row's own fields; an inline formset adds the link to its parent to the form's fields.
        fields = [name for name in cls.formset.form._meta.fields if name != link]
        with transaction.atomic(), audit.source_language():
            before = cls.summary(obj, stored)
            stored.delete()
            made = model.objects.bulk_create([
                model(**{link: obj, 'created_by': user}, **cls.values(user, row, fields)) for row in rows
            ])
            after = cls.summary(obj, cls.rows(obj).filter(pk__in=[row.pk for row in made]))
            if before != after:
                audit.record(user, AuditLog.Action.UPDATE, obj, {str(cls.label): [before, after]},
                             entity_type=entity_type, severity=cls.severity(obj))


class RowHistory(RowList):
    """A RowList that grows for as long as the record is used (a channel's calibrations, one a week for years) and whose old
    rows are evidence. A person sees and sends the newest `recent` rows and the last ENTERED ones, to correct, and new ones:
    a row entered with a wrong, old day can be put right by the next look at the list. Every other row stays as it is, is
    never sent, and is read page by page on the record's read page. So the list has no number of rows at which the next one
    cannot be saved: the formset's `max_num` bounds one save. The formset is a HistoryFormSet, whose `moment` is the column
    the rows are ordered by; the rows have `created_at`."""

    recent = 10
    ENTERED = 3
    PAGE = 50

    @classmethod
    def newest(cls, obj):
        return cls.rows(obj).order_by(f'-{cls.formset.moment}')

    @classmethod
    def editor(cls, obj, data=None):
        rows = cls.rows(obj)
        total, shown = rows.count(), {*cls.newest(obj).values_list('pk', flat=True)[:cls.recent],
                                      *rows.order_by('-created_at', '-pk').values_list('pk', flat=True)[:cls.ENTERED]}
        formset = cls.formset(data, instance=obj, prefix=cls.key,
                              queryset=rows.filter(pk__in=shown).order_by(cls.formset.moment))
        # said with the rows by both looks (templates/crud/_row_list.html, core/formpanels.py)
        formset.older = {'text': _('The newest %(shown)d are here; the older ones are kept.') % {'shown': len(shown)},
                         'label': _('Read all %(count)d') % {'count': total}} if total > len(shown) else None
        return formset

    @classmethod
    def read(cls, obj, number=None):
        page = address.paged(cls.newest(obj).values_list('pk', flat=True), cls.PAGE, number)
        return cls.formset(instance=obj, prefix=cls.key, queryset=cls.newest(obj).filter(pk__in=list(page))), page

    @classmethod
    def write(cls, user, obj, formset, entity_type, **asked):
        """Writes the rows that were added, changed or marked for removal, and logs those alone, before and after. A changed
        row is made anew by whoever changed it; a row sent back as it was keeps who made it and when."""
        written = [form for form in formset.forms if form.has_changed() and not form.cleaned_data.get('DELETE')]
        gone = [form.instance.pk for form in (*written, *formset.deleted_forms) if form.instance.pk]
        cls.replace(user, obj, cls.rows(obj).filter(pk__in=gone), [form.cleaned_data for form in written], entity_type)


class Resource:
    """A farm tab. Subclass and set the attributes; `urls()` gives its URL patterns."""

    registry = []         # every declared tab; the tab rules in core/tests.py check each one

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        if cls.service_writes:
            dropped = cls.left_to_crud()
            if dropped:
                raise TypeError(f'{cls.__name__} has service_writes, so crud saves nothing beside the record, and it has '
                                f'{", ".join(dropped)}: the service writes those too, or the tab is not a service tab.')
        Resource.registry.append(cls)

    @classmethod
    def left_to_crud(cls):
        """What crud would save or run beside the record and does not for a tab with `service_writes`: refused when
        the tab is declared, so nothing is dropped without a word."""
        found = []
        if cls.form_class is not None and cls.model is not None:
            # the fields the form really has (`fields = '__all__'` and `exclude` too), not what its Meta spells
            found += [f'the many-to-many field {field.name} on its form (form.save_m2m)'
                      for field in cls.model._meta.many_to_many if field.name in cls.form_class.base_fields]
        if cls.row_lists:
            found.append('row lists')
        for hook in ('after_save', 'change_severity'):
            if getattr(cls, hook).__func__ is not getattr(Resource, hook).__func__:
                found.append(f'its own {hook}')
        return found

    model = None
    form_class = None
    name = ''             # _('site'), translatable like plural
    plural = ''           # _('sites')
    url_prefix = ''       # 'sites'
    search_fields = []
    list_template = ''    # extends crud/list.html and fills the `items` block
    form_template = 'crud/form.html'
    form_page = False     # its form is always a page, never the dialog: a dialog takes a page's content without its head, so
                          # a form that needs a script or a sheet of its own (the card designer) would be empty there
    icon = 'plus'         # shown in the empty list
    namespace = ''        # URL namespace; defaults to the model's app label
    actions = ('add', 'change', 'delete')   # what this tab offers besides the list
    create_view = None    # the add page's view; None is CreateView (a dialog that writes several rows has its own)
    row_lists = ()        # RowList classes edited on the record's tabs (a site's contacts)
    page_size = None      # rows per page of the list; None lists every record on one page (nested lists)
    # The read page of one record, for whoever may read the tab (`…/<id>/view/`, DetailView): every tab has one, made from
    # its form (core/readable.py); a tab with a page of its own names its template (it extends crud/detail.html).
    detail_template = 'crud/record.html'
    read_private = ()     # the private_fields that page shows all the same: what who may read the record may read (the
                          # phone of a site's contact); a person's own words are never named here
    read_first = ''       # the inner tab that page starts with (a site's contacts); '' keeps the form's order
    private_fields = ()   # form fields holding a person's own text (a leave reason): the activity log says
                          # "Private text" for a filled one and never stores the words
    mounts = ()           # Mount: the other places the tab is served, its rows there narrowed by `scoped`
    # The list in the new look (core/listprops.py): `list_rows(view, objects, context)` gives its table (a classmethod;
    # None keeps the classic list in the new look too). The search box's placeholder and the empty list's sentence when
    # the tab's list template has its own (its blocks `search_placeholder` and `empty_text`): the same msgid.
    list_rows = None
    list_above_next = ''      # a template the server draws above the new look's list (a safety notice the classic list
                              # draws in its `above` block: Alarm recipients' names); '' for none
    list_template_next = ''   # the new look's page of a tab whose list is not a table (Shift planning settings), drawn by
                              # the server from the same context; '' for none
    list_next_props = None    # its island's props, when the page is an island: (view, objects, context) -> dict
    search_placeholder = ''
    empty_text = ''
    # What a person may sort the list by, pressing a column's head (core.query.Sorting): {the column's key in `list_rows`: a field's
    # path, an expression or an annotation}. Empty where the order has a meaning (a tree, a ladder of limits).
    list_heads = ()           # what the phone's choice calls the columns `list_sorts` names, [(key, label)], on a page the server draws
    list_sorts = {}
    # For a list that opens on a part of its records (a tab, the last days): the query that shows them all, '' where no one
    # query does. None: it opens on all of them, so an empty one has none yet.
    all_at = None

    # --- names derived from the model -------------------------------------------------------
    @classmethod
    def perm(cls, action):
        meta = cls.model._meta
        return f'{meta.app_label}.{action}_{meta.model_name}'

    @classmethod
    def url_name(cls, action, mount=None):
        return mounted_name(f'{cls.namespace or cls.model._meta.app_label}:{cls.model._meta.model_name}_{action}', mount)

    @classmethod
    def menu_place(cls, mount=None):
        """Where the tab's page sits in the menu: the entry read with its permission or, under a mount, the entry of its
        mounted list (one permission has an entry in each panel then)."""
        if mount is not None:
            return navigation.page(cls.url_name('list', mount))
        return navigation.place(cls.perm('view'))

    @classmethod
    def group(cls, mount=None):
        """The menu heading the tab's page sits under, shown above its title: its group, e.g. _('Facility'), or the
        section of an entry in a group without a label (navigation.Place.heading)."""
        return cls.menu_place(mount).heading

    @classmethod
    def title(cls, mount=None):
        """The page's heading: the menu entry's label, so the page is called what the menu calls it
        (e.g. Tanks, ponds & cages, whose records are units)."""
        return cls.menu_place(mount).entry.label

    @classmethod
    def allows(cls, action):
        return action == 'view' or action in cls.actions

    @classmethod
    def copies(cls):
        """Whether a new record can start as a copy of one: the New form filled in from it (`?copy=`), checked, saved and
        logged as any new record. The tab's form says which fields are taken over (TabbedForm.copied)."""
        return cls.allows('add') and bool(getattr(cls.form_class, 'copied', ()))

    @classmethod
    def goes_on(cls):
        """Whether the New form offers to save and begin the next one (TabbedForm.again)."""
        return cls.allows('add') and (cls.copies() or getattr(cls.form_class, 'again', None) is not None)

    @classmethod
    def entity_type(cls):
        """How the activity log names this kind of record: its English name, shown translated."""
        return audit.english(cls.name or audit.entity_type_of(cls.model))

    # --- extension points ---------------------------------------------------------------------
    @classmethod
    def queryset(cls):
        return cls.model._default_manager.all()

    @classmethod
    def list_queryset(cls, request):
        """The records the list starts from, before its search and filters: the live ones (queryset). A tab
        whose records are voided rather than deleted can show the voided ones too when asked."""
        return cls.queryset()

    @classmethod
    def scoped(cls, request, objects):
        """The records the person may reach at all: `objects` narrowed to the rows their relationship to the
        data allows (HR: their own team). The role matrix says which verbs; this says which rows. A record
        outside it does not exist for them: its page, its edit, its delete and its lists are a 404, whatever
        the address or the query. The default is every row. It is applied to the list, to every record
        lookup and to the locks a save takes, so a rule written here holds on every verb. Under a mount
        (`mount_of(request)`) it narrows to the mount's rows as well."""
        return objects

    @classmethod
    def allowed(cls, request, obj, action):
        """Whether the person may `action` ('change' or 'delete') this record they can reach: the verbs and the rows are
        settled by the role and `scoped`; this is for a rule about the record itself (HR: not one's own attendance or plan).
        The default allows it."""
        return True

    @classmethod
    def visible(cls, request):
        """Every live record of the tab the person may reach: `queryset` narrowed by `scoped`."""
        return cls.scoped(request, cls.queryset())

    @classmethod
    def form(cls, request, *args, **kwargs):
        """The tab's form; override to hand it more, e.g. who is editing."""
        return cls.form_class(*args, **kwargs)

    @classmethod
    def edit_extras(cls, request, obj):
        """Extra context for the edit page: the formsets of its row lists, and whatever a tab adds."""
        return {rows.key: rows.editor(obj) for rows in cls.row_lists if rows.applies_to(obj)}

    # The context of the edit page (edit_extras) that `next_panels` draws, besides the formsets of its row lists.
    next_extras = frozenset()

    @classmethod
    def next_panels(cls, view, form, obj, extra):
        """The new look of what the tab's own form template (form_template) adds to crud/form.html: its panels as
        core/formpanels.py words them, from the page's context `extra` (edit_extras, a refused list's formset). None keeps
        the classic page in the new look (a template not ported); the shared template adds nothing."""
        return [] if cls.form_template == 'crud/form.html' else None

    @classmethod
    def next_after(cls, form):
        """The new look of what the tab's own form template says after the record's fields, inside its form (crud/form.html's
        `after_fields`: the alarm rule's Try it): blocks of core/formpanels.py."""
        return []

    @classmethod
    def snapshot(cls, obj):
        """What the audit log compares before and after a save: the form's fields under its labels."""
        return audit.snapshot(obj, tab_fields(cls.form_class.tabs), getattr(cls.form_class.Meta, 'labels', {}),
                              private=cls.private_fields)

    @classmethod
    def recorded(cls, obj):
        """The snapshot as the audit log stores it, built in the source language."""
        with audit.source_language():
            return cls.snapshot(obj)

    @classmethod
    def change_severity(cls, before, obj):
        """The severity of the log entry of an edit, from the record as stored before it (`before`) and as saved (`obj`):
        normal; an edit that turns off something protecting fish says critical (a default sensor alarm rule switched
        off, sensors/resources.py), as the activity log shows apart."""
        return AuditLog.Severity.NORMAL

    @classmethod
    def after_save(cls, request, obj, created):
        """Runs inside the save transaction, after the audit row; e.g. invite a new user. A ValidationError raised here
        rolls the save back and is shown on the form (a rule checked under a lock the form could not hold). Never run
        for a tab whose service writes its records (`service_writes`): the service does what follows its write."""

    # One writer (the architecture audit of 26.11.2026, H-5): the records of a tab with `service_writes` are written by
    # their area's service only, never by crud beside it. crud reads the form (the fields, their parsing and the model's
    # own checks), the verb, the scope, the record's lock and its version, and then hands the write to these, which call
    # the service: it checks its rules itself, locks in its own order and writes its own audit row. A ValidationError
    # it raises is shown on the form, each message on its field when the field is there; a PermissionDenied is a 403.
    # crud saves nothing beside the record for such a tab (no form.save_m2m, no row list, no change_severity, no
    # after_save): a tab that has one of them is refused when it is declared (left_to_crud).
    service_writes = False

    @classmethod
    def create_record(cls, request, form):
        """The new record from the valid `form`, written by the service; returns it."""
        raise NotImplementedError(f'{cls.__name__} has service_writes and offers Create: say which service writes it')

    @classmethod
    def unchanged(cls, request, form, current):
        """An edit page saved with nothing changed (nothing is written, UpdateView): what its save would still tell, told
        (a roster cell's warnings), or a refusal its save would still give (a decided leave request), as a ValidationError
        (reviews R10-4, R10-5). Nothing by default."""

    @classmethod
    def change_record(cls, request, form, current):
        """The edit `form` asks of `current` (the record as locked now, its version checked), written by the service;
        returns the saved record."""
        raise NotImplementedError(f'{cls.__name__} has service_writes and offers Edit: say which service writes it')

    @classmethod
    def delete_record(cls, request, record, seen):
        """Deletes (voids) `record`, as the person reached it, through the service. `seen` is the version the
        confirmation posted ('' when none): the service asks its own rules first (the record's, the reach of its day)
        and then, last and under its own lock, whether the record is still the one confirmed
        (core.confirmed.as_confirmed)."""
        raise NotImplementedError(f'{cls.__name__} has service_writes and offers Delete: say which service deletes it')

    @classmethod
    def after_commit(cls, request, obj, created):
        """Runs once the save's transaction has committed, before the page is answered: for what must not happen
        inside it, or for a record that might still be rolled back (handing a new user's invitation to the mail
        worker). Not called for a save that failed. It cannot undo the save. "After the commit" holds while no
        transaction wraps the whole request: ATOMIC_REQUESTS is refused for that (core.E006)."""

    # When a save may ask something first (`edited`, below): the template the edit page shows the question with, and the
    # name of the box that answers it.
    question_template = None
    question_field = None

    @classmethod
    def edited(cls, request, record, write, seen):
        """Makes an edit of `record` (as read before the edit, not locked yet): `write()` as it is, which locks the
        record, checks that it has not changed since and saves it. A tab whose records feed a rule that must ask
        before a change stands wraps it (the medicine withdrawal: farm.health.withdrawal.guarded), locking what the
        rule reads before `write()` locks the record; `seen` is the value of the edit form's box for that question.
        A refusal is a ValidationError, shown on the form with what it carries (`change`, as `question` in the
        page)."""
        return write()

    @classmethod
    def search(cls, objects, query):
        """The records that match what was typed in the list's search box: by default those with the
        text in one of `search_fields`, or whose text of the product's own (core.seeded) the page says so. A tab with a
        better search (full text, ranked) overrides it."""
        return objects.filter(matching(query, *cls.search_fields) | seeded.matching(cls.model, query, cls.search_fields))

    @classmethod
    def losing(cls, obj):
        """For a tab whose records are erased outright (no delete plan): the records that lose this one with its delete, for
        the confirmation to name: [{'label', 'link', 'records'}] (a role's holders: "Users that lose their role")."""
        return []

    @classmethod
    def erase(cls, request, obj):
        """For such a tab, inside the delete's transaction before the record goes: takes it off what holds it, writing each
        one's own log entry; returns the changes of the record's own delete entry, or None."""
        return None

    @classmethod
    def filter_list(cls, request, objects):
        """Narrows the list by the tab's own filters; returns the objects and context for the filter bar."""
        return objects, {}

    @classmethod
    def filtered_out(cls, request, everything):
        """Whether a list without a row is empty by what its address chose (a filter, a tab) and not because there is nothing
        of its kind yet (FAC-9: a filter nothing matched said "No units yet"). `everything`: the list before the search and
        the filters, as the person may reach it."""
        if cls.all_at is None and not cls.filters_asked(request):
            return False
        return everything.exists() if isinstance(everything, models.QuerySet) else bool(everything)

    @classmethod
    def counted(cls, everything, context):
        """How many records there are before the search and the filters, of those the person may reach (and of the part of them the
        page shows, for a tab with views: `context`)."""
        return everything.count() if isinstance(everything, models.QuerySet) else len(everything)

    @staticmethod
    def filters_asked(request):
        return any(value for key, value in request.GET.items() if key not in ('q', 'page', LOOK))

    @classmethod
    def way_back(cls, request, list_url):
        """The link a list its filters left empty leads back with, {'href', 'label'}: to all its records where it opens on a
        part of them (`all_at`), else to the list without its filters; None when it stands there already."""
        if cls.all_at:
            return {'href': f'{list_url}?{cls.all_at}', 'label': _('Show all %(plural)s') % {'plural': cls.plural}}
        return {'href': list_url, 'label': _('Clear filters')} if cls.filters_asked(request) else None

    @classmethod
    def list_filters(cls, view, context):
        """The list's filters in the new look (core.listprops.choice), from the values `filter_list` put in `context`."""
        return []

    @classmethod
    def detail_extras(cls, request, obj):
        """Extra context for the read page (detail_template)."""
        return {}

    @classmethod
    def read_words(cls, obj):
        """{field: words or a list of words} for a field whose value the read page cannot say by its box (a card template's
        layout)."""
        return {}

    @classmethod
    def read_parts(cls, request, obj):
        """What the record keeps besides its form and its row lists, as parts of the read page (core.readable.part): a
        feeding protocol's table."""
        return []

    # --- URLs ---------------------------------------------------------------------------------
    @classmethod
    def urls(cls):
        """The tab's routes, then the same routes under each of its mounts (named with the mount's key first)."""
        return [route for mount in (None, *cls.mounts) for route in cls.routes(mount)]

    @classmethod
    def routes(cls, mount=None):
        p = mount.url_prefix if mount is not None else cls.url_prefix
        n = (f'{mount.key}_' if mount is not None else '') + cls.model._meta.model_name
        pk = 'uuid:pk' if isinstance(cls.model._meta.pk, models.UUIDField) else 'int:pk'

        def view(view_class, **initkwargs):
            return serve_mounted(view_class.as_view(resource=cls, **initkwargs), mount)
        routes = {
            'list': path(f'{p}/', view(ListView), name=f'{n}_list'),
            'add': path(f'{p}/new/', view(cls.create_view or CreateView), name=f'{n}_create'),
            'change': path(f'{p}/<{pk}>/', view(UpdateView), name=f'{n}_edit'),
            'delete': path(f'{p}/<{pk}>/delete/', view(DeleteView), name=f'{n}_delete'),
        }
        rows = [path(f'{p}/<{pk}>/{row_list.key}/', view(RowListView, rows=row_list),
                     name=f'{n}_{row_list.key}') for row_list in cls.row_lists] if cls.allows('change') else []
        detail = [path(f'{p}/<{pk}>/view/', view(DetailView), name=f'{n}_detail')]
        return [route for action, route in routes.items() if action == 'list' or cls.allows(action)] + rows + detail


class ResourceView:
    resource = None
    action = 'view'

    @classmethod
    def as_view(cls, **initkwargs):
        def view(request, *args, **kwargs):
            self = cls()
            for key, value in initkwargs.items():
                setattr(self, key, value)
            self.request = request
            if not self.resource.allows(self.action) or not request.user.has_perm(self.resource.perm(self.action)):
                raise PermissionDenied
            handler = getattr(self, request.method.lower(), None)
            if handler is None:
                return HttpResponse(status=405)
            return handler(request, *args, **kwargs)
        return view

    @classmethod
    def as_page(cls, resource, request):
        """An instance for reuse from another view that already checked its own permission."""
        self = cls()
        self.resource, self.request = resource, request
        return self

    @property
    def mount(self):
        return mount_of(self.request)

    def url(self, action, *args):
        """The address of one of the tab's routes, under the mount the page came by."""
        return reverse(self.resource.url_name(action, self.mount), args=args)

    def copy_url(self, obj):
        """The address of the New form filled in from `obj`."""
        return f"{self.url('create')}?{urlencode({COPY: obj.pk})}"

    def context(self, **extra):
        r, user = self.resource, self.request.user
        return {
            'resource': r, 'name': r.name, 'plural': r.plural, 'group': r.group(self.mount),
            'title': r.title(self.mount), 'empty_icon': r.icon,
            'list_url': self.url('list'),
            'create_url': self.url('create') if r.allows('add') else '',
            **{f'can_{action}': r.allows(action) and user.has_perm(r.perm(action))
               for action in ('add', 'change', 'delete')},
            **extra,
        }

    def get_object(self, pk):
        obj = get_object_or_404(self.resource.visible(self.request), pk=pk)
        if self.action in ('change', 'delete') and not self.resource.allowed(self.request, obj, self.action):
            raise PermissionDenied
        return obj

    def history(self, obj):
        """The record's latest entries of the activity log, by the record itself and never by its name of today, which a
        rename changes (COR-6), and the address of all of them for who may open the log."""
        entity = self.resource.entity_type()
        url = f"{reverse('core:activity_log')}?{urlencode({'record': f'{entity}:{obj.pk}'})}" \
            if self.request.user.has_perm('core.view_auditlog') else ''
        return {'history': audit.about(entity, obj.pk)[:20], 'history_url': url}

    def locked_object(self, pk):
        """The record, locked for the caller's transaction (not the rows it is joined to); 404 when it was deleted or
        left the person's reach since the page was opened (F-009: not a server error)."""
        return get_object_or_404(self.resource.visible(self.request).select_for_update(of=('self',)), pk=pk)


# NONE (core.widgets, imported above): a list filter's value for "records without one" (production departments
# without a site), the value a DependentSelect's source takes for the same.


def offered(request, param, choices, every=None):
    """The records a filter offers (`choices`, a queryset of those with a row on the list), and the one chosen in the `param`
    query parameter when it has none (core.query.named): `filter_by` takes them. `every`: all it may name, else every live one."""
    return address.named(request.GET.get(param, ''), choices, choices.model.objects if every is None else every)[1]


def filter_by(request, objects, param, choices, lookup, allow_none=False):
    """Narrows `objects` to the value chosen in the `param` query parameter: a record of `choices` (a
    queryset, or a list: `offered`) or one of `choices` given as (value, label) pairs; or (`allow_none`) to those without
    one. Anything else, a stale or malformed value, shows everything.
    Returns the objects and the value the filter shows as chosen."""
    chosen = request.GET.get(param, '')
    if allow_none and chosen == NONE:
        return objects.filter(**{f'{lookup}__isnull': True}), chosen
    if isinstance(choices, models.QuerySet):
        allowed = {str(pk) for pk in choices.values_list('pk', flat=True)}
    else:
        allowed = {str(each.pk if isinstance(each, models.Model) else each[0]) for each in choices}
    if chosen in allowed:
        return objects.filter(**{lookup: chosen}), chosen
    return objects, ''


class ListView(ResourceView):
    def get(self, request):
        query = request.GET.get('q', '').strip()
        objects = self.resource.list_queryset(request)
        if isinstance(objects, models.QuerySet):
            # A tab whose list is not a queryset (a union of two kinds, a week) narrows it to the rows the person may
            # reach in its own read; it cannot be narrowed afterwards.
            objects = self.resource.scoped(request, objects)
        everything = objects
        if query:
            objects = self.resource.search(objects, query)
        objects, filters = self.resource.filter_list(request, objects)
        sorting = address.Sorting(request, self.resource.list_sorts)
        objects = sorting.applied(objects)
        if isinstance(objects, models.QuerySet):
            # A tab that returns a list, e.g. in tree order, has put it in its order itself.
            objects = address.ordered(objects)
        page = None
        if self.resource.page_size:
            # Paged on the server, after the search and the filters; the page links keep both.
            page = address.paged(objects, self.resource.page_size, request.GET.get('page'))
            objects = page.object_list
        kept = request.GET.copy()
        kept.pop('page', None)
        # What a new search keeps, as pairs: a template's `request.GET.items` is the parameter named items, if one is given.
        context = self.context(objects=objects, query=query, page=page, pager_query=kept.urlencode(),
                               filtered_out=not objects and self.resource.filtered_out(request, everything),
                               way_back=self.resource.way_back(request, self.url('list')),
                               sorting=sorting,
                               sort_by=sorting.choice([listprops.column(key, str(label)) for key, label in self.resource.list_heads]),
                               kept=[(key, value) for key, values in kept.lists() if key != 'q' for value in values], **filters)
        if self.resource.list_rows is not None and is_next(request):
            # The new look's list page (core/listprops.py): the same rows, read by the same view, drawn by the island.
            context['shown_of'] = (len(objects) if page is None else page.paginator.count, self.resource.counted(everything, context))
            return render_page(request, 'crud/list_next.html',
                               {**context, 'props': listprops.list_props(self, objects, context),
                                'list_above': self.resource.list_above_next})
        if self.resource.list_template_next and is_next(request):
            props = self.resource.list_next_props(self, objects, context) if self.resource.list_next_props else None
            if page is not None and context.get('sort_by') is not None:
                context['count'] = listprops.counted(page.paginator.count, self.resource.counted(everything, context))
            return render_page(request, self.resource.list_template_next, {
                **context, 'props': props, 'head': listprops.head(listprops.main_action(self, context), context.get('head_others', ()))})
        return render_page(request, self.resource.list_template, context)


class FormView(ResourceView):
    def page(self, form, obj=None, **extra):
        """The record's form as a page. `form_action` is where the record's own form posts: its edit address, or the
        create address for a new record, never "the address of this page": the page is also shown from another address
        (a refused row list, a protocol's table, an experiment's team: `UpdateView.as_page`), and the record's Save
        then went to that address and failed (flow fault B-04)."""
        r = self.resource
        if r.form_page and is_modal(self.request) and self.request.method == 'GET':
            return HttpResponse(status=204, headers={'X-Modal-Redirect': self.request.get_full_path()})
        history, read_url = {'history': [], 'history_url': ''}, ''
        if obj is not None:
            history = self.history(obj)
            read_url = self.url('detail', obj.pk) if obj.pk is not None else ''
            extra = {**r.edit_extras(self.request, obj), **extra}
        # A tab without the route (it cannot be edited, or created) never shows this form from another address.
        if obj is not None and obj.pk is not None and r.allows('change'):
            action = self.url('edit', obj.pk)
        else:
            action = self.url('create') if obj is None and r.allows('add') else self.request.path
            if obj is None and getattr(form, 'copy_of', None) is not None:
                action = self.copy_url(form.copy_of)        # drawn again (a draft, a refusal), it says what it is still
        panels = r.next_panels(self, form, obj, extra) if not is_modal(self.request) and is_next(self.request) else None
        if formprops.drawable(r, form, extra, panels):
            # The new look's record form (core/formprops.py): the same form, view and address, drawn by the island, with
            # the panels the tab's own template adds (core/formpanels.py) and the question a refused save asks.
            return render_page(self.request, 'crud/form_next.html', self.context(
                form=form, object=obj, read_url=read_url, props=formprops.record_form_props(
                    self.request, form, action=action, name=r.name, obj=obj, list_url=self.url('list'),
                    delete_url=self.url('delete', obj.pk) if obj is not None and obj.pk is not None and r.allows('delete')
                    and self.request.user.has_perm(r.perm('delete')) and r.allowed(self.request, obj, 'delete') else '',
                    **history, open_tab=extra.get('open_tab', ''), panels=panels, after=r.next_after(form),
                    again=formprops.again(_('Create and add another')) if obj is None and r.goes_on() else None,
                    question=formpanels.question(extra.get('withdrawal_change')) if extra.get('question_template') else None)))
        # The words of the tab's row lists (RowList.words): one source for both looks, read by crud/_row_list.html and
        # farm/_contacts.html as `row_words.<key>`.
        row_words = {rows.key: formpanels.template_words(formpanels.list_words(rows, obj)) for rows in r.row_lists}
        return render_page(self.request, r.form_template, self.context(
            form=form, object=obj, **history, read_url=read_url, form_action=action, row_words=row_words, **extra))

    def draft_page(self, form, obj=None):
        """The form rendered again from a draft (TabbedForm.refresh_on), open on the tab of the field
        whose change asked for it: the draft marker carries that field's name."""
        return self.page(form, obj, open_tab=form.tab_of(self.request.POST.get(DRAFT, '')))


class CreateView(FormView):
    action = 'add'

    def get(self, request):
        source = self.copied()
        if source is None and self.resource.copies() and COPY in request.GET:
            raise Http404                    # deleted, hidden from the person or never there: one answer
        if source is None and self.resource.goes_on():
            last = self.named(AFTER)         # the one made just before; gone by now, the form starts as any new one
            if last is not None:
                return self.page(self.new_form(None, after=last))
        return self.page(self.new_form(source))

    def copied(self):
        """The record the address names for the new one to start as (`?copy=`), of those the person may read; else None."""
        return self.named(COPY) if self.resource.copies() else None

    def named(self, parameter):
        """The record a parameter of the address names, of those the person may read; else None."""
        r, pk = self.resource, self.request.GET.get(parameter)
        if not pk or not self.request.user.has_perm(r.perm('view')):
            return None
        try:
            return r.visible(self.request).filter(pk=pk).first()
        except ValidationError:              # not an id
            return None

    def new_form(self, source, *args, **kwargs):
        """The form, blank, of a copy, drawn again from a draft or of what was sent; one that asks for a site first starts
        with the person's own (core.asking.own_site)."""
        r, blank = self.resource, source is None and not args
        mine, said = asking.own_site(r.form_class, self.request.user) if blank else ({}, '')
        form = r.form(self.request, *args, **kwargs, **({'initial': mine} if mine else {}),
                      **({'copy_of': source} if source is not None else {}))
        for name, value in mine.items():
            if name in form.fields and name not in getattr(form, 'suggested', {}):
                asking.say_filled(form, name, value, said)
        return form

    def created(self, obj):
        """Where the person goes once the record exists: its edit page when they may edit it; else its read
        page. A person whose role creates and does not edit (a worker filing a leave request) was
        sent to the edit page and met a refusal (flow fault M-18). One who pressed "Create and add another": to the next New
        form."""
        r, request = self.resource, self.request
        if formprops.AGAIN in request.POST and r.goes_on():
            return done(request, self.copy_url(obj) if r.copies() else f"{self.url('create')}?{urlencode({AFTER: obj.pk})}", stay=True)
        if r.allows('change') and request.user.has_perm(r.perm('change')) and r.allowed(request, obj, 'change'):
            return done(request, self.url('edit', obj.pk), stay=True)
        return done(request, self.url('detail', obj.pk))

    def refused(self, form):
        """The form again after a refusal at the save (the database, the service, a rule under a lock): 422, as an
        edit's refusal answers; a form that is not valid is the page again as before."""
        response = self.page(form)
        response.status_code = 422
        return response

    def post(self, request):
        # A copy's record may be gone by now: what was typed is saved all the same.
        r, source = self.resource, self.copied()
        if DRAFT in request.POST:    # TabbedForm.refresh_on: the form again with what was entered
            return self.draft_page(self.new_form(source, draft=request.POST))
        form = self.new_form(source, request.POST, request.FILES)
        # Looked up before the form is checked again: a second sending would be refused as a clash with its own first
        # record (a code taken).
        sent = form.sent_before()
        if sent is None and not form.is_valid():
            # Asked again: sent twice at once (a double press), the first sending saved while this one was checked, and
            # what the checks refuse (the code taken) is the record it has just made (COR-V1).
            sent = form.sent_before()
            if sent is None:
                return self.page(form)
        if sent is None:
            try:
                with transaction.atomic():
                    if r.service_writes:
                        obj = r.create_record(request, form)
                        form.note_sent(obj)
                    else:
                        obj = form.save(commit=False)
                        for field in ('created_by', 'updated_by'):
                            if hasattr(obj, field):
                                setattr(obj, field, request.user)
                        softdelete.lock_parents(obj)
                        obj.save()
                        form.note_sent(obj)
                        form.save_m2m()
                        audit.record_create(request.user, obj, r.recorded(obj), entity_type=r.entity_type())
                        r.after_save(request, obj, created=True)
            except IntegrityError as error:
                # The same form sent twice at once: the other request's insert held the key's unique index until it
                # committed, so its record is there now.
                sent = form.sent_before()
                if sent is None:
                    # Two people saving the same record at once both pass the form's checks; the database's constraint
                    # refuses the second, and it is told why on the form instead of a server error; so is a rule the
                    # database holds across tables (a unit in a department being deleted, farm 0030). Any other
                    # refusal is a fault.
                    if not (constraint_error(form, error) or trigger_refusal(form, error)):
                        raise
                    form.instance._state.adding = True     # the page is the new-record form again
                    return self.refused(form)
            except ValidationError as error:
                # Its key stands for a record of another kind (EntryKey.note), the service refused it, or a rule
                # `after_save` checks under its lock refused it: nothing was written. Unless it is this form's own first
                # sending, saved meanwhile, that is in the way (COR-V1).
                sent = form.sent_before()
                if sent is None:
                    refusal_on_form(form, error)
                    form.instance._state.adding = True
                    return self.refused(form)
            else:
                r.after_commit(request, obj, created=True)
                # Translators: %(name)s is the kind of record, capitalised (e.g. Site); %(object)s is the record.
                flash(request, _('%(name)s “%(object)s” created.'), r, obj)
                return self.created(obj)
        # Sent before: the record the first sending created, as that sending showed it.
        if getattr(sent, 'is_deleted', False):
            return done(request, self.url('list'))
        return self.created(sent)


class Crossed(Exception):
    """The record changed between the edit's first read and its lock: the edit crossed another one."""


class Clashed(Exception):
    """The edit's save met a database constraint another save just took (two records given one code): the form says
    which (F-034)."""


# The entries of the activity log that step a record's version: a change of its values, its delete and restore, a void.
VERSION_STEPS = (AuditLog.Action.UPDATE, AuditLog.Action.DELETE, AuditLog.Action.RESTORE, AuditLog.Action.VOID)


def own_changes_since(request, current, seen):
    """Whether the changes of `current` since the version its form was opened at (`seen`, as posted) were the person's:
    they changed it last, and none of the activity log's newest entries that step this record's version, one a version
    since (its own kinds only, reviews D6-2, D7-1: never an account's entry on a role of the same number, never an
    invitation), is anyone else's. An edit page's save steps a version only for a change, and leaves its entry: an edit
    that changes nothing writes nothing, whether the tab or its service writes it (UpdateView, held for every tab by
    core.tests_noop_edits), and a person's placement saved alone is logged on the person too
    (hr.services.change_employee): so the window ends at the form's own version (reviews R8-1, R9-1). A version stepped
    elsewhere without an entry on the record (a service called from another page) lets the window reach an older entry,
    said as someone else's change: the safe side. No version posted cannot be told, and is someone else's too."""
    try:
        since = current.version - int(seen)
    except (TypeError, ValueError, AttributeError):
        return False
    if since < 1 or getattr(current, 'updated_by_id', None) != request.user.pk:
        return False
    entries = (audit.about(audit.entity_types(type(current)), current.pk).filter(action__in=VERSION_STEPS)
               .order_by('-created_at').values_list('user_id', flat=True)[:since])
    return all(user == request.user.pk for user in entries)


def resent_unchanged(resource, request, current):
    """Whether an edit sent again holds what is stored (reviews D6-1, D6-2, D7-2): the form bound to the sending, with
    the record as stored, is valid, and none of the fields the person can change differs from what the page shows for the
    record now: the form unbound on the stored record, its initial from the record and from the form's own __init__ (a
    person's placement, an account's language, a piece of equipment's systems), never from a hidden copy of a first value
    the page may post. A hidden field and the tick of a question are not the person's to change. A field the page would
    not draw, or one that cannot tell, answers that it changed: the safe side, said as a change that was not saved."""
    form = resource.form(request, request.POST, request.FILES, instance=current)
    if not form.is_valid():
        return False
    stored = type(current)._default_manager.get(pk=current.pk)
    return not differing(resource, request, form, stored,
                         lambda name, field: field.widget.is_hidden or name.endswith('_ack'))


def differing(resource, request, form, stored, leave_out=None):
    """The fields of a bound edit `form` whose value differs from what the page shows for the `stored` record: the form
    unbound on it (its initial from the record and from the form's own __init__), never a hidden copy of a first value
    the page may post. Only the fields the page draws count (a tabbed form's tabs: a field in its Meta that no tab draws
    posts nothing, review R8-3); a field the unbound form does not have counts as differing. Never the form's bookkeeping
    (its version or its mark, its key); `leave_out(name, field)`: more fields not to count."""
    shown = resource.form(request, instance=stored)
    tabs = getattr(form, 'tabs', None)
    drawn = set(tab_fields(tabs)) if tabs else None
    return [name for name, field in form.fields.items()
            if name not in ('version', ENTRY_KEY, SHOWN) and (drawn is None or name in drawn)
            and not (leave_out and leave_out(name, field))
            and (name not in shown.fields
                 or field.has_changed(shown.get_initial_for_field(shown.fields[name], name), form[name].data))]


class UpdateView(FormView):
    action = 'change'

    def get(self, request, pk):
        obj = self.get_object(pk)
        return self.page(self.resource.form(request, instance=obj), obj)

    def crossed(self, request, pk, form):
        """An edit whose record changed since its form was opened. When every change since was the person's own
        (`own_changes_since`), it is most likely their own earlier save of this form, one they stopped (Esc) after it had
        reached the server (review D5-5): what they send now is what is stored (`resent_unchanged`), "already saved",
        and back to the list as a save is; or it differs, or cannot be told, and the form shows their stored version to
        make the change again. A change by anyone else in between is said as before: someone else changed it. Either way
        what they had entered (`form`, as sent) is said beside it, as far as it is not what is stored: nobody has to
        remember it."""
        r = self.resource
        current = self.get_object(pk)
        if own_changes_since(request, current, request.POST.get('version')):
            if resent_unchanged(r, request, self.get_object(pk)):
                messages.info(request, _('Already saved; nothing more was saved.'))
                return done(request, self.url('list'))
            say, sentence = messages.warning, own_save_crossed(r.name)
        else:
            say, sentence = messages.error, changed_meanwhile(r.name)
        say(request, not_saved(sentence, readable.entered(form, differing(r, request, form, current), r.read_words(current))))
        return done(request, self.url('edit', pk))

    def post(self, request, pk):
        r = self.resource
        obj = self.get_object(pk)
        if DRAFT in request.POST:    # TabbedForm.refresh_on: the form again with what was entered
            return self.draft_page(r.form(request, instance=obj, draft=request.POST), obj)
        form = r.form(request, request.POST, request.FILES, instance=obj)
        if not form.is_valid():
            return self.page(form, obj)
        versioned = 'version' in form.fields
        try:
            with transaction.atomic():
                # What the edit may reach is worked out from the record as read here, and what it reaches is locked
                # first (Resource.edited: the fish before the record, as a stock operation locks them). The record is
                # locked in write(): changed meanwhile (its version moved), the edit is refused as any edit that
                # crossed another; deleted meanwhile, it is not found (404, F-009).
                read = get_object_or_404(r.visible(request), pk=pk)

                def write():
                    current = self.locked_object(pk)
                    if versioned and not unchanged(form.cleaned_data.get('version'), current) \
                            or not unchanged(getattr(read, 'version', None), current):
                        raise Crossed
                    if not differing(r, request, form, current):
                        # nothing changed: nothing written, no version stepped, nothing to log, by the tab's own write
                        # or its service's alike (reviews R8-1, R9-1): every step of a version through an edit page
                        # leaves its entry, which an edit sent again is judged by (own_changes_since); what its save
                        # would still say is said (Resource.unchanged)
                        r.unchanged(request, form, current)
                        return current
                    # A record without a version (an account, a role) says by the form's mark whether it is still what
                    # the person saw: saved over, a role a colleague had just given was gone without a word (0-G5). A
                    # sending without a mark is let through.
                    shown = form.cleaned_data.get(SHOWN)
                    if shown and shown != r.form(request, instance=current).mark():
                        raise Crossed
                    if r.service_writes:
                        return r.change_record(request, form, current)
                    before = r.recorded(current)
                    obj = form.save(commit=False)
                    if versioned:
                        obj.version = current.version + 1
                    if hasattr(obj, 'updated_by'):
                        obj.updated_by = request.user
                    softdelete.lock_parents(obj, before=current)
                    try:
                        with transaction.atomic():
                            obj.save()
                    except IntegrityError as error:
                        # Two people giving two records the same code at once both pass the form's checks; the
                        # database's constraint refuses the second, told on the form as on a new record (F-034). Any
                        # other refusal goes on to the trigger check below.
                        if not constraint_error(form, error):
                            raise
                        raise Clashed from None
                    form.save_m2m()
                    audit.record_update(request.user, obj, before, r.recorded(obj), entity_type=r.entity_type(),
                                        severity=r.change_severity(current, obj))
                    r.after_save(request, obj, created=False)
                    return obj

                obj = r.edited(request, read, write,
                               request.POST.get(r.question_field, '') if r.question_field else None)
        except Clashed:
            return self.page(form, self.get_object(pk))
        except Crossed:
            return self.crossed(request, pk, form)
        except ValidationError as error:
            # The save asked something first (Resource.edited), or the service refused it: the form again with the
            # question or the reason, nothing saved.
            refusal_on_form(form, error)
            response = self.page(form, self.get_object(pk), withdrawal_change=getattr(error, 'change', None),
                                 question_template=r.question_template)
            response.status_code = 422
            return response
        except IntegrityError as error:
            # A rule the database holds across tables refused the change: said on the form, nothing saved.
            if not trigger_refusal(form, error):
                raise
            return self.page(form, self.get_object(pk))
        r.after_commit(request, obj, created=False)
        # Translators: %(name)s is the kind of record, capitalised (e.g. Site); %(object)s is the record.
        flash(request, _('%(name)s “%(object)s” saved.'), r, obj)
        return done(request, self.url('list'))


class DetailView(ResourceView):
    """One record as a person who may read the tab sees it: what its form holds and its history (core/readable.py), or the
    tab's own page (Resource.detail_template); with links to edit and delete it for those who may do so to this record."""

    def get(self, request, pk):
        r = self.resource
        obj = self.get_object(pk)
        urls = {f'{action}_url': self.url(action, obj.pk) for action in ('edit', 'delete')
                if r.allows({'edit': 'change'}.get(action, action))}
        context = {**self.context(), **urls}
        for action in ('change', 'delete'):
            context[f'can_{action}'] = context[f'can_{action}'] and r.allowed(request, obj, action)
        if context['can_add'] and r.copies():
            context['copy_url'] = self.copy_url(obj)
        if r.detail_template == Resource.detail_template:
            parts = readable.parts(r, request, obj)
            context.update(parts=parts, empties=readable.empties(parts), **self.history(obj))
        return render_page(request, r.detail_template, {**context, 'object': obj, **r.detail_extras(request, obj)})


class DeleteView(ResourceView):
    action = 'delete'

    def get(self, request, pk):
        obj = self.get_object(pk)
        plan = plan_delete(obj) if isinstance(obj, AuditedModel) else None
        losing = self.resource.losing(obj) if plan is None else []
        if not is_modal(request) and is_next(request):
            return render_page(request, 'crud/confirm_delete_next.html', self.context(
                object=obj, props=formprops.confirm_delete_props(request, obj, plan, name=self.resource.name,
                                                                 action=request.path, cancel=self.url('list'),
                                                                 losing=losing)))
        return render_page(request, 'crud/confirm_delete.html', self.context(
            object=obj, plan=plan, losing=losing, outcome=formpayload.delete_outcome(obj, plan), version=confirmation(obj, plan)))

    def post(self, request, pk):
        """The delete, refused in one order on every tab: the scope (a record the person does not reach is a 404), the
        record's own rule (`Resource.allowed`, a 403), a service's own refusals (HR: the reach of the day, under its
        lock) or what is in its way, and last whether it is the record the confirmation showed, taking along what it
        said (core.confirmed.as_confirmed, on what it posted: none is a 400, said; a record changed since is not deleted,
        said, back on the confirmation). A record without a version (a hard-deleted one) has nothing to confirm and
        deletes."""
        try:
            return self.deleted(request, pk, request.POST.get('version', ''))
        except NotConfirmed:
            return HttpResponseBadRequest(_('This delete was not confirmed: open the delete of this %(name)s again and '
                                            'confirm it there.') % {'name': self.resource.name})
        except ChangedMeanwhile as error:
            messages.error(request, ' '.join(error.messages))
            return done(request, self.url('delete', pk))

    def deleted(self, request, pk, seen):
        r = self.resource
        if r.service_writes:
            # The service locks in its own order (HR: the person before the record), asks its own rules and then the
            # version under that lock (as_confirmed, last), and logs; a refusal is said.
            try:
                with transaction.atomic():
                    obj = self.get_object(pk)
                    if not r.allowed(request, obj, 'delete'):
                        raise PermissionDenied
                    r.delete_record(request, obj, seen)
            except ChangedMeanwhile:
                raise
            except ValidationError as error:
                messages.error(request, ' '.join(error.messages))
                return done(request, self.url('list'))
            # Translators: %(name)s is the kind of record, capitalised (e.g. Site); %(object)s is the record.
            flash(request, _('%(name)s “%(object)s” deleted.'), r, obj)
            return done(request, self.url('list'))
        with transaction.atomic():
            # What the delete takes along is locked before the record itself, the deepest first (core.softdelete,
            # LOCK ORDER), as a unit's save locks the unit before its department.
            read = self.get_object(pk)
            if isinstance(read, AuditedModel):
                softdelete.lock_along(plan_delete(read))
            obj = self.locked_object(pk)
            if not r.allowed(request, obj, 'delete'):
                raise PermissionDenied
            if isinstance(obj, AuditedModel):
                plan = plan_delete(obj)
                if not plan.can_delete:
                    # Translators: %(name)s is the kind of record, capitalised (e.g. Site); %(object)s is the
                    # record; %(reasons)s are sentences saying what is in the way.
                    messages.error(request, _('%(name)s “%(object)s” cannot be deleted: %(reasons)s') % {
                        'name': capfirst(r.name), 'object': obj, 'reasons': ' '.join(plan.blockers)})
                    return done(request, self.url('list'))
                as_confirmed(obj, seen, r.name, plan)
                softdelete.execute(plan, request.user)
            else:
                try:
                    with transaction.atomic():
                        # Logged first: a hard delete clears the object's primary key.
                        audit.record_delete(request.user, obj, r.erase(request, obj), entity_type=r.entity_type())
                        obj.delete()
                except models.ProtectedError as error:
                    # A record that keeps pointing at it (a role an alarm recipient rule names) holds it: said, not a 500.
                    kinds = sorted({str(capfirst(record._meta.verbose_name_plural)) for record in error.protected_objects})
                    messages.error(request, _('%(name)s “%(object)s” cannot be deleted: %(reasons)s') % {
                        'name': capfirst(r.name), 'object': obj,
                        'reasons': _('%(records)s still use it.') % {'records': ', '.join(kinds)}})
                    return done(request, self.url('list'))
        # Translators: %(name)s is the kind of record, capitalised (e.g. Site); %(object)s is the record.
        flash(request, _('%(name)s “%(object)s” deleted.'), r, obj)
        return done(request, self.url('list'))


class RowListView(ResourceView):
    """Saves a RowList of a record. Editing its rows is part of editing the record, so it needs the
    record's change permission."""

    action = 'change'
    rows = None

    def get(self, request, pk):
        return redirect(self.url('edit', pk))

    def crossed(self, request, pk, formset):
        """A list sent after its record changed: someone else's change is said, and the rows as the person had them, as far
        as they are not what is stored, a row marked for removal by its name."""
        entered = []
        for form in formset.forms:
            if 'DELETE' in form.changed_data:
                entered += [f"{_('Remove')}: {form.instance}"] if form.instance.pk else []
            else:
                entered += readable.entered(form, form.changed_data)
        messages.error(request, not_saved(changed_meanwhile(self.resource.name), entered))
        return done(request, self.url('edit', pk), stay=True)

    def post(self, request, pk):
        r, rows = self.resource, self.rows
        obj = self.get_object(pk)
        if not rows.applies_to(obj):
            raise Http404
        if not rows.allowed(request, obj):
            raise PermissionDenied
        formset = rows.editor(obj, request.POST)
        if rows.recent and not unchanged(request.POST.get('version'), obj):
            # a history's newest rows are others by now: said so, not that a row sent is none of them
            return self.crossed(request, pk, formset)
        if not formset.is_valid():
            page = UpdateView.as_page(r, request)
            return page.page(r.form(request, instance=obj), obj, **{rows.key: formset, 'open_tab': rows.tab})
        kept = formset.kept_rows()
        with transaction.atomic():
            # As an edit of the record: locked, refused when it changed since the list was opened (its version
            # travels with the list), its version moved on. Asked again under the lock whether the record has
            # the list: a report filed meanwhile has no answers to change any more.
            current = self.locked_object(pk)
            if not unchanged(request.POST.get('version'), current):
                return self.crossed(request, pk, formset)
            if not rows.applies_to(current):
                raise Http404
            try:
                with transaction.atomic():
                    asked = {'seen': request.POST.get(rows.question_field, '')} if rows.question_field else {}
                    rows.write(request.user, current, formset, r.entity_type(), **asked)
            except ValidationError as error:
                # A list whose save asks something first (a medicine's withdrawal rows and the withdrawal guard): the
                # page again with the reason and what was found (`withdrawal_change`), nothing saved.
                formset._non_form_errors = formset.error_class(error.messages)
                page = UpdateView.as_page(r, request)
                response = page.page(r.form(request, instance=obj), obj, **{rows.key: formset, 'open_tab': rows.tab,
                                                                          'withdrawal_change': getattr(error, 'change', None)})
                response.status_code = 422
                return response
            if isinstance(current, AuditedModel):
                current.version += 1
                current.updated_by = request.user
                current.save(update_fields=['version', 'updated_by', 'updated_at'])
        messages.success(request, rows.saved % {'count': len(kept)})
        return done(request, self.url('edit', pk), stay=True)
