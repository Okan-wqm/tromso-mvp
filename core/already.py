"""A create form sent again after its first sending was recorded (review D5-1): the one answer of every create service
that keys its record with the form's one-time token (core.models.EntryKey) and raises AlreadyRecorded on the second
sending.

The second sending records nothing, and the person is told what happened instead of being sent back in silence:
- what they sent the second time is what was recorded: "Already recorded; nothing more was saved", with a link to the
  record;
- they changed something before sending again (the save they stopped with Esc had reached the server; a page back
  from history, a value corrected, Save again): a warning that names the recorded values of what they changed and
  that their change was NOT saved, with a link to the record, where it is corrected (voided and recorded again, or
  edited).

How the two sendings are compared: the view sends the form inside `sending(form, rows...)`, and EntryKey.note, in the
transaction that writes the record, keeps what the form held (`values`) with the key. The second sending's form gives
its values the same way, and `answer` compares them. What is compared is what the person entered: every field of the
form and its rows but the hidden ones (the token, a version, a fingerprint of warnings) and the ticks of a question
(`*_ack`), which belong to one sending. A record whose key holds no values (written before this was kept, or by a path
that sends no form) is said to be recorded already, with the advice to check it.

Free text (notes, a reason) is kept as its keyed digest (core.audit.digest), never as the text: the comparison needs
only to know that it changed."""
import datetime
from contextlib import contextmanager
from contextvars import ContextVar
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.db import models
from django.urls import reverse
from django.utils import formats
from django.utils.html import format_html
from django.utils.http import urlencode
from django.utils.translation import gettext as _

from core.dates import read_day, show_day, stored_moment


class AlreadyRecorded(Exception):
    """The form was sent before and its record is written: nothing more to do. `operation` (the record) is the name
    the farm's services gave it first."""

    def __init__(self, record):
        super().__init__(record)
        self.record = self.operation = record


_SENDING = ContextVar('core_already_sending', default=None)


@contextmanager
def sending(*forms_):
    """What the forms hold is kept with the key of the record their sending writes (EntryKey.note asks `sent`). Each
    argument is a form, a formset or a list of forms (a round's rows)."""
    kept = _SENDING.set(values(*forms_))
    try:
        yield
    finally:
        _SENDING.reset(kept)


def sent():
    """What the forms being sent hold (`values`), or None outside `sending`."""
    return _SENDING.get()


def _forms(*forms_):
    """Every form of the arguments, in order, each with its row number (None: a form of its own)."""
    for each in forms_:
        if each is None:
            continue
        if isinstance(each, forms.BaseForm):
            yield None, each
        else:
            for number, form in enumerate(getattr(each, 'forms', each), start=1):
                yield number, form


def _compared(field, name):
    """Whether a field is compared: not a hidden one, not the tick of a question."""
    return not field.widget.is_hidden and not name.endswith('_ack') and name != 'DELETE'


def _text(field):
    """Free text (notes, a reason): a text area."""
    return isinstance(field.widget, forms.Textarea)


def _canonical(field, value):
    """A cleaned value as the database's JSON keeps it and compares it: None for nothing entered."""
    if value is None or value == '' or value == [] or value == ():
        return None
    if isinstance(value, models.Model):
        return str(value.pk)
    if isinstance(value, (models.QuerySet, list, tuple, set, frozenset)):
        return sorted(_canonical(field, item) for item in value)
    if isinstance(value, bool):
        return value
    if isinstance(value, Decimal):
        return format(value.normalize(), 'f')
    if isinstance(value, (int, float)):
        return format(Decimal(str(value)).normalize(), 'f')
    if isinstance(value, (datetime.date, datetime.time)):
        return value.isoformat()
    if _text(field):
        from core.audit import digest
        return {'digest': digest(str(value).strip())}
    return str(value)


def values(*forms_):
    """{a field's name in the page (with its row's prefix): what was entered} of every compared field of the forms
    that holds something; a formset's row that is blank, or marked for removal, holds nothing."""
    found = {}
    for _number, form in _forms(*forms_):
        data = getattr(form, 'cleaned_data', None) or {}
        if data.get('DELETE'):
            continue
        for name, field in form.fields.items():
            if not _compared(field, name):
                continue
            value = _canonical(field, data.get(name))
            if value is not None:
                found[form.add_prefix(name)] = value
    return found


def _shown(field, value):
    """A kept value as the person reads it, in their language."""
    if value is None:
        return _('nothing')
    if isinstance(value, dict):
        return _('another text')
    if isinstance(value, bool):
        return _('Yes') if value else _('No')
    if isinstance(value, list):
        return ', '.join(_shown(field, item) for item in value) or _('nothing')
    if isinstance(field, forms.ModelChoiceField):
        found = field.queryset.filter(pk=value).first()        # as the form offers it (a record gone from it: its key)
        return field.label_from_instance(found) if found is not None else value
    if isinstance(field, forms.ChoiceField):
        flat = {}
        for key, label in field.choices:
            if isinstance(label, (list, tuple)):
                flat.update({str(inner): text for inner, text in label})
            else:
                flat[str(key)] = label
        return str(flat.get(value, value))
    if isinstance(field, (forms.DecimalField, forms.FloatField, forms.IntegerField)):
        return formats.number_format(Decimal(value), use_l10n=True)
    if isinstance(field, forms.DateTimeField):
        moment = stored_moment(value)                        # on the clock it was typed on (its offset)
        return formats.date_format(moment, 'SHORT_DATETIME_FORMAT') if moment else value
    if isinstance(field, forms.DateField):
        return show_day(read_day(value)) or value
    return str(value)


def changed(recorded, now, *forms_):
    """The texts of what the second sending changed, each "label: the recorded value", in the forms' order (a field
    only one of them holds, a row only one of them has, included)."""
    fields = {}
    for number, form in _forms(*forms_):
        for name, field in form.fields.items():
            label = str(field.label or name)
            fields[form.add_prefix(name)] = (field, _('Row %(number)d, %(field)s') % {'number': number, 'field': label}
                                             if number is not None else label)
    seen, texts = set(), []
    for key in [*fields, *sorted(set(recorded) | set(now))]:
        if key in seen:
            continue
        seen.add(key)
        if recorded.get(key) != now.get(key):
            field, label = fields.get(key, (None, key))
            texts.append(f'{label}: {_shown(field, recorded.get(key))}')
    return texts


def answer(request, already, *forms_, back, shown_at):
    """The answer to a second sending (`already`, the AlreadyRecorded its service raised): what was recorded and what
    became of the change, said on the page `back` leads to, and that page. The flash links to the record: the page
    named `shown_at` (its void, which shows it whole and is how it is corrected), with the way back to `back`."""
    from core.crud import done
    from core.models import EntryKey
    record = already.record
    record_url = f'{reverse(shown_at, args=[record.pk])}?{urlencode({"next": back})}'
    key = (EntryKey.objects.filter(entity_type=record._meta.label_lower, entity_id=str(record.pk))
           .filter(sent__isnull=False).first())
    link = format_html(' <a href="{}">{}</a>', record_url, _('Open the record'))
    if key is None:
        messages.warning(request, format_html('{}{}', _('Already recorded; nothing more was saved. Check that it holds what '
                                                         'you meant.'), link))
    else:
        texts = changed(key.sent, values(*forms_), *forms_)
        if not texts:
            messages.info(request, format_html('{}{}', _('Already recorded; nothing more was saved.'), link))
        else:
            messages.warning(request, format_html('{}{}', _(
                'This was already recorded with %(values)s; your change was NOT saved. Open the record to correct it.')
                % {'values': '; '.join(texts)}, link))
    return done(request, back)
