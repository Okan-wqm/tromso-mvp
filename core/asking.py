"""How a form asks: what it says of itself, in its class, and how its boxes are worded. Read by core/formpayload.py for a form
the record-form island draws and by templates/registration/_field.html for one the server draws, so the two cannot differ.

A form's class says (any Django form, nothing to inherit):
  rare = ('at', 'notes')       fields asked now and then: folded under "More", last of their tab, with the names of what is in
                               it. Open when one is wrong or was filled in by a person (`filled`); one that starts with a value
                               says it on the fold, so nothing is saved that was not in sight. Never a field that must be
                               answered and starts empty (core/tests_asking.py).
  whole = ('reason',)          fields whose whole help stays in sight, however long: what follows from the box for the fish, for food,
                               for a report or for another person is known before it is filled in, never behind a press.
  mine = 'site'                the field that starts with the person's own site (`own_site`).
  again = ('site', 'kind')     what the next new one keeps, when the page offers "Create and add another" (core.crud.CreateView).
`suggest` fills a box with what was used last, and the box says so. It is never used for a figure a person measures, counts or
weighs: those boxes start empty."""
import re

from django import forms
from django.core.exceptions import FieldDoesNotExist
from django.forms.models import ModelChoiceIterator
from django.utils.safestring import SafeData
from django.utils.translation import gettext

# "Oxygen (mg/L)", "Volume (m³)", "Delivery time (days)": a unit is one word of at most this many signs
_UNIT = re.compile(r'^(?P<words>.*\S)\s*\((?P<unit>[^\s()]{1,12})\)$', re.DOTALL)
# A help up to this many signs is read at a glance and stays under its box; a longer one gives its first sentence.
HINT = 90
# A sentence's end: a full stop, a space, a capital or a figure; not after a shortening ("e.g. Feed store") or a number that
# counts (Turkish "1. Ocak").
_END = re.compile(r'(?<=[.!?])\s+(?=[^\W_a-zæøåçğıöşü])')
_SHORT = re.compile(r'(?:^|[\s(])(?:\d+|e\.g|i\.e|f\.eks|bl\.a|ca|nr|no|maks|min|max|vs|vb|örn|approx|ev|mht|jf)\.$', re.IGNORECASE)
# A short list of short choices is drawn as buttons: all in sight, one press.
BUTTONS, BUTTON_SIGNS = 4, 28


def is_figure(bound):
    """Whether the box takes a figure: a number field, or a text box its form gives a number's keys."""
    return isinstance(bound.field, forms.IntegerField) or bound.field.widget.attrs.get('inputmode') in ('decimal', 'numeric')


def unit_of(bound):
    """(words, unit) of a figure's label whose last word in brackets is its unit ("Oxygen", "mg/L"), else ('', '')."""
    found = _UNIT.match(str(bound.label or '')) if is_figure(bound) else None
    return (found['words'], found['unit']) if found else ('', '')


def parted(words):
    """A help's (hint, rest): the whole of a short one, a longer one's first sentence and what comes after it. One whose first
    sentence is long by itself, or that has only a word more to say, stays whole."""
    words = str(words)
    if len(words) <= HINT:
        return words, ''
    for end in _END.finditer(words):
        hint, rest = words[:end.start()], words[end.end():]
        if not _SHORT.search(hint):
            return (hint, rest) if len(hint) <= HINT + 30 and len(rest) >= HINT // 2 else (words, '')
    return words, ''


def help_parts(bound):
    """(hint, rest) of a field's help. Whole stays a help that is markup of the project's own (links), and what a tick means:
    it is read before it is ticked, never behind a press. So does one the form's class calls `whole`, what the form has to say of this record (`remark`), and that a
    box is only words and nothing follows from it (core.crud.TabbedForm.informed)."""
    words = bound.help_text
    if not words or isinstance(words, SafeData) or isinstance(bound.field.widget, forms.CheckboxInput) \
            or bound.name in getattr(bound.form, 'whole', ()):
        return words, ''
    words = str(words)
    note = getattr(bound.form, 'remarks', {}).get(bound.name) or getattr(bound.form, 'note_of', lambda name: '')(bound.name)
    if not note or not words.endswith(note):
        return parted(words)
    hint, rest = parted(words[:-len(note)].strip())
    return f'{hint} {note}'.strip(), rest


def remark(form, name, text):
    """Says of a box what is so of this record, not of every one: what is recorded already on the day, what is left of a
    leave, where its place has gone. It ends the field's help and is always in sight (`help_parts`). All of it in one call: a box has
    one remark, a second call says it anew (core/tests_asking.py holds every caller to that)."""
    remarks = getattr(form, 'remarks', {})
    own = str(form.fields[name].help_text).removesuffix(remarks.get(name, '')).strip()          # one said before is replaced
    help_text = ' '.join(str(each) for each in (own, text) if each)
    form.remarks = {**remarks, name: str(text)}
    form.fields[name].help_text = form[name].help_text = help_text         # on the field and on its drawn copy


def has_empty(field):
    """Whether a picklist has a choice that stands for none (or nothing to choose at all). A list of records is not read for
    it: its field says whether it has one."""
    choices = field.widget.choices
    if isinstance(choices, ModelChoiceIterator):
        return field.empty_label is not None
    opened = []
    for value, label in choices:
        opened += label if isinstance(label, (list, tuple)) else [(value, label)]
    return not opened or any(value in (None, '') for value, _label in opened)


def may_be_empty(bound):
    """Whether the box says "optional": it may be left empty, and empty is no answer of its own. Not a tick box (one left
    empty is an answer) nor a picklist with no empty choice (one of its choices is always stored)."""
    field = bound.field
    if field.required or field.disabled or getattr(field, 'needed', False) or isinstance(field.widget, forms.CheckboxInput):
        return False
    if isinstance(field.widget, forms.Select) and not isinstance(field.widget, forms.SelectMultiple):
        return has_empty(field)
    return True


def as_buttons(field, options):
    """Whether a picklist is drawn as buttons: it must be answered, offers two to four short choices, and its choices hang on
    no other box. `options`: [(value, label)] as the page offers them, the empty one left out."""
    widget = field.widget
    return (not field.disabled and not widget.attrs.get('data-depends-on') and 2 <= len(options) <= BUTTONS
            and all(len(str(label)) <= BUTTON_SIGNS for _value, label in options))


def is_rare(bound):
    return bound.name in getattr(bound.form, 'rare', ())


def _began(bound):
    """What the box starts with by itself: a new record's default or suggestion, an existing one's default."""
    form = bound.form
    instance = getattr(form, 'instance', None)
    if instance is not None and not instance._state.adding:
        try:
            return type(instance)._meta.get_field(bound.name).get_default()
        except (FieldDoesNotExist, AttributeError):
            return None
    value = form.initial.get(bound.name, bound.field.initial)
    return value() if callable(value) else value


def filled(bound):
    """Whether a person has put something in the box: it holds a value, and not the one it starts with."""
    value = bound.value()
    if value in (None, '', False) or isinstance(value, (list, tuple)) and not value:
        return False
    return bound.field.has_changed(_began(bound), value)


def say_filled(form, name, value, said=''):
    """Says of the box that `value` was filled in for the person, for as long as it stands there (`suggested`)."""
    form.suggested = {**getattr(form, 'suggested', {}), name: (_text(form, name, value), str(said or gettext('As last time')))}


def _text(form, name, value):
    value = form.fields[name].prepare_value(value)
    return sorted(map(str, value)) if isinstance(value, (list, tuple)) else str(value)


def suggest(form, name, value, said=''):
    """Fills `name` with what is usual (the feed this unit had last), and the box says so (`said`, "As last time" by default).
    What the address, the person or the record already says stands. Never for a figure a person measures, counts or weighs."""
    if value in (None, '') or name not in form.fields or form.fields[name].disabled or form.is_bound:
        return
    instance = getattr(form, 'instance', None)
    if instance is not None and not instance._state.adding:
        return
    if getattr(form, 'draft', None) is None and form.initial.get(name, form.fields[name].initial) in (None, ''):
        form.initial[name] = value
    say_filled(form, name, value, said)


def suggested(bound):
    """What the box says of a value that was filled in for the person and still stands; '' for every other."""
    value, said = getattr(bound.form, 'suggested', {}).get(bound.name, (None, ''))
    return said if said and _text(bound.form, bound.name, bound.value()) == value else ''


def own_site(form_class, user):
    """({field: site}, words) for a form that asks for a site first (its class names the field: `mine = 'site'`): the site the
    person is placed on, else the only one there is; ({}, '') when neither is known."""
    name = getattr(form_class, 'mine', '')
    if not name:
        return {}, ''
    from hr.read import site_of_user                    # hr reads core: never imported at core's import
    site, said = site_of_user(user)
    return ({name: site.pk}, said) if site is not None else ({}, '')


def asked(bound):
    """How the server's own field template says the field (registration/_field.html, `{% asked field as ask %}`), by the same
    rules as the island's payload (core.formpayload.field_payload)."""
    words, unit = unit_of(bound)
    hint, rest = help_parts(bound)
    return {'words': words or bound.label, 'unit': unit, 'optional': may_be_empty(bound), 'hint': hint, 'more': rest,
            'suggested': suggested(bound)}
